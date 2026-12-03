from core.managers.lease_manager import Lease, LeaseLostError, LeaseManager
from orm.models.task import TaskExecution


def report_success(lease: Lease, result: dict | None = None) -> bool:
    return _report(lease=lease, status=TaskExecution.Status.SUCCEEDED, result=result)


def report_failure(lease: Lease, error: dict | None = None) -> bool:
    return _report(lease=lease, status=TaskExecution.Status.FAILED, error=error)


def report_timeout(lease: Lease, error: dict | None = None) -> bool:
    return _report(lease=lease, status=TaskExecution.Status.TIMEOUT, error=error)


def report_canceled(lease: Lease, error: dict | None = None) -> bool:
    return _report(lease=lease, status=TaskExecution.Status.CANCELED, error=error)


def report_needs_reconciliation(lease: Lease, error: dict | None = None) -> bool:
    return _report(lease=lease, status=TaskExecution.Status.NEEDS_RECONCILIATION, error=error)


def _report(
        lease: Lease, status: TaskExecution.Status, result: dict | None = None, error: dict | None = None,
) -> bool:
    try:
        reported = LeaseManager.finish_execution(lease=lease, status=status, result=result, error=error)
    except LeaseLostError:
        raise
    except Exception as e:
        raise RuntimeError(f"Failed to report TaskExecution {lease.task_execution_id}: {e}") from e

    if not reported:
        raise LeaseLostError(f"Cannot report result: Lease lost for TaskExecution {lease.task_execution_id}")

    return True
