import dataclasses
import datetime
import sqlalchemy

from global_context import GlobalContext
from orm.models.task import TaskExecution
from orm.dbtools import new_session
from utils.logutils import Logger, Cout


class LeaseError(Exception):
    """Base exception for lease-related errors."""


class LeaseLostError(LeaseError):
    """The current runtime no longer owns the execution lease."""


class InvalidExecutionStateError(LeaseError):
    """The execution is not in a state that permits the operation."""


@dataclasses.dataclass(frozen=True)
class Lease:
    task_execution_id: int
    lease_owner: str
    fencing_token: int
    lease_expires_at: datetime.datetime


class LeaseManager:
    def __init__(self, g_ctx: GlobalContext, logger: Logger | Cout = Cout):
        self.g_ctx = g_ctx
        self.lease_owner = g_ctx.consumer_name
        self.lease_duration = g_ctx.config["runtime"].get("lease_duration", 60)
        self.logger = logger

    def acquire_lease(self, task_execution_id: str) -> Lease | None:
        """
        Atomically acquire the execution lease for a TaskExecution.
        Only Executions with dispatch_status=PUBLISHED and status=PENDING are allowed to acquire a lease.

        Runtime does not handle expired Leases held by other Runtimes;
        expired Leases are coordinated centrally by Control.manage_leases().
        """
        with new_session(TaskExecution, transactional=True) as session:
            db_now = session.query(sqlalchemy.func.now()).scalar()

            task_execution = session.query(TaskExecution).filter(
                TaskExecution.id == task_execution_id,
                TaskExecution.deleted_at.is_(None),
            ).with_for_update().first()

            if task_execution is None:
                return None

            if task_execution.status != TaskExecution.Status.PENDING:
                return None

            if task_execution.dispatch_status != TaskExecution.DispatchStatus.PUBLISHED:
                return None

            if (task_execution.lease_owner
                    and task_execution.lease_expires_at
                    and task_execution.lease_expires_at > db_now):
                return None

            fencing_token = (task_execution.fencing_token or 0) + 1
            lease_expires_at = db_now + datetime.timedelta(seconds=self.lease_duration)

            task_execution.lease_owner = self.lease_owner
            task_execution.lease_expires_at = lease_expires_at
            task_execution.fencing_token = fencing_token
            task_execution.status = TaskExecution.Status.RUNNING
            task_execution.started_at = task_execution.started_at or db_now
            task_execution.heartbeat_at = db_now
            task_execution.updated_at = db_now

            lease = Lease(
                task_execution_id=task_execution.id,
                lease_owner=self.lease_owner,
                fencing_token=fencing_token,
                lease_expires_at=lease_expires_at,
            )

        return lease

    def renew_lease(self, lease: Lease) -> Lease:
        """
        Renew the Lease currently held by this Runtime.

        Renewal requires:
        - Execution is still RUNNING;
        - lease_owner matches;
        - fencing_token matches;
        - Lease has not expired.

        Renewal does not increment fencing_token.
        An expired Lease cannot be renewed; its expiration is handled by Control.
        """
        with new_session(TaskExecution, transactional=True) as session:
            db_now = session.query(sqlalchemy.func.now()).scalar()

            task_execution = session.query(TaskExecution).filter(
                TaskExecution.id == lease.task_execution_id,
                TaskExecution.status.in_((TaskExecution.Status.RUNNING, TaskExecution.Status.CANCELING)),
                TaskExecution.lease_owner == lease.lease_owner,
                TaskExecution.fencing_token == lease.fencing_token,
                TaskExecution.lease_expires_at > db_now,
                TaskExecution.deleted_at.is_(None),
            ).with_for_update().first()

            if task_execution is None:
                raise LeaseLostError(f"Cannot renew Lease: ownership lost for TaskExecution {lease.task_execution_id}")

            new_expiry = db_now + datetime.timedelta(seconds=self.lease_duration)

            task_execution.lease_expires_at = new_expiry
            task_execution.heartbeat_at = db_now
            task_execution.updated_at = db_now

            renewed_lease = Lease(
                task_execution_id=lease.task_execution_id,
                lease_owner=lease.lease_owner,
                fencing_token=lease.fencing_token,
                lease_expires_at=new_expiry,
            )

        return renewed_lease

    def release_lease(self, lease: Lease, error: dict | None = None) -> bool:
        """
        Abandon the current Lease.
        Only used when the Handler execution result cannot be determined.
        The old fencing_token is invalidated immediately, and the Execution enters NEEDS_RECONCILIATION.
        """
        with new_session(TaskExecution, transactional=True) as session:
            db_now = session.query(sqlalchemy.func.now()).scalar()

            task_execution = session.query(TaskExecution).filter(
                TaskExecution.id == lease.task_execution_id,
                TaskExecution.status.in_((TaskExecution.Status.RUNNING, TaskExecution.Status.CANCELING)),
                TaskExecution.lease_owner == lease.lease_owner,
                TaskExecution.fencing_token == lease.fencing_token,
                TaskExecution.lease_expires_at > db_now,
                TaskExecution.deleted_at.is_(None),
            ).with_for_update().first()

            if task_execution is None:
                return False

            task_execution.status = TaskExecution.Status.NEEDS_RECONCILIATION
            task_execution.error = error
            task_execution.ended_at = db_now
            task_execution.fencing_token += 1
            task_execution.lease_owner = None
            task_execution.lease_expires_at = None
            task_execution.updated_at = db_now

        return True

    def mark_unacquired_for_failure(self, task_execution_id: str, error: dict) -> bool:
        """
        Record a deterministic data loading failure before the Handler starts and before a Lease is acquired.
        Since no external side effects have occurred in the Handler, NEEDS_RECONCILIATION is not required.
        Only handles Executions that are still PENDING and have already been PUBLISHED.
        """
        with new_session(TaskExecution, transactional=True) as session:
            db_now = session.query(sqlalchemy.func.now()).scalar()

            task_execution = session.query(TaskExecution).filter(
                TaskExecution.id == task_execution_id,
                TaskExecution.status == TaskExecution.Status.PENDING,
                TaskExecution.dispatch_status == TaskExecution.DispatchStatus.PUBLISHED,
                TaskExecution.deleted_at.is_(None),
            ).with_for_update().first()

            if task_execution is None:
                return False

            if (task_execution.lease_owner
                    and task_execution.lease_expires_at
                    and task_execution.lease_expires_at > db_now):
                return False

            task_execution.status = TaskExecution.Status.FAILED
            task_execution.error = error
            task_execution.ended_at = db_now
            task_execution.lease_owner = None
            task_execution.lease_expires_at = None
            task_execution.updated_at = db_now

        return True

    @staticmethod
    def finish_execution(
            lease: Lease, status: TaskExecution.Status, result: dict | None = None, error: dict | None = None,
    ) -> bool:
        """
        Commit the final result of a TaskExecution and release its Lease.
        Only updates TaskExecution; does not update TaskInstance.
        """
        terminal_statuses = {
            TaskExecution.Status.SUCCEEDED,
            TaskExecution.Status.FAILED,
            TaskExecution.Status.CANCELED,
            TaskExecution.Status.TIMEOUT,
            TaskExecution.Status.NEEDS_RECONCILIATION,
        }

        if status not in terminal_statuses:
            raise ValueError(f"Invalid terminal status: {status}")

        with new_session(TaskExecution, transactional=True) as session:
            db_now = session.query(sqlalchemy.func.now()).scalar()

            task_execution = session.query(TaskExecution).filter(
                TaskExecution.id == lease.task_execution_id,
                TaskExecution.status.in_((TaskExecution.Status.RUNNING, TaskExecution.Status.CANCELING)),
                TaskExecution.lease_owner == lease.lease_owner,
                TaskExecution.fencing_token == lease.fencing_token,
                TaskExecution.lease_expires_at > db_now,
                TaskExecution.deleted_at.is_(None),
            ).with_for_update().first()

            if task_execution is None:
                raise LeaseLostError(f"Cannot finish Execution: Lease lost for TaskExecution {lease.task_execution_id}")

            task_execution.status = status
            task_execution.result = result
            task_execution.error = error
            task_execution.ended_at = db_now
            task_execution.lease_owner = None
            task_execution.lease_expires_at = None
            task_execution.updated_at = db_now

        return True

    @staticmethod
    def is_interruption_requested(lease: Lease) -> bool:
        with new_session(TaskExecution, transactional=False) as session:
            task_execution = session.get(TaskExecution, lease.task_execution_id)
            if task_execution is None:
                raise LeaseLostError(f"Task execution not found: {lease.task_execution_id}")

            if task_execution.lease_owner != lease.lease_owner or task_execution.fencing_token != lease.fencing_token:
                raise LeaseLostError(f"Lease ownership changed: {lease.task_execution_id}")

            if task_execution.status == TaskExecution.Status.CANCELING:
                return True

            if task_execution.status != TaskExecution.Status.RUNNING:
                raise LeaseLostError(f"Task execution is no longer running: {lease.task_execution_id}")

            return False

    @staticmethod
    def update_progress(lease: Lease, progress: int):
        if not isinstance(progress, int) or isinstance(progress, bool) or not 0 <= progress <= 100:
            raise ValueError("Progress must be an integer between 0 and 100")

        with new_session(TaskExecution, transactional=True) as session:
            updated = session.query(TaskExecution).filter(
                TaskExecution.id == lease.task_execution_id,
                TaskExecution.status.in_((TaskExecution.Status.RUNNING, TaskExecution.Status.CANCELING)),
                TaskExecution.lease_owner == lease.lease_owner,
                TaskExecution.fencing_token == lease.fencing_token,
                TaskExecution.lease_expires_at > sqlalchemy.func.now(),
            ).update({TaskExecution.progress: progress}, synchronize_session=False)
            if updated != 1:
                raise LeaseLostError(f"Cannot update progress: Lease lost for TaskExecution {lease.task_execution_id}")
