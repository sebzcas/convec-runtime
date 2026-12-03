import datetime
import enum

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, String, Uuid
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from orm.base_model import BaseModel, BaseModelWithUUIDPrimaryKey


class Worker(BaseModel):
    __tablename__ = "worker"
    __database__ = "convec_control"

    name: Mapped[str] = mapped_column(String(100), nullable=False)
    type: Mapped[str | None] = mapped_column(String(24), nullable=True)
    groups: Mapped[list[str]] = mapped_column(ARRAY(String(24)), default=list, nullable=False)
    config: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)

    status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    heartbeat_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    class Type(enum.StrEnum):
        DEFAULT = "DEFAULT"

        @classmethod
        def _missing_(cls, value):
            return cls.DEFAULT

    class Status(enum.StrEnum):
        ONLINE = "ONLINE"
        OFFLINE = "OFFLINE"

    class Operation(enum.StrEnum):
        InstantiateTask = "instantiate_task"
        RetryTaskInstance = "retry_task_instance"


class TaskDefinition(BaseModel):
    __tablename__ = "task_definition"
    __database__ = "convec_control"

    definition_key: Mapped[str] = mapped_column(String(100), nullable=False)
    handler_key: Mapped[str | None] = mapped_column(String(100), nullable=True)
    name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    parameters: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)
    config: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)


class Task(BaseModel):
    __tablename__ = "task"
    __database__ = "convec_control"

    name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    type: Mapped[str | None] = mapped_column(String(24), nullable=True)
    definition_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    parameters: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)
    config: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)

    class Type(enum.StrEnum):
        TASK = "TASK"
        BATCH = "BATCH"
        WORKFLOW = "WORKFLOW"

        @classmethod
        def _missing_(cls, value):
            return cls.TASK

    class BatchExecutionMode(enum.StrEnum):
        Sequential = "SEQUENTIAL"
        Parallel = "PARALLEL"

        @classmethod
        def _missing_(cls, value):
            return cls.Sequential


class Schedule(BaseModel):
    class Meta:
        db_table = "schedule"
        verbose_name = "schedule"
        verbose_name_plural = verbose_name

    __tablename__ = "schedule"
    __database__ = "convec_control"

    task_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    trigger_type: Mapped[str | None] = mapped_column(String(24), nullable=True)
    trigger_kwargs: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)
    name: Mapped[str | None] = mapped_column(String(100), nullable=True)

    enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    next_run_time: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_time: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    class TriggerType(enum.StrEnum):
        INTERVAL = "interval"
        DATE = "date"
        CRON = "cron"

    class Status(enum.StrEnum):
        RUNNING = "running"
        PAUSED = "paused"
        STOPPED = "stopped"
        ERROR = "error"

    @property
    def job_id(self) -> str:
        return f"Schedule-{self.id}"


class TaskInstance(BaseModelWithUUIDPrimaryKey):
    __tablename__ = "task_instance"
    __database__ = "convec_control"

    type: Mapped[str | None] = mapped_column(String(24), nullable=True)
    parent_id: Mapped[str | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    zindex: Mapped[int | None] = mapped_column(Integer, nullable=True)
    name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    parameters: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)
    config: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)
    task_definition_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    task_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    schedule_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    result: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)
    extinfo: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)

    started_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    canceled_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    interrupt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    progress: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    source: Mapped[str | None] = mapped_column(String(24), nullable=True)
    group: Mapped[str | None] = mapped_column(String(24), nullable=True)
    idem_key: Mapped[str | None] = mapped_column(String(100), nullable=True)

    class Status(enum.StrEnum):
        PENDING = "PENDING"
        RUNNING = "RUNNING"
        RETRYING = "RETRYING"
        SUCCEEDED = "SUCCEEDED"
        FAILED = "FAILED"
        CANCELING = "CANCELING"
        CANCELED = "CANCELED"
        TIMEOUT = "TIMEOUT"
        NEEDS_RECONCILIATION = "NEEDS_RECONCILIATION"
        PARTIALLY_FAILED = "PARTIALLY_FAILED"

        @classmethod
        def _missing_(cls, value):
            return cls.PENDING

        @staticmethod
        def active_statuses() -> set["TaskInstance.Status", ...]:
            return {
                TaskInstance.Status.PENDING,
                TaskInstance.Status.RUNNING,
                TaskInstance.Status.RETRYING,
                TaskInstance.Status.CANCELING
            }


class TaskExecution(BaseModelWithUUIDPrimaryKey):
    __tablename__ = "task_execution"
    __database__ = "convec_control"

    task_instance_id: Mapped[str | None] = mapped_column(Uuid(as_uuid=True), nullable=True)

    status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    result: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)

    started_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    canceled_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    interrupt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    progress: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    consumer: Mapped[str | None] = mapped_column(String(100), nullable=True)
    group: Mapped[str | None] = mapped_column(String(24), nullable=True)

    exec_index: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    heartbeat_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_expires_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    fencing_token: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    dispatch_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    dispatch_detail: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)
    dispatched_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dispatching_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dispatch_token: Mapped[str | None] = mapped_column(Uuid(as_uuid=True), nullable=True)

    fetched_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    class Status(enum.StrEnum):
        PENDING = "PENDING"
        RUNNING = "RUNNING"
        SUCCEEDED = "SUCCEEDED"
        FAILED = "FAILED"
        CANCELING = "CANCELING"
        CANCELED = "CANCELED"
        TIMEOUT = "TIMEOUT"
        NEEDS_RECONCILIATION = "NEEDS_RECONCILIATION"

        @classmethod
        def _missing_(cls, value):
            return cls.PENDING

        @staticmethod
        def active_statuses() -> set["TaskExecution.Status", ...]:
            return {
                TaskExecution.Status.PENDING,
                TaskExecution.Status.RUNNING,
                TaskExecution.Status.CANCELING
            }

    class DispatchStatus(enum.StrEnum):
        PENDING = "PENDING"
        PUBLISHED = "PUBLISHED"
        FAILED = "FAILED"
        UNKNOWN = "UNKNOWN"

        @classmethod
        def _missing_(cls, value):
            return cls.UNKNOWN


class HistoryTaskInstance(BaseModelWithUUIDPrimaryKey):
    __tablename__ = "history_task_instance"
    __database__ = "convec_control"

    type: Mapped[str | None] = mapped_column(String(24), nullable=True)
    parent_id: Mapped[str | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    zindex: Mapped[int | None] = mapped_column(Integer, nullable=True)
    name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    parameters: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)
    config: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)
    task_definition_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    task_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    schedule_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    result: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)
    extinfo: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)

    started_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    canceled_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    interrupt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    progress: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    source: Mapped[str | None] = mapped_column(String(24), nullable=True)
    group: Mapped[str | None] = mapped_column(String(24), nullable=True)
    idem_key: Mapped[str | None] = mapped_column(String(100), nullable=True)


class HistoryTaskExecution(BaseModelWithUUIDPrimaryKey):
    __tablename__ = "history_task_execution"
    __database__ = "convec_control"

    task_instance_id: Mapped[str | None] = mapped_column(Uuid(as_uuid=True), nullable=True)

    status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    result: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)

    started_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    canceled_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    interrupt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    progress: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    consumer: Mapped[str | None] = mapped_column(String(100), nullable=True)
    group: Mapped[str | None] = mapped_column(String(24), nullable=True)

    exec_index: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    heartbeat_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_expires_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    fencing_token: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    dispatch_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    dispatch_detail: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)
    dispatched_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
