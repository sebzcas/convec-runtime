import time

from core.handler import SyncHandler, HandlerExecutionResult


class HelloHandler(SyncHandler):
    def handle(self, parameters: dict) -> HandlerExecutionResult:
        message = parameters.get("message", "")
        self.logger.print(f"ST {message}")

        duration = parameters.get("duration", 10)
        error = parameters.get("error", -1)

        from global_context import get_global_context
        g_ctx = get_global_context()
        print(f'lease_duration -> {g_ctx.config["runtime"]["lease_duration"]}')

        count = 0
        while count < duration:
            self.checkpoint()
            if count == error:
                raise Exception("ERR: manual-error")
            self.logger.print(f"{message}: {count + 1}s ...")
            self.set_progress(int((count + 1) / duration * 100))
            time.sleep(1)
            count += 1

        self.logger.print(f"ND {message}")
        return HandlerExecutionResult.parse({"code": 200, "data": "world"})

    def handle_timeout(self) -> HandlerExecutionResult:
        print("Hello.Timeout")
        return HandlerExecutionResult.parse({"code": 200, "data": "hello timeout"})

    def handle_interruption(self) -> HandlerExecutionResult:
        print("Hello.Interruption")
        return HandlerExecutionResult.parse({"code": 200, "data": "hello interruption"})
