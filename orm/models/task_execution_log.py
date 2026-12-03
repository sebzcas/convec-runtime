import enum
import uuid

from sqlalchemy import BigInteger, String, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from orm.base_model import BaseModel


class TaskExecutionLog(BaseModel):
    __tablename__ = "task_execution_log"
    __database__ = "convec_control"

    task_execution_id: Mapped[uuid.UUID | str] = mapped_column(Uuid(as_uuid=True), nullable=True)
    task_instance_id: Mapped[uuid.UUID | str] = mapped_column(Uuid(as_uuid=True), nullable=True)

    level: Mapped[str] = mapped_column(String(16), nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=True)

    parent_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    details: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    class Level(enum.StrEnum):
        DEBUG = "DEBUG"
        INFO = "INFO"
        WARNING = "WARNING"
        ERROR = "ERROR"
        CRITICAL = "CRITICAL"
