import uuid
import datetime

from sqlalchemy import BigInteger, DateTime, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import Uuid
import sqlalchemy


class DeclarativeBaseModel(DeclarativeBase):
    __abstract__ = True

    def dict(self) -> dict:
        return {column.name: getattr(self, column.name) for column in getattr(self, "__table__").columns}


class BaseModel(DeclarativeBaseModel):
    __abstract__ = True

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)

    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sqlalchemy.func.current_timestamp())
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sqlalchemy.func.current_timestamp())
    deleted_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)

    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    deleted_by: Mapped[str | None] = mapped_column(String(36), nullable=True)

    @classmethod
    def field_exists(cls, field: str) -> bool:
        return field in cls.__table__.columns


class BaseModelWithUUIDPrimaryKey(BaseModel):
    __abstract__ = True

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=sqlalchemy.text("gen_random_uuid()")
    )
