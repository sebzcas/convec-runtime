import typing
import traceback

from core.handler import SyncHandler
from modules.task_transaction.txlog_service import (
    Action, get_txlogs, get_latest_header_txlog, create_txlog, update_txlog
)
from orm.models.task_transaction import TaskTransactionLog


def _validate_actions(actions: typing.Sequence[Action]) -> dict[str, Action]:
    if not actions:
        raise ValueError("actions cannot be empty")

    action_map = dict()

    for action in actions:
        if not action.key:
            raise ValueError("Action key cannot be empty")
        if action.key in action_map:
            raise ValueError(f"Duplicate Action key: {action.key}")
        if not callable(action.execute) or not callable(action.rollback):
            raise TypeError(f"Action callbacks must be callable: {action.key}")

        action_map[action.key] = action

    return action_map


def _invoke_action(
        callback: typing.Callable, handler: SyncHandler, header_txlog: TaskTransactionLog, contextcache: dict
) -> dict:
    try:
        result = callback(handler, header_txlog, contextcache)
        if not (isinstance(result, dict) and isinstance(result.get("code"), int)):
            raise TypeError("Action callback must return a dict and must contain an integer 'code'")
        return result
    except Exception as e:
        return {"code": 599, "message": f'{e}\n{traceback.format_exc()}'}


def execute(
        handler: SyncHandler, wsn: str, actions: typing.Sequence[Action],
        global_contextcache: dict, global_contextdata: dict = None,
        progress_range: tuple[int, int] = (0, 0)
) -> dict:
    if len(actions) == 0:
        return {"code": 201, "message": "no action input", "data": None}

    task_execution_id = handler.task_execution_id
    action_map = _validate_actions(actions)

    txlogs = get_txlogs(task_execution_id, wsn)
    if not txlogs:
        header_txlog = create_txlog(
            task_execution_id=task_execution_id, wsn=wsn,
            txlog_type=TaskTransactionLog.Type.HEADER, zindex=0,
            state=TaskTransactionLog.State.EXECUTING, contextdata=global_contextdata or dict()
        )
        txlogs = [header_txlog]
    else:
        header_txlog = get_latest_header_txlog(task_execution_id, wsn)

    if header_txlog.state == TaskTransactionLog.State.EXECUTED:
        return {"code": 204, "message": "Transaction has already been executed", "data": None}

    if header_txlog.state in {
        TaskTransactionLog.State.REVERTING,
        TaskTransactionLog.State.REVERTED,
        TaskTransactionLog.State.REVERT_FAILED
    }:
        return {"code": 409, "message": "Transaction is already in rollback phase"}

    last_txlog = txlogs[-1]

    if last_txlog.type == TaskTransactionLog.Type.ROLLBACK:
        return {"code": 409, "message": "Cannot execute after rollback has started"}

    if last_txlog.type == TaskTransactionLog.Type.HEADER:
        next_action_index = 0
    else:
        if last_txlog.action_key not in action_map:
            raise ValueError(f"Action definition not found: {last_txlog.action_key}")

        last_action_index = next(i for i, action in enumerate(actions) if action.key == last_txlog.action_key)

        if last_txlog.state == TaskTransactionLog.State.EXECUTED:
            next_action_index = last_action_index + 1
        elif last_txlog.state in {
            TaskTransactionLog.State.EXECUTING,
            TaskTransactionLog.State.EXECUTE_FAILED
        }:
            # Retry the interrupted or failed Action.
            next_action_index = last_action_index
        else:
            return {"code": 409, "message": f"Cannot continue execution from state {last_txlog.state}"}

    update_txlog(txlog_id=header_txlog.id, state=TaskTransactionLog.State.EXECUTING)

    next_zindex = max(txlog.zindex for txlog in txlogs) + 1

    with_progress = progress_range != (0, 0)
    progress_start, progress_end = progress_range
    progress_step = (progress_end - progress_start) / len(actions)
    handler.set_progress(round(progress_start + next_action_index * progress_step))

    for index, action in enumerate(actions[next_action_index:], start=next_action_index):
        action_txlog = create_txlog(
            task_execution_id=task_execution_id, wsn=wsn,
            txlog_type=TaskTransactionLog.Type.EXECUTE,
            zindex=next_zindex, assoc_zindex=None,
            action_key=action.key,
            state=TaskTransactionLog.State.EXECUTING
        )
        next_zindex += 1

        # Reload Header so the callback sees the latest contextdata.
        header_txlog = get_latest_header_txlog(task_execution_id, wsn)

        resp = _invoke_action(action.execute, handler, header_txlog, global_contextcache)
        if resp["code"] >= 400:
            update_txlog(txlog_id=action_txlog.id, state=TaskTransactionLog.State.EXECUTE_FAILED, error={
                "code": resp["code"], "message": resp.get("message")
            })
            update_txlog(txlog_id=header_txlog.id, state=TaskTransactionLog.State.EXECUTE_FAILED, error={
                "code": resp["code"], "message": resp.get("message"), "action_key": action.key
            })
            return resp

        update_txlog(txlog_id=action_txlog.id, state=TaskTransactionLog.State.EXECUTED)

        if with_progress:
            handler.set_progress(round(progress_start + (index + 1) * progress_step))

    update_txlog(txlog_id=header_txlog.id, state=TaskTransactionLog.State.EXECUTED)

    return {"code": 200, "data": None}


def rollback(
        handler: SyncHandler, wsn: str, actions: typing.Sequence[Action],
        global_contextcache: dict,
) -> dict:
    task_execution_id = handler.task_execution_id
    action_map = _validate_actions(actions)

    txlogs = get_txlogs(task_execution_id, wsn)
    if not txlogs:
        return {"code": 204, "message": "No transaction logs found", "data": None}

    header_txlog = get_latest_header_txlog(task_execution_id, wsn)
    if header_txlog.state == TaskTransactionLog.State.REVERTED:
        return {"code": 204, "message": "Transaction has already been reverted"}
    elif header_txlog.state == TaskTransactionLog.State.EXECUTED:
        pass
    elif header_txlog.state not in {
        TaskTransactionLog.State.EXECUTE_FAILED,
        TaskTransactionLog.State.REVERTING,
        TaskTransactionLog.State.REVERT_FAILED
    }:
        return {"code": 409, "message": f"Cannot rollback transaction from state {header_txlog.state}"}

    execute_txlogs = [
        txlog for txlog in txlogs if txlog.type == TaskTransactionLog.Type.EXECUTE and txlog.state in {
            TaskTransactionLog.State.EXECUTING,
            TaskTransactionLog.State.EXECUTED,
            TaskTransactionLog.State.EXECUTE_FAILED
        }
    ]

    # Keep only the latest execution attempt for each Action.
    latest_execute_txlogs = {txlog.action_key: txlog for txlog in execute_txlogs}

    # Reverse the actual execution order.
    rollback_targets = sorted(latest_execute_txlogs.values(), key=lambda txlog: txlog.zindex, reverse=True)

    rollback_txlogs = [txlog for txlog in txlogs if txlog.type == TaskTransactionLog.Type.ROLLBACK]

    latest_rollback_txlogs = {txlog.assoc_zindex: txlog for txlog in rollback_txlogs}

    update_txlog(txlog_id=header_txlog.id, state=TaskTransactionLog.State.REVERTING)

    next_zindex = max(txlog.zindex for txlog in txlogs) + 1

    for execute_txlog in rollback_targets:
        action_key = execute_txlog.action_key
        if action_key not in action_map:
            raise ValueError(f"Action definition not found: {action_key}")

        previous_rollback = latest_rollback_txlogs.get(execute_txlog.zindex)
        if previous_rollback is not None:
            if previous_rollback.state == TaskTransactionLog.State.REVERTED:
                continue

        action = action_map[action_key]

        rollback_txlog = create_txlog(
            task_execution_id=task_execution_id, wsn=wsn,
            txlog_type=TaskTransactionLog.Type.ROLLBACK,
            zindex=next_zindex, assoc_zindex=execute_txlog.zindex,
            action_key=action_key,
            state=TaskTransactionLog.State.REVERTING
        )
        next_zindex += 1

        header_txlog = get_latest_header_txlog(task_execution_id, wsn)

        resp = _invoke_action(action.rollback, handler, header_txlog, global_contextcache)
        if resp["code"] >= 400:
            update_txlog(txlog_id=rollback_txlog.id, state=TaskTransactionLog.State.REVERT_FAILED, error={
                "code": resp["code"], "message": resp.get("message")
            })
            update_txlog(txlog_id=header_txlog.id, state=TaskTransactionLog.State.REVERT_FAILED, error={
                "code": resp["code"], "message": resp.get("message"), "action_key": action_key
            })
            return resp

        update_txlog(txlog_id=rollback_txlog.id, state=TaskTransactionLog.State.REVERTED)

    update_txlog(txlog_id=header_txlog.id, state=TaskTransactionLog.State.REVERTED)

    return {"code": 200, "data": None}


if __name__ == '__main__':
    ...
    # from global_context import init_global_context
    # init_global_context("local", "", "", [])
    #
    # from modules.debugger.debug_handler import DebugHandler
    # debugHandler = DebugHandler()
    # debugHandler.task_execution_id = "254175ac-c150-4715-8311-56fcfa455405"
    #
    # thisActions = [
    #     Action(key="UM"),
    #     Action(key="DV"),
    #     Action(key="CS", rollback=(lambda _h, _htx, _c: {"code": 500, "message": "err"})),
    #     Action(key="DP"),
    #     Action(key="TS", execute=(lambda _h, _htx, _c: {"code": 500, "message": "error 2"})),
    #     Action(key="AP"),
    #     Action(key="AV"),
    # ]
    #
    # print(execute(debugHandler, "hello", thisActions, dict()))
    # # print(rollback(debugHandler, "hello", thisActions, dict()))
