import asyncio

from core.controllers.consumer import Consumer
from core.managers.lease_manager import LeaseManager
from core.managers.heartbeat import HeartbeatManager
from core.controllers.executor import Executor
from global_context import GlobalContext
from utils.logutils import Logger, Cout


class RuntimeApplication:
    def __init__(self, g_ctx: GlobalContext, logger: Logger | Cout = Cout):
        self.g_ctx = g_ctx
        self.logger = logger

        self._started = False
        self._stopped = False
        self._stopping = False
        self._stop_event = asyncio.Event()

        self.lease_manager = LeaseManager(g_ctx=g_ctx, logger=logger)
        self.heartbeat_manager = HeartbeatManager(g_ctx=g_ctx, logger=logger)

        self.executor = Executor(g_ctx=g_ctx, lease_manager=self.lease_manager, logger=logger)

        self.consumer = Consumer(g_ctx=g_ctx, executor=self.executor, logger=logger)

    async def start(self):
        if self._started:
            raise RuntimeError("RuntimeApplication already started")

        if self._stopped:
            raise RuntimeError("RuntimeApplication has already stopped")

        self._started = True
        self.logger.info(f"RuntimeApplication starting: worker={self.g_ctx.worker_name}")

        try:
            await self.heartbeat_manager.start()
            await self.consumer.start()
            self.logger.info(f"RuntimeApplication started: worker={self.g_ctx.worker_name}")

            await self._stop_event.wait()

        except asyncio.CancelledError:
            self.logger.info("RuntimeApplication start cancelled")
            raise

        except Exception:
            self.logger.error("RuntimeApplication failed")
            raise

        finally:
            await self.stop()

    async def stop(self):
        if self._stopped or self._stopping:
            return

        self._stopping = True
        self._stop_event.set()
        self.logger.info("RuntimeApplication stopping")

        errors = []

        for component_name, component in (
                ("executor", self.executor),
                ("consumer", self.consumer),
                ("heartbeat_manager", self.heartbeat_manager),
        ):
            try:
                await component.stop()
            except Exception as exc:
                errors.append((component_name, exc))
                self.logger.error(f"Failed to stop {component_name}")

        self._stopped = True
        self._stopping = False

        self.logger.info("RuntimeApplication stopped")

        if errors:
            raise RuntimeError(f"RuntimeApplication shutdown failed: {[name for name, _ in errors]}") from errors[0][1]
