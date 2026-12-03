import asyncio

from core.controllers.executor import Executor
from core.services.streams import MessageOutcome, resolve_streams, ensure_consumer_groups, decode_message
from global_context import GlobalContext
from utils.logutils import Logger, Cout


class Consumer:
    def __init__(self, g_ctx: GlobalContext, executor: Executor, logger: Logger | Cout = Cout):
        self.g_ctx = g_ctx
        self.executor = executor
        self.redis_client = g_ctx.redis_client
        self.consumer_name = g_ctx.consumer_name
        self.groups = g_ctx.groups

        runtime_config = g_ctx.config["runtime"]
        redis_config = g_ctx.config["redis"]

        self.max_concurrency = runtime_config.get("max_concurrency", 10)
        self.recovery_interval = runtime_config.get("recovery_interval", 5)
        self.recovery_count = runtime_config.get("recovery_count", 10)
        self.pel_min_idle_ms = redis_config.get("pel_min_idle_ms", 60000)
        self.consumer_group = redis_config["consumer_group"]

        self.block_ms = redis_config.get("block_ms", 3000)
        self.streams = resolve_streams(self.groups)

        self._stop_event = asyncio.Event()
        self._consumer_task: asyncio.Task | None = None
        self._recovery_task: asyncio.Task | None = None

        self._executing_tasks: dict[tuple[str, str], asyncio.Task] = {}
        self._recovery_cursors: dict[str, str] = {stream: "0-0" for stream in self.streams.values()}

        self.logger = logger

    async def start(self):
        if self._consumer_task and not self._consumer_task.done():
            return

        self._stop_event.clear()
        self.executor.reset_shutdown()

        await asyncio.to_thread(ensure_consumer_groups, self.redis_client, self.groups)

        self.logger.info(f"Consumer started: {self.consumer_name}, groups={self.groups}")

        self._consumer_task = asyncio.create_task(self._consume_loop())
        self._recovery_task = asyncio.create_task(self._recovery_loop())

    async def stop(self):
        self._stop_event.set()

        # Stop accepting new work and interrupt all active executions.
        self.executor.request_shutdown()

        tasks = [task for task in (self._consumer_task, self._recovery_task) if task is not None]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        self._consumer_task = None
        self._recovery_task = None

        self._cleanup_executing_tasks()

        self.logger.info(f"Consumer stopped: {self.consumer_name}")

    async def _consume_loop(self):
        while not self._stop_event.is_set():
            self._cleanup_executing_tasks()

            # backpressure
            available = self.max_concurrency - len(self._executing_tasks)
            if available <= 0:
                await asyncio.wait(self._executing_tasks.values(), return_when=asyncio.FIRST_COMPLETED)
                continue

            try:
                messages = await asyncio.to_thread(self._read_messages, available)
            except Exception as e:
                self.logger.error(f"Redis XREADGROUP failed: {e}")
                await asyncio.sleep(1)
                continue

            if self._stop_event.is_set():
                break

            self._schedule_messages(messages)

        if self._executing_tasks:
            await asyncio.gather(*self._executing_tasks.values(), return_exceptions=True)

        self._cleanup_executing_tasks()

    def _read_messages(self, count: int):
        return self.redis_client.xreadgroup(
            groupname=self.consumer_group,
            consumername=self.consumer_name,
            streams={stream: ">" for stream in self.streams.values()},
            count=count,
            block=self.block_ms,
        )

    async def _recovery_loop(self):
        while not self._stop_event.is_set():
            try:
                await self._recover_pending_messages()
            except Exception as e:
                self.logger.error(f"PEL recovery failed: {e}")

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.recovery_interval)
            except asyncio.TimeoutError:
                pass

    async def _recover_pending_messages(self):
        available = self.max_concurrency - len(self._executing_tasks)
        if available <= 0:
            return

        for stream in self.streams.values():
            if self._stop_event.is_set():
                return

            available = self.max_concurrency - len(self._executing_tasks)
            if available <= 0:
                return

            start_id = self._recovery_cursors.get(stream, "0-0")
            count = min(self.recovery_count, available)

            try:
                next_start_id, messages, deleted_ids = await asyncio.to_thread(
                    self._autoclaim_messages, stream, start_id, count
                )
                if self._stop_event.is_set():
                    return
            except Exception as e:
                self.logger.error(f"Redis XAUTOCLAIM failed: stream={stream}: {e}")
                continue

            self._recovery_cursors[stream] = next_start_id or "0-0"

            if deleted_ids:
                self.logger.warning(f"XAUTOCLAIM found deleted PEL entries: stream={stream}, count={len(deleted_ids)}")

            if messages:
                self._schedule_messages([(stream, messages)])

            # Redis returns 0-0 when the scan reaches the end.
            # Start from the beginning in the next recovery cycle.
            if self._recovery_cursors[stream] == "0-0":
                continue

    def _autoclaim_messages(self, stream: str, start_id: str, count: int):
        result = self.redis_client.xautoclaim(
            name=stream,
            groupname=self.consumer_group,
            consumername=self.consumer_name,
            min_idle_time=self.pel_min_idle_ms,
            start_id=start_id,
            count=count,
        )

        if len(result) == 2:
            next_start_id, messages = result
            deleted_ids = []
        elif len(result) == 3:
            next_start_id, messages, deleted_ids = result
        else:
            raise RuntimeError(f"Unexpected XAUTOCLAIM response: {result}")

        return next_start_id, messages, deleted_ids

    def _schedule_messages(self, stream_messages):
        for stream, entries in stream_messages:
            for message_id, fields in entries:
                task_key = (stream, message_id)

                if task_key in self._executing_tasks:
                    continue

                task = asyncio.create_task(self._process_message(stream, message_id, fields))
                self._executing_tasks[task_key] = task

    async def _process_message(self, stream: str, message_id: str, fields: dict):
        try:
            task_execution_id = decode_message(fields)
        except Exception as e:
            self.logger.error(f"Invalid Redis message: stream={stream}, message_id={message_id}: {e}")
            await self._ack_message(stream, message_id)
            return

        async def on_acquired():
            # Called only after the DB lease transaction has committed.
            # If XACK fails, let Executor continue; PEL recovery will inspect DB state.
            await self._ack_message(stream, message_id, raise_error=True)

        try:
            outcome = await self.executor.execute(task_execution_id, on_acquired=on_acquired)
        except Exception as e:
            self.logger.error(f"Execution failed: task_execution_id={task_execution_id}: {e}")
            return

        if outcome == MessageOutcome.ACK:
            await self._ack_message(stream, message_id)

        elif outcome == MessageOutcome.RETRY:
            self.logger.warning(f"Execution requires retry: task_execution_id={task_execution_id}")

        elif outcome == MessageOutcome.ACKED:
            # Lease was acquired.
            # The message was already ACKed, or XACK failed and PEL recovery will handle the remaining PEL entry.
            pass

        else:
            self.logger.error(f"Unknown execution outcome: task_execution_id={task_execution_id}, outcome={outcome}")

    async def _ack_message(self, stream: str, message_id: str, raise_error: bool = False):
        try:
            result = await asyncio.to_thread(self.redis_client.xack, stream, self.consumer_group, message_id)
            if result == 0:
                self.logger.debug(
                    f"Redis message already ACKed or not in PEL: stream={stream}, message_id={message_id}")
            return True

        except Exception as e:
            self.logger.error(f"Redis XACK failed: stream={stream}, message_id={message_id}: {e}")
            if raise_error:
                raise

            return False

    def _cleanup_executing_tasks(self):
        completed = [key for key, task in self._executing_tasks.items() if task.done()]

        for key in completed:
            task = self._executing_tasks.pop(key)
            if task.cancelled():
                continue

            exception = task.exception()
            if exception:
                self.logger.error(f"Message processing task failed: stream={key[0]}, message_id={key[1]}: {exception}")
