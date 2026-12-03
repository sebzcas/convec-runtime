import redis
import enum


class MessageOutcome(enum.StrEnum):
    ACK = "ACK"
    RETRY = "RETRY"
    ACKED = "ACKED"


def resolve_stream(group: str) -> str:
    from global_context import get_global_context
    g_ctx = get_global_context()
    task_stream_prefix = g_ctx.config["redis"]["prefix"]

    return f"{task_stream_prefix}:{group}"


def resolve_streams(groups: list[str]) -> dict[str, str]:
    return {group: resolve_stream(group) for group in groups}


def ensure_consumer_groups(redis_client: redis.Redis, groups: list[str]):
    from global_context import get_global_context
    g_ctx = get_global_context()
    consumer_group = g_ctx.config["redis"]["consumer_group"]

    for group in groups:
        stream = resolve_stream(group)

        try:
            redis_client.xgroup_create(name=stream, groupname=consumer_group, id="0", mkstream=True,)
        except Exception as e:
            # BUSYGROUP means the group has already been created; it is not an initialization failure.
            if "BUSYGROUP" not in str(e):
                raise


def decode_message(fields: dict) -> str:
    task_execution_id = fields.get(b"task_execution_id") or fields.get("task_execution_id")
    if isinstance(task_execution_id, bytes):
        task_execution_id = task_execution_id.decode()

    if not task_execution_id:
        raise ValueError("Redis message missing task_execution_id")

    return task_execution_id
