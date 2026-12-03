import sqlalchemy
import dataclasses
import typing
import uuid

from core.handler import SyncHandler
from orm.models.task_transaction import TaskTransactionLog
from orm.dbtools import new_session
from utils.timeutils import get_now


@dataclasses.dataclass(frozen=True)
class Action:
    key: str
    execute: typing.Callable[[SyncHandler, TaskTransactionLog, dict | None], dict] = (
        lambda h, htx, c: {"code": 200, "data": None}
    )
    rollback: typing.Callable[[SyncHandler, TaskTransactionLog, dict | None], dict] = (
        lambda h, htx, c: {"code": 200, "data": None}
    )


def get_txlogs(task_execution_id: uuid.UUID | str, wsn: str) -> list[TaskTransactionLog]:
    with new_session(TaskTransactionLog) as session:
        txlogs = session.scalars(
            sqlalchemy.select(TaskTransactionLog)
            .where(
                TaskTransactionLog.task_execution_id == task_execution_id,
                TaskTransactionLog.wsn == wsn,
                TaskTransactionLog.deleted_at.is_(None)
            )
            .order_by(TaskTransactionLog.zindex)
        ).all()

    return txlogs


def get_latest_header_txlog(
        task_execution_id: uuid.UUID | str, wsn: str, raise_exception: bool = True
) -> TaskTransactionLog:
    with new_session(TaskTransactionLog) as session:
        header_txlog = session.scalars(
            sqlalchemy.select(TaskTransactionLog)
            .where(
                TaskTransactionLog.task_execution_id == task_execution_id,
                TaskTransactionLog.wsn == wsn,
                TaskTransactionLog.type == TaskTransactionLog.Type.HEADER,
                TaskTransactionLog.deleted_at.is_(None)
            )
            .order_by(TaskTransactionLog.zindex.desc())
        ).first()

    if raise_exception and header_txlog is None:
        raise LookupError(f"Header TxLog not found: task_execution_id={task_execution_id}, wsn={wsn}")

    return header_txlog


def create_txlog(
        task_execution_id: uuid.UUID | str, wsn: str, txlog_type: TaskTransactionLog.Type,
        zindex: int, state: TaskTransactionLog.State,
        action_key: str = None, assoc_zindex: int = None, contextdata: dict = None
) -> TaskTransactionLog:
    with new_session(TaskTransactionLog, transactional=True) as session:
        txlog = TaskTransactionLog(
            task_execution_id=task_execution_id, wsn=wsn,
            type=txlog_type, action_key=action_key,
            zindex=zindex, assoc_zindex=assoc_zindex,
            contextdata=contextdata or dict(),
            state=state, started_at=get_now()
        )
        session.add(txlog)
        session.flush()
        session.expunge(txlog)

    return txlog


def update_txlog(txlog_id: uuid.UUID | str, state: TaskTransactionLog.State, error: dict = None):
    with new_session(TaskTransactionLog, transactional=True) as session:
        txlog = session.scalars(
            sqlalchemy.select(TaskTransactionLog).where(
                TaskTransactionLog.id == txlog_id,
                TaskTransactionLog.deleted_at.is_(None)
            ).with_for_update()
        ).first()

        if txlog is None:
            raise LookupError(f"TaskTransactionLog not found: {txlog_id}")

        txlog.state = state
        txlog.error = error or dict()
        if state in TaskTransactionLog.State.terminal_states():
            txlog.ended_at = get_now()


def update_contextdata(
        header_txlog_id: uuid.UUID | str,
        updating_contextdata: dict = None, popping_keys: typing.Collection[str] = ()
):
    updating_contextdata = updating_contextdata or dict()
    if not updating_contextdata and not popping_keys:
        return

    with new_session(TaskTransactionLog, transactional=True) as session:
        header_txlog = session.scalars(
            sqlalchemy.select(TaskTransactionLog).where(
                TaskTransactionLog.id == header_txlog_id,
                TaskTransactionLog.type == TaskTransactionLog.Type.HEADER,
                TaskTransactionLog.deleted_at.is_(None)
            ).with_for_update()
        ).first()

        if header_txlog is None:
            raise LookupError(f"Header TaskTransactionLog not found: {header_txlog_id}")

        contextdata = header_txlog.contextdata or dict()
        contextdata = {key: value for key, value in contextdata.items() if key not in popping_keys}
        contextdata.update(updating_contextdata)
        header_txlog.contextdata = contextdata


def update_wsn(task_execution_id: uuid.UUID | str, old_wsn: str, new_wsn: str):
    with new_session(TaskTransactionLog, transactional=True) as session:
        result = session.execute(
            sqlalchemy.update(TaskTransactionLog).where(
                TaskTransactionLog.task_execution_id == task_execution_id,
                TaskTransactionLog.wsn == old_wsn
            ).values(
                wsn=new_wsn
            )
        )

    if result.rowcount != 1:
        raise RuntimeError(f"Failed to update WSN: affected rows = {result.rowcount}")
