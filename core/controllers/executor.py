import asyncio
import importlib
import traceback
import typing
import dataclasses

from core.managers.lease_manager import LeaseManager, Lease, LeaseLostError
from core.services.streams import MessageOutcome
from core.services import result_reporter
from core.handler import (
    HandlerContext,
    Handler, SyncHandler, AsyncHandler,
    ExecutionTimeoutError, ExecutionInterruptedError, HandlerExecutionError)
from global_context import GlobalContext
from orm.models.task import Task, TaskInstance, TaskExecution, TaskDefinition
from orm.dbtools import new_session
from utils.logutils import Logger, Cout


@dataclasses.dataclass(frozen=True)
class TaskContext:
    task_execution: TaskExecution
    task_instance: TaskInstance
    task_definition: TaskDefinition


class TaskContextLoadError(Exception):
    pass


class HandlerLoadError(Exception):
    pass


class Executor:
    def __init__(self, g_ctx: GlobalContext, lease_manager: LeaseManager, logger: Logger | Cout = Cout):
        self.g_ctx = g_ctx
        self.lease_renew_interval = g_ctx.config["runtime"]["lease_renew_interval"]
        self.interruption_grace_period = g_ctx.config["runtime"]["interruption_grace_period"]
        self.interruption_check_interval = g_ctx.config["runtime"]["interruption_check_interval"]

        self.lease_manager = lease_manager

        self._stopped = False
        self._active_tasks: set[asyncio.Task] = set()
        self._background_tasks: set[asyncio.Task] = set()

        self._handler_classes: dict[str, typing.Type[Handler]] = dict()

        self._shutdown_requested = asyncio.Event()
        self._active_interruption_events: set[asyncio.Event] = set()

        self.logger = logger

    async def execute(self, task_execution_id: str, on_acquired=None) -> MessageOutcome:
        if self._stopped:
            return MessageOutcome.RETRY

        current_task = asyncio.current_task()
        self._active_tasks.add(current_task)

        try:
            if self._stopped:
                return MessageOutcome.RETRY
            return await self._execute(task_execution_id, on_acquired)
        finally:
            self._active_tasks.discard(current_task)

    async def _execute(self, task_execution_id: str, on_acquired=None) -> MessageOutcome:
        # 1. Load TaskExecution / TaskInstance / TaskDefinition data.
        try:
            task_context: TaskContext = await asyncio.to_thread(self._load_task_context, task_execution_id)
            task_execution = task_context.task_execution
            task_instance = task_context.task_instance
            task_definition = task_context.task_definition

            handler_key = task_definition.handler_key
            run_timeout = (task_instance.config or dict()).get("run_timeout")
            if run_timeout is not None and not (isinstance(run_timeout, int) and run_timeout >= 0):
                run_timeout = None

        except TaskContextLoadError as e:
            self.logger.error(f"Failed to load task data: {task_execution_id}: {e}")

            try:
                marked = await asyncio.to_thread(
                    self.lease_manager.mark_unacquired_for_failure,
                    task_execution_id, {"type": type(e).__name__, "message": str(e)})
                if marked:
                    return MessageOutcome.ACK
                return await asyncio.to_thread(self._resolve_unacquired, task_execution_id)
            except Exception as report_error:
                self.logger.error(f"Failed to report task data failure: {task_execution_id}: {report_error}")
                return MessageOutcome.RETRY

        except Exception as e:
            self.logger.error(f"Unexpected error loading task data: {task_execution_id}: {e}")
            return MessageOutcome.RETRY

        # 2. Acquire the execution lease.
        try:
            lease = await asyncio.to_thread(self.lease_manager.acquire_lease, task_execution_id)
        except Exception as e:
            self.logger.error(f"Failed to acquire Lease: {task_execution_id}: {e}")
            return MessageOutcome.RETRY
        if lease is None:
            return await asyncio.to_thread(self._resolve_unacquired, task_execution_id)

        # 3. The DB lease has been committed. ACK the Redis message immediately.
        if on_acquired is not None:
            try:
                await on_acquired()
            except Exception as e:
                self.logger.error(f"XACK after acquiring Lease failed: {task_execution_id}: {e}")

        lease_lost_event = asyncio.Event()
        timeout_event = asyncio.Event()
        interruption_event = asyncio.Event()
        lease_stop_event = asyncio.Event()

        handler_context = HandlerContext(
            task_execution=task_execution,
            task_instance=task_instance,
            task_definition=task_definition,
            lease=lease,
            lease_lost_event=lease_lost_event,
            timeout_event=timeout_event,
            interruption_event=interruption_event,
            progress_updater=self.lease_manager.update_progress,
            logger=self.logger
        )

        # From this point on, the message must never be retried as an execution request.
        try:
            handler = self._create_handler(handler_key=handler_key, handler_context=handler_context)
        except Exception as e:
            self.logger.error(f"Failed to create Handler {handler_key}: {e}")
            return await self._report_failure(lease, HandlerLoadError(str(e)))

        # handler_task = asyncio.create_task(handler.execute())
        self._active_interruption_events.add(interruption_event)

        if self._shutdown_requested.is_set():
            interruption_event.set()

        handler_task = asyncio.create_task(handler.execute())

        renew_task = asyncio.create_task(self._renew_lease(lease, lease_stop_event, lease_lost_event))

        interruption_check_task = asyncio.create_task(
            self._check_interruption(lease, lease_stop_event, interruption_event)
        )

        timeout_task = None
        if run_timeout:
            timeout_task = asyncio.create_task(asyncio.sleep(run_timeout))

        interrupt_task = asyncio.create_task(
            self._wait_for_interruption(timeout_event, interruption_event, lease_lost_event)
        )

        wait_tasks = {handler_task, renew_task, interrupt_task}
        if timeout_task is not None:
            wait_tasks.add(timeout_task)

        try:
            done, _ = await asyncio.wait(wait_tasks, return_when=asyncio.FIRST_COMPLETED)

            # 4. Lease loss always takes priority.
            if renew_task in done:
                try:
                    await renew_task
                except Exception as e:
                    self.logger.error(f"Lease lost during execution: {task_execution_id}: {e}")

                lease_lost_event.set()
                lease_stop_event.set()

                self._handle_abandoned_handler(handler_task)
                await self._cancel_task(interruption_check_task)
                await self._cancel_task(timeout_task)
                await self._cancel_task(interrupt_task)
                return MessageOutcome.ACKED

            # 5. Record timeout signal.
            if timeout_task is not None and timeout_task in done:
                timeout_event.set()

            # 6. Determine whether Handler finished normally or an interruption was requested.
            if handler_task in done and not timeout_event.is_set() and not interruption_event.is_set():
                lease_stop_event.set()

                try:
                    await renew_task
                    await interruption_check_task
                except Exception as e:
                    lease_lost_event.set()
                    self.logger.error(f"Lease lost before reporting result: {task_execution_id}: {e}")
                    await self._cancel_task(interrupt_task)
                    return MessageOutcome.ACKED

                await self._cancel_task(interrupt_task)

                if lease_lost_event.is_set():
                    return MessageOutcome.ACKED

                try:
                    result = handler_task.result()
                except LeaseLostError:
                    self.logger.warning(f"Handler detected Lease loss: {task_execution_id}")
                    return MessageOutcome.ACKED
                except asyncio.CancelledError:
                    self.logger.warning(f"Handler cancelled: {task_execution_id}")
                    return MessageOutcome.ACKED
                except Exception as e:
                    return await self._report_failure(lease, e)

                try:
                    await asyncio.to_thread(result_reporter.report_success, lease, result)
                except LeaseLostError:
                    self.logger.warning(f"Lease lost while reporting success: {task_execution_id}")
                except Exception as e:
                    self.logger.error(f"Failed to report success: {task_execution_id}: {e}")

                return MessageOutcome.ACKED

            # 7. Timeout or cancellation was requested.
            if timeout_event.is_set():
                signal = "TIMEOUT"
                self.logger.warning(f"Handler timed out: {task_execution_id}, run_timeout={run_timeout}s")
            else:
                signal = await interrupt_task
                if self._shutdown_requested.is_set() and interruption_event.is_set():
                    signal = "SHUTDOWN"

            if signal == "LEASE_LOST":
                lease_lost_event.set()
                lease_stop_event.set()

                self._handle_abandoned_handler(handler_task)
                await self._cancel_task(interruption_check_task)
                await self._cancel_task(timeout_task)
                return MessageOutcome.ACKED

            # Keep renewing the Lease while Handler performs cooperative cleanup.
            if signal == "TIMEOUT":
                timeout_event.set()
            else:
                interruption_event.set()

            outcome = await self._wait_for_handler_interruption(
                handler_task, renew_task, interruption_check_task,
                lease_stop_event, lease_lost_event)

            if outcome == "LEASE_LOST":
                self.logger.warning(f"Lease lost during interruption handling: {task_execution_id}")
                self._handle_abandoned_handler(handler_task)
                await self._cancel_task(timeout_task)
                return MessageOutcome.ACKED

            if outcome == "UNRESOLVED":
                self.logger.error(f"Handler did not stop within grace period: {task_execution_id}")
                self._handle_abandoned_handler(handler_task)

                error = RuntimeError(
                    f"Handler did not stop within interruption grace period ({self.interruption_grace_period}s)")
                try:
                    await asyncio.to_thread(
                        result_reporter.report_needs_reconciliation,
                        lease, {"type": type(error).__name__, "message": str(error)})
                except Exception as e:
                    self.logger.error(f"Failed to report interruption reconciliation: {task_execution_id}: {e}")

                await self._cancel_task(timeout_task)
                return MessageOutcome.ACKED

            # Handler has finished its cleanup.
            await self._cancel_task(timeout_task)

            try:
                handler_task.result()
            except (ExecutionTimeoutError, ExecutionInterruptedError):
                # Expected cooperative interruption.
                pass
            except asyncio.CancelledError:
                self.logger.warning(f"Handler was cancelled during cleanup: {task_execution_id}")
                return MessageOutcome.ACKED
            except Exception as e:
                # Cleanup failed; side effects may be uncertain.
                try:
                    await asyncio.to_thread(
                        result_reporter.report_needs_reconciliation,
                        lease, {
                            "type": type(e).__name__, "message": str(e),
                            "traceback": "".join(traceback.format_exception(type(e), e, e.__traceback__)),
                        }
                    )
                except Exception as report_error:
                    self.logger.error(f"Failed to report cleanup failure: {task_execution_id}: {report_error}")

                return MessageOutcome.ACKED

            if signal == "TIMEOUT":
                error = ExecutionTimeoutError(f"Task execution timed out: {task_execution_id}")
                try:
                    await asyncio.to_thread(
                        result_reporter.report_timeout, lease, {"type": type(error).__name__, "message": str(error)})
                except Exception as e:
                    self.logger.error(f"Failed to report timeout: {task_execution_id}: {e}")

            elif signal == "SHUTDOWN":
                error = RuntimeError(f"Runtime shutdown interrupted task execution: {task_execution_id}")
                try:
                    await asyncio.to_thread(
                        result_reporter.report_needs_reconciliation,
                        lease, {"type": type(error).__name__, "message": str(error)})
                except Exception as e:
                    self.logger.error(f"Failed to report shutdown reconciliation: {task_execution_id}: {e}")

            else:
                try:
                    await asyncio.to_thread(result_reporter.report_canceled, lease, None)
                except Exception as e:
                    self.logger.error(f"Failed to report cancellation: {task_execution_id}: {e}")

            return MessageOutcome.ACKED

        finally:
            self._active_interruption_events.discard(interruption_event)

            # Stop auxiliary monitoring tasks.
            lease_stop_event.set()

            await self._cancel_task(renew_task)
            await self._cancel_task(interruption_check_task)
            await self._cancel_task(timeout_task)
            await self._cancel_task(interrupt_task)

    async def _report_failure(self, lease: Lease, error: Exception) -> MessageOutcome:
        if isinstance(error, HandlerExecutionError):
            error_data = dict(**error.error, retryable=error.retryable)

            if error.reconciliation_required:
                reporter = result_reporter.report_needs_reconciliation
            else:
                reporter = result_reporter.report_failure
        else:
            error_data = {
                "type": type(error).__name__,
                "message": str(error),
                "traceback": "".join(traceback.format_exception(type(error), error, error.__traceback__)),
            }
            reporter = result_reporter.report_failure

        try:
            await asyncio.to_thread(reporter, lease, error_data)
        except LeaseLostError:
            self.logger.warning(f"Lease lost while reporting failure: {lease.task_execution_id}")
        except Exception as e:
            self.logger.error(f"Failed to report execution failure: {lease.task_execution_id}: {e}")

        return MessageOutcome.ACKED

    async def _wait_for_interruption(
            self, timeout_event: asyncio.Event, interruption_event: asyncio.Event, lease_lost_event: asyncio.Event):
        timeout_task = asyncio.create_task(timeout_event.wait())
        interruption_task = asyncio.create_task(interruption_event.wait())
        lease_lost_task = asyncio.create_task(lease_lost_event.wait())

        try:
            done, _ = await asyncio.wait(
                {timeout_task, interruption_task, lease_lost_task}, return_when=asyncio.FIRST_COMPLETED)

            if lease_lost_task in done:
                return "LEASE_LOST"

            if timeout_task in done:
                return "TIMEOUT"

            if interruption_task in done:
                return "CANCELED"

        finally:
            for task in (timeout_task, interruption_task, lease_lost_task):
                if not task.done():
                    task.cancel()

            await asyncio.gather(timeout_task, interruption_task, lease_lost_task, return_exceptions=True)

    async def _wait_for_handler_interruption(
            self, handler_task: asyncio.Task, renew_task: asyncio.Task,
            interruption_check_task: asyncio.Task,
            lease_stop_event: asyncio.Event, lease_lost_event: asyncio.Event):
        done, _ = await asyncio.wait(
            {handler_task, renew_task},
            timeout=self.interruption_grace_period,
            return_when=asyncio.FIRST_COMPLETED
        )

        if renew_task in done:
            lease_stop_event.set()

            await self._cancel_task(interruption_check_task)

            try:
                await renew_task
            except Exception as e:
                self.logger.error(f"failed to renew task: {e}")
                lease_lost_event.set()

            return "LEASE_LOST"

        if handler_task in done:
            lease_stop_event.set()

            try:
                await renew_task
            except Exception as e:
                self.logger.error(f"failed to renew task: {e}")
                lease_lost_event.set()

            await self._cancel_task(interruption_check_task)

            if lease_lost_event.is_set():
                return "LEASE_LOST"

            return "FINISHED"

        # Handler has still not finished after the cleanup grace period.
        lease_stop_event.set()

        renew_task.cancel()
        interruption_check_task.cancel()

        await asyncio.gather(
            renew_task,
            interruption_check_task,
            return_exceptions=True
        )

        return "UNRESOLVED"

    @staticmethod
    def _load_task_context(task_execution_id: str) -> TaskContext:
        with new_session(TaskExecution) as session:
            task_execution = session.get(TaskExecution, task_execution_id)
            if task_execution is None or task_execution.deleted_at is not None:
                raise TaskContextLoadError(f"TaskExecution not found: {task_execution_id}")
            if task_execution.task_instance_id is None:
                raise TaskContextLoadError(f"TaskExecution has no TaskInstance: {task_execution_id}")

            task_instance = session.get(TaskInstance, task_execution.task_instance_id)
            if task_instance is None or task_instance.deleted_at is not None:
                raise TaskContextLoadError(f"TaskInstance not found: {task_execution.task_instance_id}")
            if task_instance.type == Task.Type.BATCH and task_instance.parent_id is None:
                raise TaskContextLoadError(f"Batch parent TaskInstance cannot be executed: {task_instance.id}")
            if task_instance.task_definition_id is None:
                raise TaskContextLoadError(f"TaskInstance has no TaskDefinition: {task_instance.id}")

            task_definition = session.get(TaskDefinition, task_instance.task_definition_id)
            if task_definition is None or task_definition.deleted_at is not None:
                raise TaskContextLoadError(f"TaskDefinition not found: {task_instance.task_definition_id}")

            return TaskContext(
                task_definition=task_definition,
                task_instance=task_instance,
                task_execution=task_execution
            )

    @staticmethod
    def _resolve_unacquired(task_execution_id: str) -> MessageOutcome:
        with new_session(TaskExecution) as session:
            task_execution = session.get(TaskExecution, task_execution_id)

            if task_execution is None or task_execution.deleted_at is not None:
                return MessageOutcome.ACK

            if task_execution.status in (
                TaskExecution.Status.SUCCEEDED,
                TaskExecution.Status.FAILED,
                TaskExecution.Status.CANCELED,
                TaskExecution.Status.TIMEOUT,
                TaskExecution.Status.NEEDS_RECONCILIATION,
            ):
                return MessageOutcome.ACK

            if task_execution.status in (TaskExecution.Status.RUNNING, TaskExecution.Status.CANCELING):
                # A message may have been claimed after acquire_lease committed but before XACK.
                # Never execute again while the DB says RUNNING.
                # If its lease is expired, Control will reconcile it.
                return MessageOutcome.ACK

            if task_execution.status != TaskExecution.Status.PENDING:
                return MessageOutcome.RETRY

            if task_execution.dispatch_status == TaskExecution.DispatchStatus.PUBLISHED:
                return MessageOutcome.RETRY

            # PENDING + not yet published / dispatching / uncertain: do not ACK; Control owns dispatch recovery.
            return MessageOutcome.RETRY

    def _load_handler_class(self, handler_key: str) -> typing.Type[Handler]:
        """
        :param handler_key: e.g. demo.hello => handlers/demo/hello_handler.py:HelloHandler.py
        :return: e.g. HelloHandler
        """
        if handler_key in self._handler_classes:
            return self._handler_classes[handler_key]

        if handler_key.count(".") == 0:
            raise ValueError(f"Invalid handler key: {handler_key}")

        module_path = f"handlers.{handler_key}_handler"
        handler_name = handler_key.rsplit(".", 1)[-1]
        class_name = "".join(part.capitalize() for part in handler_name.split("_")) + "Handler"

        try:
            module = importlib.import_module(module_path)
            handler_class = getattr(module, class_name)
        except (ImportError, AttributeError) as e:
            raise RuntimeError(f"Failed to load handler: {handler_key}") from e

        if not issubclass(handler_class, (SyncHandler, AsyncHandler)):
            raise TypeError(f"Handler must inherit SyncHandler or AsyncHandler: {handler_key}")

        self._handler_classes[handler_key] = handler_class
        return handler_class

    def _create_handler(self, handler_key: str, handler_context: HandlerContext):
        handler_class = self._load_handler_class(handler_key)
        if not isinstance(handler_class, type):
            raise TypeError(f"Invalid Handler class: {handler_key}")

        if issubclass(handler_class, SyncHandler):
            self.logger.debug(f"Loaded SyncHandler: {handler_key}")

        elif issubclass(handler_class, AsyncHandler):
            self.logger.debug(f"Loaded AsyncHandler: {handler_key}")

        else:
            raise TypeError(f"Handler must inherit SyncHandler or AsyncHandler: {handler_key}")

        return handler_class(ctx=handler_context)

    async def _renew_lease(
            self, lease: Lease,
            stop_event: asyncio.Event, lease_lost_event: asyncio.Event):
        try:
            while not stop_event.is_set():
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=self.lease_renew_interval)
                    return
                except asyncio.TimeoutError:
                    pass

                await asyncio.to_thread(self.lease_manager.renew_lease, lease)

        except asyncio.CancelledError:
            raise
        except Exception as e:
            lease_lost_event.set()
            raise LeaseLostError(
                f"Lease renewal failed for TaskExecution {lease.task_execution_id}: {e}"
            ) from e

    async def _check_interruption(
            self, lease: Lease,
            stop_event: asyncio.Event, interruption_event: asyncio.Event):
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self.interruption_check_interval)
                return
            except asyncio.TimeoutError:
                pass

            try:
                interruption_requested = await asyncio.to_thread(
                    self.lease_manager.is_interruption_requested, lease
                )

                if interruption_requested:
                    interruption_event.set()
                    return

            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.logger.warning(
                    f"Failed to check interruption request for TaskExecution {lease.task_execution_id}: {e}"
                )

    @staticmethod
    async def _cancel_task(task: asyncio.Task | None):
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def _handle_abandoned_handler(self, handler_task: asyncio.Task):
        handler_task.cancel()
        self._background_tasks.add(handler_task)
        handler_task.add_done_callback(self._background_tasks.discard)
        handler_task.add_done_callback(self._consume_task_exception)

    def _consume_task_exception(self, task: asyncio.Task):
        if task.cancelled():
            return

        try:
            error = task.exception()
            if error is not None:
                self.logger.error(f"Background Handler task failed: {error}")
        except Exception as e:
            self.logger.error(f"Failed to consume task exception: {e}")

    async def stop(self):
        if self._stopped:
            return

        self._stopped = True
        self.logger.info("Executor stopping")

        self.request_shutdown()

        if self._active_tasks:
            await asyncio.gather(*self._active_tasks, return_exceptions=True)

        self.logger.info("Executor stopped")

    def request_shutdown(self):
        """Request all active Handlers in the Runtime to stop cooperatively."""
        self._shutdown_requested.set()

        for interruption_event in tuple(self._active_interruption_events):
            interruption_event.set()

    def reset_shutdown(self):
        """Allow the Consumer to be restarted after stopping."""
        if self._active_interruption_events:
            raise RuntimeError("Cannot reset Executor while handlers are still active")

        self._shutdown_requested.clear()
