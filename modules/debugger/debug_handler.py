import typing

from core.handler import Handler
from utils.logutils import Logger, Cout


class DebugHandler(Handler):
    def __init__(self, logger_name: str = None):
        self.logger = Logger(logger_name) if logger_name else Cout()

    async def execute(self) -> dict:
        self.logger.print(f'<execute>')
        return {"code": 200, "data": None}

    def checkpoint(self):
        self.logger.print(f'<checkpoint>')

    def set_progress(self, value: int):
        self.logger.print(f'<progress>: {value}')

    def add_log(
            self, message: str, level: typing.Literal["info", "error", "warning", "critical", "debug"] = "info",
            details: dict = None, parent_id: str = None
    ):
        self.logger.print(
            f'<log>: [{level.upper()}] {message}'
            + (f' | parent_id: {parent_id}' if parent_id else '')
            + (f' | details: {details}' if details else '')
        )
