import time
import requests

from core.handler import SyncHandler, HandlerExecutionError


class SyncTaskHandler(SyncHandler):
    def handle(self, parameters: dict) -> dict:
        """
        Synchronously create a remote task and poll for its result.

        - requests must have connection and read timeouts configured.
        - Use time.sleep() to wait.
        - Check the checkpoint before and after each external call.
        - Update progress through the synchronous property self.progress.
        - Require Reconciliation if the submission times out and the remote outcome is uncertain.
        """
        api_url = parameters["api_url"]
        resource_name = parameters["resource_name"]

        idempotency_key = f"convec-create-{self.task_instance_id}"

        self.checkpoint()
        self.set_progress(5)

        try:
            response = requests.post(
                f"{api_url}/tasks",
                json={"name": resource_name},
                headers={"Idempotency-Key": idempotency_key},
                timeout=(5, 30),
            )
            response.raise_for_status()
            submission = response.json()

        except requests.exceptions.Timeout as e:
            raise HandlerExecutionError(
                "Remote submission outcome is uncertain.",
                error={
                    "type": type(e).__name__,
                    "message": str(e),
                    "idempotency_key": idempotency_key,
                },
                reconciliation_required=True,
            ) from e

        self.checkpoint()

        remote_task_id = submission["task_id"]
        self.set_progress(20)

        deadline = time.monotonic() + 300

        while True:
            self.checkpoint()

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise HandlerExecutionError(
                    "Remote task polling deadline exceeded.",
                    error={"remote_task_id": remote_task_id},
                    reconciliation_required=True,
                )

            response = requests.get(
                f"{api_url}/tasks/{remote_task_id}",
                timeout=(5, 15),
            )
            response.raise_for_status()
            remote_status = response.json()

            self.checkpoint()

            status = remote_status["status"]

            if status == "SUCCEEDED":
                self.set_progress(100)
                return {
                    "remote_task_id": remote_task_id,
                    "status": status,
                    "result": remote_status.get("result"),
                }

            if status == "FAILED":
                raise HandlerExecutionError(
                    "Remote task failed.",
                    error={
                        "remote_task_id": remote_task_id,
                        "remote_error": remote_status.get("error"),
                    },
                )

            self.set_progress(50)

            self.checkpoint()
            time.sleep(min(2., remaining))
            self.checkpoint()

    def handle_timeout(self):
        """
        Synchronous timeout cleanup.
        
        Perform only quick, best-effort local cleanup.
        If remote cleanup is required, use short timeouts and account for idempotency.
        Do not assume that the remote task has stopped.
        """
        self.logger.warning("Cleaning up after timeout.")

    def handle_interruption(self):
        """
        Synchronous interruption cleanup.

        Perform only quick local cleanup; do not block for an extended period.
        Do not directly modify task statuses or call ResultReporter.
        """
        self.logger.warning("Cleaning up after interruption.")
