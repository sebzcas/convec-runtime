import uuid
import datetime
import enum

from sqlalchemy import DateTime, Integer, String, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from orm.base_model import BaseModelWithUUIDPrimaryKey


class TaskTransactionLog(BaseModelWithUUIDPrimaryKey):
    __tablename__ = "task_transaction_log"
    __database__ = "convec_control"

    wsn: Mapped[str] = mapped_column(String(64), nullable=True)
    task_execution_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    type: Mapped[str] = mapped_column(String(24), nullable=True)
    action_key: Mapped[str] = mapped_column(String(24), nullable=True)

    zindex: Mapped[int] = mapped_column(Integer(), nullable=True)
    assoc_zindex: Mapped[int] = mapped_column(Integer(), nullable=True)

    state: Mapped[str] = mapped_column(String(24), nullable=True)
    error: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    contextdata: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    started_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    class State(enum.StrEnum):
        EXECUTING = "EXECUTING"
        EXECUTED = "EXECUTED"
        EXECUTE_FAILED = "EXECUTE_FAILED"
        REVERTING = "REVERTING"
        REVERTED = "REVERTED"
        REVERT_FAILED = "REVERT_FAILED"

        @staticmethod
        def terminal_states() -> set["TaskTransactionLog.State"]:
            return {
                TaskTransactionLog.State.EXECUTED, TaskTransactionLog.State.EXECUTE_FAILED,
                TaskTransactionLog.State.REVERTED, TaskTransactionLog.State.REVERT_FAILED
            }

    class Type(enum.StrEnum):
        HEADER = "H"
        EXECUTE = "EXE"
        ROLLBACK = "RBK"
