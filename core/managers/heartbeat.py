import asyncio

from global_context import GlobalContext
from orm.models.task import Worker
from orm.dbtools import new_session
from utils.logutils import Logger, Cout
from utils.timeutils import get_now


class HeartbeatManager:
    def __init__(self, g_ctx: GlobalContext, logger: Logger | Cout = Cout):
        heartbeat_interval = g_ctx.config["runtime"]["heartbeat_interval"]
        if heartbeat_interval <= 0:
            raise ValueError("heartbeat_interval must be greater than 0")

        self.g_ctx = g_ctx
        self.heartbeat_interval = heartbeat_interval
        self.logger = logger

        self._stop_event = asyncio.Event()
        self._heartbeat_task: asyncio.Task | None = None
        self._started = False

    def _update_worker_status(self, status: Worker.Status):
        now = get_now()

        with new_session(Worker, transactional=True) as session:
            worker = session.query(Worker).filter(
                Worker.name == self.g_ctx.worker_name,
                Worker.deleted_at.is_(None)
            ).with_for_update().first()

            if worker is None:
                raise RuntimeError(f"Worker {self.g_ctx.worker_name} not found")

            worker.status = status
            worker.heartbeat_at = now

    async def start(self):
        if self._started:
            return

        # Fail startup if the initial ONLINE update cannot be persisted.
        await asyncio.to_thread(self._update_worker_status, Worker.Status.ONLINE)

        self._stop_event.clear()
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop(), name=f"heartbeat-{self.g_ctx.worker_name}")
        self._started = True

        self.logger.info(f"Worker {self.g_ctx.worker_name} heartbeat started")

    async def _heartbeat_loop(self):
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.heartbeat_interval)
                break
            except asyncio.TimeoutError:
                pass

            try:
                await asyncio.to_thread(self._update_worker_status, Worker.Status.ONLINE)
            except Exception as e:
                self.logger.error(f"Failed to update heartbeat for Worker {self.g_ctx.worker_name}: {e}")

    async def stop(self):
        if not self._started:
            return

        self._stop_event.set()

        if self._heartbeat_task is not None:
            await self._heartbeat_task
            self._heartbeat_task = None

        try:
            await asyncio.to_thread(self._update_worker_status, Worker.Status.OFFLINE)
        except Exception as e:
            self.logger.error(f"Failed to mark Worker {self.g_ctx.worker_name} as OFFLINE: {e}")
        finally:
            self._started = False

        self.logger.info(f"Worker {self.g_ctx.worker_name} heartbeat stopped")
