import asyncio
import time
import httpx

from core.handler import AsyncHandler, HandlerExecutionError


class AsyncTaskHandler(AsyncHandler):
    async def handle(self, parameters: dict) -> dict:
        """
        Asynchronously create a remote task and poll for its result.

        - Use httpx.AsyncClient to send asynchronous HTTP requests.
        - Set reasonable timeouts for all requests.
        - Use await self.checkpoint() to check the execution status.
        - Use await asyncio.sleep() to wait.
        - Use await self.set_progress() to update progress.
        - Use stable idempotency keys for requests with side effects.
        - Require Reconciliation when the outcome of remote side effects is uncertain.
        """
        api_url = parameters["api_url"]
        resource_name = parameters["resource_name"]

        idempotency_key = f"convec-create-{self.task_instance_id}"

        timeout = httpx.Timeout(
            connect=5,
            read=30,
            write=30,
            pool=5,
        )

        await self.checkpoint()
        await self.set_progress(5)

        async with httpx.AsyncClient(timeout=timeout) as client:
            try:
                response = await client.post(
                    f"{api_url}/tasks",
                    json={"name": resource_name},
                    headers={"Idempotency-Key": idempotency_key},
                )
                response.raise_for_status()
                submission = response.json()

            except httpx.TimeoutException as e:
                raise HandlerExecutionError(
                    "Remote submission outcome is uncertain.",
                    error={
                        "type": type(e).__name__,
                        "message": str(e),
                        "idempotency_key": idempotency_key,
                    },
                    reconciliation_required=True,
                ) from e

            await self.checkpoint()

            remote_task_id = submission["task_id"]
            await self.set_progress(20)

            deadline = time.monotonic() + 300

            while True:
                await self.checkpoint()

                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise HandlerExecutionError(
                        "Remote task polling deadline exceeded.",
                        error={"remote_task_id": remote_task_id},
                        reconciliation_required=True,
                    )

                try:
                    response = await client.get(
                        f"{api_url}/tasks/{remote_task_id}",
                    )
                    response.raise_for_status()
                    remote_status = response.json()

                except httpx.TimeoutException as e:
                    raise HandlerExecutionError(
                        "Remote task status query timed out.",
                        error={
                            "type": type(e).__name__,
                            "message": str(e),
                            "remote_task_id": remote_task_id,
                        },
                        retryable=True,
                    ) from e

                await self.checkpoint()

                status = remote_status["status"]

                if status == "SUCCEEDED":
                    await self.set_progress(100)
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

                await self.set_progress(50)

                await self.checkpoint()
                await asyncio.sleep(min(2., remaining))
                await self.checkpoint()

    async def handle_timeout(self):
        """
        Asynchronous timeout cleanup hook.

        - May call an asynchronous HTTP API to cancel the remote task.
        - External requests must have timeouts configured.
        - Cleanup should be idempotent and have a clearly defined maximum wait time.
        - Do not directly modify TaskExecution or TaskInstance statuses.
        - Do not call ResultReporter.
        """
        self.logger.warning("Cleaning up after timeout.")

        # # Example: If remote_task_id is available, an asynchronous cancellation API can be called.
        # await client.post(
        #     f"{api_url}/tasks/{remote_task_id}/cancel",
        #     timeout=httpx.Timeout(5.0),
        # )

    async def handle_interruption(self):
        """
        Asynchronous interruption cleanup hook.

        - May await asynchronous resource cleanup operations.
        - Remote cancellation requests must have timeouts configured and be idempotent.
        - Do not assume that the remote operation has stopped.
        - Do not directly modify task statuses or report results.
        """
        self.logger.warning("Cleaning up after interruption.")

        # # Example: Asynchronously close clients or resources created by the Handler.
        # await self.client.aclose()
