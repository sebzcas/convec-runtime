import enum
import uuid
import datetime

from sqlalchemy import Boolean, String, BigInteger, Integer, Uuid, DateTime
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from orm.base_model import BaseModel, BaseModelWithUUIDPrimaryKey


class CloudPlatform(BaseModel):
    __tablename__ = "cloud_platform"
    __database__ = "convec_cloud"

    name: Mapped[str] = mapped_column(String(36), nullable=False)
    alias_name: Mapped[str] = mapped_column(String(36), nullable=True)
    type: Mapped[str | None] = mapped_column(String(24), nullable=True)

    config: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    credential: Mapped[str | None] = mapped_column(String, nullable=True)

    groups: Mapped[list[str]] = mapped_column(ARRAY(String(24)), default=list, nullable=True)
    enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    class Type(enum.StrEnum):
        OPENSTACK = "OPENSTACK"
        AWS = "AWS"


class AssetServer(BaseModelWithUUIDPrimaryKey):
    __tablename__ = "asset_server"
    __database__ = "convec_cloud"

    platform_name: Mapped[str] = mapped_column(String(36), nullable=True)
    platform_type: Mapped[str] = mapped_column(String(24), nullable=True)
    global_id: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    asset_type: Mapped[str] = mapped_column(String(24), nullable=True, unique=True)

    native_id: Mapped[str] = mapped_column(String(64), nullable=True)
    hostname: Mapped[str] = mapped_column(String(36), nullable=True)
    private_ips: Mapped[list[str]] = mapped_column(ARRAY(String(39)), default=list, nullable=True)
    public_ips: Mapped[list[str]] = mapped_column(ARRAY(String(39)), default=list, nullable=True)

    name: Mapped[str] = mapped_column(String(36), nullable=True)
    owner: Mapped[str] = mapped_column(String(36), nullable=True)
    biz_status: Mapped[str] = mapped_column(String(24), nullable=True)
    landscape: Mapped[str] = mapped_column(String(24), nullable=True)
    priority: Mapped[str] = mapped_column(String(24), nullable=True)

    tags: Mapped[list[str]] = mapped_column(ARRAY(String(36)), default=list, nullable=True)
    extra: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    class AssetType(enum.StrEnum):
        VM = "VM"
        HOST = "HOST"

    class BizStatus(enum.StrEnum):
        ACTIVE = "ACTIVE"
        INACTIVE = "INACTIVE"
        MAINTENANCE = "MAINTENANCE"
        DECOMMISSIONED = "DECOMMISSIONED"

    class Landscape(enum.StrEnum):
        PRODUCTION = "Production"
        PRE_PRODUCTION = "Pre-production"

    class Priority(enum.StrEnum):
        CRITICAL = "critical"
        HIGH = "high"
        MEDIUM = "medium"
        LOW = "low"


class MigrationType(enum.StrEnum):
    CriticalBalance = "CRITICAL_BALANCE"
    ResourceBalance = "RESOURCE_BALANCE"
    ClusterBalance = "CLUSTER_BALANCE"
    FailOverRestore = "FAIL_OVER_RESTORE"
    Oneclick = "ONECLICK"
    Migration = "MIGRATION"
    Manual = "MANUAL"  # for whitelist only
    Unknown = "UNKNOWN"

    @classmethod
    def _missing_(cls, value):
        return cls.Unknown


class MigrationRecord(BaseModel):
    __tablename__ = "migration_record"
    __database__ = "convec_cloud"

    vm_uuid: Mapped[str] = mapped_column(String(36), nullable=True)
    vm_ip: Mapped[str] = mapped_column(String(39), nullable=True)
    vm_name: Mapped[str] = mapped_column(String(36), nullable=True)

    source_host_ip: Mapped[str] = mapped_column(String(39), nullable=True)
    source_host_name: Mapped[str] = mapped_column(String(36), nullable=True)
    source_host_az: Mapped[str] = mapped_column(String(36), nullable=True)
    target_host_ip: Mapped[str] = mapped_column(String(39), nullable=True)
    target_host_name: Mapped[str] = mapped_column(String(36), nullable=True)
    target_host_az: Mapped[str] = mapped_column(String(36), nullable=True)

    platform_name: Mapped[str] = mapped_column(String(36), nullable=True)
    platform_type: Mapped[str] = mapped_column(String(24), nullable=True)

    migration_type: Mapped[str] = mapped_column(String(24), nullable=True)
    state: Mapped[str] = mapped_column(String(24), nullable=True)
    failed_reason: Mapped[str] = mapped_column(String(), nullable=True)

    start_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    end_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    exec_key: Mapped[str] = mapped_column(String(36), nullable=True)
    retries: Mapped[int] = mapped_column(Integer(), nullable=True)

    task_execution_id: Mapped[uuid.UUID | str] = mapped_column(Uuid(as_uuid=True), nullable=True)

    extra: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    class State(enum.StrEnum):
        NotStarted = "NOT_STARTED"
        Active = "ACTIVE"
        Completed = "COMPLETED"
        Failed = "FAILED"
        Timeout = "TIMEOUT"


class MigrationWhitelist(BaseModel):
    __tablename__ = "migration_whitelist"
    __database__ = "convec_cloud"

    migration_type: Mapped[str] = mapped_column(String(24), nullable=True)
    kvm_type: Mapped[str] = mapped_column(String(24), nullable=True)

    host_uuid: Mapped[str] = mapped_column(String(36), nullable=True)
    host_ip: Mapped[str] = mapped_column(String(39), nullable=True)
    host_name: Mapped[str] = mapped_column(String(36), nullable=True)
    host_az: Mapped[str] = mapped_column(String(36), nullable=True)

    vm_uuid: Mapped[str] = mapped_column(String(36), nullable=True)
    vm_ip: Mapped[str] = mapped_column(String(39), nullable=True)
    vm_name: Mapped[str] = mapped_column(String(36), nullable=True)
    vm_az: Mapped[str] = mapped_column(String(36), nullable=True)

    effective_time: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expiration_time: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    platform_name: Mapped[str] = mapped_column(String(36), nullable=True)
    platform_type: Mapped[str] = mapped_column(String(24), nullable=True)

    class KvmType(enum.StrEnum):
        HOST = "HOST"
        VM = "VM"


class MigrationBlacklist(BaseModel):
    __tablename__ = "migration_blacklist"
    __database__ = "convec_cloud"

    migration_type: Mapped[str] = mapped_column(String(24), nullable=True)

    host_uuid: Mapped[str] = mapped_column(String(36), nullable=True)
    host_ip: Mapped[str] = mapped_column(String(39), nullable=True)
    host_name: Mapped[str] = mapped_column(String(36), nullable=True)
    host_az: Mapped[str] = mapped_column(String(36), nullable=True)

    effective_time: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expiration_time: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    platform_name: Mapped[str] = mapped_column(String(36), nullable=True)
    platform_type: Mapped[str] = mapped_column(String(24), nullable=True)


class Cluster(BaseModel):
    __tablename__ = "cluster"
    __database__ = "convec_cloud"

    name: Mapped[str] = mapped_column(String(64), nullable=True)
    exec_key: Mapped[str] = mapped_column(String(36), nullable=True)


class ClusterMember(BaseModel):
    __tablename__ = "cluster_member"
    __database__ = "convec_cloud"

    cluster_id: Mapped[int] = mapped_column(BigInteger, nullable=True)
    cluster_name: Mapped[str] = mapped_column(String(64), nullable=True)

    vm_uuid: Mapped[str] = mapped_column(String(36), nullable=True)
    vm_ip: Mapped[str] = mapped_column(String(39), nullable=True)
    vm_name: Mapped[str] = mapped_column(String(36), nullable=True)

    platform_name: Mapped[str] = mapped_column(String(36), nullable=True)
    platform_type: Mapped[str] = mapped_column(String(24), nullable=True)
    az: Mapped[str] = mapped_column(String(36), nullable=True)

    priority: Mapped[str] = mapped_column(String(24), nullable=True)
    landscape: Mapped[str] = mapped_column(String(24), nullable=True)

    exec_key: Mapped[str] = mapped_column(String(64), nullable=True)
