import time
import typing

from modules.inspection.services.salt.saltapi import SaltApi


def _extract_result(resp: dict, saltkeys: typing.Sequence[str]) -> dict:
    if resp["code"] >= 400:
        return {"code": resp["code"], "message": resp.get("message", "Salt API request failed")}

    try:
        returned_data = resp["data"]["return"][0]
        if not isinstance(returned_data, dict):
            raise ValueError("Salt return data is not a dict")
        return {"code": 200, "data": {
            saltkey: returned_data[saltkey] for saltkey in saltkeys if saltkey in returned_data}}

    except (KeyError, IndexError, TypeError, ValueError) as e:
        return {"code": 502, "message": f"Invalid Salt API response: {e}"}


def execute_salt_batch(
        api: SaltApi,
        saltkeys: typing.Sequence[str],
        func: str,
        args: tuple | list | str = None,
        kwargs: dict = None,
        target_type: str = "list",
        client: str = "local",
        batch_size: int = 100,
        retries: int = 1,
        retry_interval: int = 5,
        timeout: int = 120,
) -> dict:
    """
    Execute Salt commands in batches.

    Returns:
        {
            "code": 200 | 206 | 502,
            "data": {
                "minion-1": output,
                "minion-2": output,
            },
            "failed": {
                "minion-3": "reason",
            }
        }
    """
    saltkeys = list(dict.fromkeys(saltkeys))
    if not saltkeys:
        return {"code": 400, "message": "saltkeys cannot be empty", "data": dict(), "failed": dict()}

    if batch_size <= 0:
        batch_size = len(saltkeys)

    if isinstance(args, str):
        args = (args,)

    outputs = dict()
    failed = dict()
    pending = set(saltkeys)

    for attempt in range(retries + 1):
        pending_list = list(pending)
        next_pending = set()

        for i in range(0, len(pending_list), batch_size):
            batch = pending_list[i:i + batch_size]

            resp = api.cmd(
                client=client, saltkeys=batch,
                func=func, args=args, kwargs=kwargs, target_type=target_type, timeout=timeout,
            )

            result = _extract_result(resp, batch)
            if result["code"] >= 400:
                for saltkey in batch:
                    next_pending.add(saltkey)
                    failed[saltkey] = result["message"]
                continue

            returned_data = result["data"]

            for saltkey in batch:
                if saltkey not in returned_data:
                    next_pending.add(saltkey)
                    failed[saltkey] = "Minion missing from Salt response"
                    continue

                output = returned_data[saltkey]

                if output is None or output is False or output == "Minion did not return":
                    next_pending.add(saltkey)
                    failed[saltkey] = "Minion execution failed"
                    continue

                outputs[saltkey] = output
                failed.pop(saltkey, None)

        pending = next_pending

        if not pending:
            break

        if attempt < retries and retry_interval > 0:
            time.sleep(retry_interval)

    if not outputs:
        return {"code": 502, "message": "totally failed", "data": {"failed": failed}}

    if failed:
        return {"code": 302, "message": "partially failed", "data": {"outputs": outputs, "failed": failed}}

    return {"code": 200, "data": {"outputs": outputs}}
