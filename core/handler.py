import asyncio
import abc
import typing
import inspect
import datetime
import uuid
import json

from global_context import get_global_context
from core.managers.lease_manager import Lease, LeaseLostError
from orm.models.task import TaskExecution, TaskInstance, TaskDefinition
from orm.models.task_execution_log import TaskExecutionLog
from orm.dbtools import new_session
from utils.logutils import Logger, Cout


class ExecutionTimeoutError(Exception):
    pass


class ExecutionInterruptedError(Exception):
    pass


class HandlerContext:
    def __init__(
            self,
            task_execution: TaskExecution, task_instance: TaskInstance, task_definition: TaskDefinition,
            lease: Lease,
            lease_lost_event: asyncio.Event, timeout_event: asyncio.Event, interruption_event: asyncio.Event,
            progress_updater: typing.Callable[[Lease, int], None],
            logger: Logger | Cout = Cout):
        self.task_execution = task_execution
        self.task_instance = task_instance
        self.task_definition = task_definition
        self.lease = lease
        self.progress_updater = progress_updater
        self.logger = logger

        self._lease_lost_event = lease_lost_event
        self._timeout_event = timeout_event
        self._interruption_event = interruption_event

    @property
    def lease_lost(self):
        return self._lease_lost_event.is_set()

    @property
    def timed_out(self):
        return self._timeout_event.is_set()

    @property
    def interrupted(self):
        return self._interruption_event.is_set()

    def update_progress(self, value: int):
        self.progress_updater(self.lease, value)


class HandlerExecutionError(Exception):
    def __init__(
            self, message: str, error: dict | None = None,
            retryable: bool = False, reconciliation_required: bool = False):
        super().__init__(message)

        self.error = error or {"type": type(self).__name__, "message": message}
        self.retryable = retryable
        self.reconciliation_required = reconciliation_required


class HandlerExecutionResult:
    def __init__(self, code: int = 200, message: str = None, data: typing.Any = None):
        self.code = code
        self.message = message
        self.data = data

    def __iter__(self):
        yield "code", self.code
        yield "message", self.message
        yield "data", self.data

    def __getitem__(self, item):
        return dict(self)[item]

    def __str__(self):
        return str(dict(self))

    def to_dict(self) -> dict:
        return dict(self)

    @classmethod
    def parse(cls, value: typing.Union[dict, "HandlerExecutionResult"]) -> "HandlerExecutionResult":
        if isinstance(value, cls):
            result = value
        elif isinstance(value, dict):
            result = cls(**value)
        else:
            raise TypeError(f"Unsupported result type: {type(value).__name__}")

        try:
            json.dumps(result.to_dict())
        except (TypeError, ValueError) as e:
            raise ValueError(
                f'Unserializable result: {{"code": {result.code}, "message": {result.message}, ...}}'
            ) from e
        return result


class Handler(abc.ABC):
    with_logger = True
    use_tmp = False

    def __init__(self, ctx: HandlerContext):
        self._ctx = ctx
        self._timeout_handled = False
        self._interruption_handled = False

        self.task_execution = ctx.task_execution
        self.task_instance = ctx.task_instance
        self.task_definition = ctx.task_definition

        self.task_execution_id = ctx.task_execution.id
        self.task_instance_id = ctx.task_instance.id

        self.parameters = dict(ctx.task_instance.parameters or {})
        self.config = dict(ctx.task_instance.config or {})

        self._progress = 0

        g_ctx = get_global_context()

        if self.with_logger:
            logdir = g_ctx.logdir / ctx.task_definition.handler_key / datetime.datetime.now().strftime("%Y-%m-%d_%H")
            self.logger = Logger(name=ctx.task_execution.id, directory=logdir)
        else:
            self.logger = Cout()

        if self.use_tmp:
            tmpdir = g_ctx.tmpdir / ctx.task_definition.handler_key / ctx.task_execution.id
            if not tmpdir.exists():
                tmpdir.mkdir(parents=True, exist_ok=True)
            self.tmpdir = tmpdir
        else:
            self.tmpdir = None

    @property
    def progress(self) -> int:
        return self._progress

    @staticmethod
    def _validate_progress(value: int):
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 100:
            raise ValueError("Progress must be an integer between 0 and 100")

    def _update_progress(self, value: int):
        self._validate_progress(value)
        self._ctx.update_progress(value)
        self._progress = value

    @abc.abstractmethod
    async def execute(self):
        raise NotImplementedError

    @staticmethod
    def _create_log(
            task_execution_id: uuid.UUID | str, task_instance_id: uuid.UUID | str,
            level: TaskExecutionLog.Level, message: str, details: dict = None, parent_id: uuid.UUID | str = None
    ) -> TaskExecutionLog:
        with new_session(TaskExecutionLog, transactional=True) as session:
            log = TaskExecutionLog(
                task_execution_id=task_execution_id, task_instance_id=task_instance_id,
                level=level, message=message, parent_id=parent_id, details=details
            )
            session.add(log)
            session.flush()
            session.expunge(log)

        return log


class SyncHandler(Handler):
    @abc.abstractmethod
    def handle(self, parameters: dict) -> HandlerExecutionResult:
        """
        Synchronous business execution method.

        Guidelines:
        - Use synchronous I/O clients.
        - Set explicit timeouts for all external requests.
        - Call self.checkpoint() between long-running operations.
        - Use time.sleep() for delays; do not use asyncio.sleep().
        - Update execution progress via self.set_progress(value).
        - Do not directly modify task states in the database or invoke ResultReporter.
        - Use stable idempotency keys for external side effects.
        """
        raise NotImplementedError

    def handle_timeout(self):
        raise NotImplementedError

    def handle_interruption(self):
        raise NotImplementedError

    def checkpoint(self):
        """
        Perform a synchronous execution state check.

        Checks are performed in the following order:
        1. Lease loss.
        2. Execution timeout.
        3. Execution interruption.

        Each timeout and interruption hook is executed at most once.
        Hook exceptions are logged and must not override the original control-flow exception.
        """
        if self._ctx.lease_lost:
            raise LeaseLostError(f"Lease lost for TaskExecution {self.task_execution_id}")

        if self._ctx.timed_out:
            print("[DEBUG] Handler checkpoint detected timeout")

            if not self._timeout_handled:
                self._timeout_handled = True
                try:
                    self.handle_timeout()
                except Exception as e:
                    self.logger.error(f"handle_timeout() failed: {e}.")

            raise ExecutionTimeoutError(f"TaskExecution {self.task_execution_id} timed out.")

        if self._ctx.interrupted:
            import threading
            print(f"[DEBUG] Handler checkpoint detected interruption (thread: {threading.current_thread().name})")

            if not self._interruption_handled:
                self._interruption_handled = True
                try:
                    self.handle_interruption()
                except Exception as e:
                    self.logger.error(f"handle_interruption() failed: {e}.")

            raise ExecutionInterruptedError(f"TaskExecution {self.task_execution_id} was interrupted.")

    def set_progress(self, value: int):
        self._update_progress(value)

    def _execute(self) -> dict:
        self.checkpoint()

        try:
            result = self.handle(self.parameters)
            self.checkpoint()
            return result.to_dict()

        except (LeaseLostError, ExecutionTimeoutError, ExecutionInterruptedError, HandlerExecutionError):
            raise

        except Exception as e:
            self.logger.error(f"Sync Handler execution failed: {e}.")
            raise

    async def execute(self) -> dict:
        return await asyncio.to_thread(self._execute)

    def add_log(
            self, message: str, level: typing.Literal["info", "error", "warning", "critical", "debug"] = "info",
            details: dict = None, parent_id: str = None
    ):
        level_map = {
            "info": TaskExecutionLog.Level.INFO,
            "error": TaskExecutionLog.Level.ERROR,
            "warning": TaskExecutionLog.Level.WARNING,
            "critical": TaskExecutionLog.Level.CRITICAL,
            "debug": TaskExecutionLog.Level.DEBUG,
        }
        return self._create_log(
            task_execution_id=self.task_execution_id, task_instance_id=self.task_instance_id,
            level=level_map.get(level.lower(), TaskExecutionLog.Level.INFO),
            message=message, details=details, parent_id=parent_id
        )


class AsyncHandler(Handler):
    def __init__(self, ctx):
        super().__init__(ctx)

    @abc.abstractmethod
    async def handle(self, parameters: dict) -> HandlerExecutionResult:
        """
        Asynchronous business execution method.

        Guidelines:
        - Use asynchronous I/O clients, such as httpx.AsyncClient.
        - Set explicit timeouts for all external requests.
        - Call await self.checkpoint() between long-running operations.
        - Use await asyncio.sleep() for delays.
        - Do not use time.sleep() or synchronous blocking network clients directly.
        - Update execution progress via await self.set_progress(value).
        - Wrap synchronous SDK calls with asyncio.to_thread() and configure timeouts at the underlying client level.
        - Use stable idempotency keys for external side effects.
        - Do not directly modify task states in the database or invoke ResultReporter.
        """
        raise NotImplementedError

    async def handle_timeout(self):
        raise NotImplementedError

    async def handle_interruption(self):
        raise NotImplementedError

    @staticmethod
    async def _run_hook(hook):
        """
        Execute a synchronous or asynchronous cleanup hook.

        - Async hooks are awaited directly.
        - Sync hooks are executed in a worker thread to avoid blocking the event loop.
        - Supports synchronous hooks that return an awaitable by awaiting the returned object.
        """
        if inspect.iscoroutinefunction(hook):
            await hook()
        else:
            result = await asyncio.to_thread(hook)
            if inspect.isawaitable(result):
                await result

    async def checkpoint(self):
        """
        Perform an asynchronous execution state check.

        Checks are performed in the following order:
        1. Lease loss.
        2. Execution timeout.
        3. Execution interruption.

        Each timeout and interruption hook is executed at most once.
        Synchronous hooks are executed in a worker thread, while asynchronous hooks are awaited directly.

        Hook exceptions are logged and must not override the original control-flow exception.
        """
        if self._ctx.lease_lost:
            raise LeaseLostError(f"Lease lost for TaskExecution {self.task_execution_id}")

        if self._ctx.timed_out:
            print("[DEBUG] Handler checkpoint detected timeout")

            if not self._timeout_handled:
                self._timeout_handled = True
                try:
                    await self._run_hook(self.handle_timeout)
                except Exception as e:
                    self.logger.error(f"handle_timeout() failed: {e}.")

            raise ExecutionTimeoutError(f"TaskExecution {self.task_execution_id} timed out.")

        if self._ctx.interrupted:
            self.logger.debug("Handler checkpoint detected interruption")

            if not self._interruption_handled:
                self._interruption_handled = True
                try:
                    await self._run_hook(self.handle_interruption)
                except Exception as e:
                    self.logger.error(f"handle_interruption() failed: {e}.")

            raise ExecutionInterruptedError(f"TaskExecution {self.task_execution_id} was interrupted.")

    async def set_progress(self, value: int):
        self._validate_progress(value)
        await self.checkpoint()
        await asyncio.to_thread(self._ctx.update_progress, value)
        self._progress = value

    async def execute(self) -> dict:
        await self.checkpoint()

        try:
            result = await self.handle(self.parameters)
            await self.checkpoint()
            return result.to_dict()

        except (LeaseLostError, ExecutionTimeoutError, ExecutionInterruptedError, HandlerExecutionError):
            raise

        except Exception as e:
            self.logger.error(f"Async Handler execution failed: {e}.")
            raise

    async def add_log(
            self, message: str, level: typing.Literal["info", "error", "warning", "critical", "debug"] = "info",
            details: dict = None, parent_id: str = None
    ):
        level_map = {
            "info": TaskExecutionLog.Level.INFO,
            "error": TaskExecutionLog.Level.ERROR,
            "warning": TaskExecutionLog.Level.WARNING,
            "critical": TaskExecutionLog.Level.CRITICAL,
            "debug": TaskExecutionLog.Level.DEBUG,
        }
        return await asyncio.to_thread(
            self._create_log,
            task_execution_id=self.task_execution_id, task_instance_id=self.task_instance_id,
            level=level_map.get(level.lower(), TaskExecutionLog.Level.INFO),
            message=message, details=details, parent_id=parent_id
        )
