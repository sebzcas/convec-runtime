import sqlalchemy

from modules.cloud.providers.openstack.resource import Server, Hypervisor
from orm.models.cloud import MigrationRecord, MigrationWhitelist, MigrationBlacklist, MigrationType, CloudPlatform
from orm.dbtools import new_session, ModelCRUD
from utils.timeutils import get_now


def is_migration_failed_last_time(migration_type: MigrationType, server: Server, target_host_ip: str) -> bool:
    with new_session(MigrationRecord) as session:
        failed_records = session.query(MigrationRecord).filter(
            MigrationRecord.migration_type == migration_type,
            MigrationRecord.platform_name == server.platform_name,
            MigrationRecord.vm_uuid == server.id,
            MigrationRecord.target_host_ip == target_host_ip,
            MigrationRecord.state == MigrationRecord.State.Failed,
            MigrationRecord.deleted_at.is_(None)
        ).all()

    if failed_records:
        return True
    return False


def get_failed_migration_records(server: Server, target_hostname: str = None) -> list[MigrationRecord]:
    with new_session(MigrationRecord) as session:
        expression = (
                (MigrationRecord.platform_name == server.platform_name) &
                (MigrationRecord.vm_uuid == server.id) &
                (MigrationRecord.state == MigrationRecord.State.Failed) &
                (MigrationRecord.enabled.is_(True)) &
                (MigrationRecord.deleted_at.is_(None)))
        if target_hostname:
            expression &= (MigrationRecord.target_host_name == target_hostname)
        failed_records: list[MigrationRecord] = session.query(MigrationRecord).filter(expression).all()

    return [x for x in failed_records]


class MigrationRecordService:
    @staticmethod
    def create_migration_record(
            exec_key: str, server: Server, source_hypervisor: Hypervisor, target_hypervisor: Hypervisor,
            platform_name: str, migration_type: MigrationType,
            task_execution_id: str = None, username: str = None,
            state: MigrationRecord.State = None, failed_reason: str = None, retries: int = None
    ) -> dict[str, int | str | MigrationRecord]:
        now = get_now()
        record = ModelCRUD.insert(
            MigrationRecord,
            MigrationRecord(
                vm_uuid=server.id, vm_ip=server.ips[0] if server.ips else None, vm_name=server.name,
                source_host_ip=source_hypervisor.ip, target_host_ip=target_hypervisor.ip,
                source_host_name=source_hypervisor.name, target_host_name=target_hypervisor.name,
                source_host_az=source_hypervisor.az, target_host_az=target_hypervisor.az,
                platform_name=platform_name, platform_type=CloudPlatform.Type.OPENSTACK,
                migration_type=migration_type, task_execution_id=task_execution_id,
                state=state if state else MigrationRecord.State.NotStarted, failed_reason=failed_reason,
                start_at=now, exec_key=exec_key, retries=retries or 0,
                extra={"server": server.to_dict()}, enabled=True,
                created_by=username, created_at=now, updated_by=username, updated_at=now))
        return {"code": 200, "data": record}

    @staticmethod
    def update_migration_record(
            record: MigrationRecord | None, server: Server,
            state: MigrationRecord.State, failed_reason: str = None, retries: int = None
    ) -> dict[str, int | str | MigrationRecord]:
        if not record:
            return {"code": 400, "message": "no record found, maybe failed to create before"}

        now = get_now()
        record.state = str(state)
        record.failed_reason = failed_reason
        record.retries = retries or (record.retries + 1)
        record.end_at = now
        record.updated_at = now
        record.extra = {"server": server.to_dict()}
        record = ModelCRUD.update(MigrationRecord, record)
        return {"code": 200, "data": record}

    @staticmethod
    def reset_migration_record(
            record: MigrationRecord
    ) -> dict[str, int | str | MigrationRecord]:
        now = get_now()
        record.enabled = False
        record.updated_at = now
        record = ModelCRUD.update(MigrationRecord, record)
        return {"code": 200, "data": record}


class MigrationWhitelistService:
    @staticmethod
    def get_migration_whitelist(
            platform_name: str, kvm_type: MigrationWhitelist.KvmType) -> list[MigrationWhitelist]:
        now = get_now()
        with new_session(MigrationWhitelist) as session:
            whitelist: list[MigrationWhitelist] = session.query(MigrationWhitelist).filter(
                MigrationWhitelist.kvm_type == kvm_type,
                MigrationWhitelist.platform_name == platform_name,
                MigrationWhitelist.effective_time < now,
                MigrationWhitelist.enabled.is_(True),
                MigrationWhitelist.deleted_at.is_(None),
                sqlalchemy.or_(
                    MigrationWhitelist.expiration_time > now,
                    MigrationWhitelist.expiration_time.is_(None)
                )
            ).all()
        return [x for x in whitelist]

    @staticmethod
    def create_migration_whitelist(
            exec_key: str, server: Server, migration_type: MigrationType,
            task_execution_id: str = None, username: str = None,
    ) -> dict[str, int | str | MigrationRecord]:
        with new_session(MigrationWhitelist) as session:
            whitelist: MigrationWhitelist | None = session.query(MigrationWhitelist).filter(
                MigrationWhitelist.kvm_type == MigrationWhitelist.KvmType.VM,
                MigrationWhitelist.platform_name == server.platform_name,
                MigrationWhitelist.vm_uuid == server.id,
                MigrationWhitelist.deleted_at.is_(None)
            ).first()
        if whitelist:
            return {"code": 302, "message": f'server "{server.id}" already exsited in whitelist', "data": whitelist}

        now = get_now()
        server_ip = server.ips[0] if server.ips else None
        whitelist = ModelCRUD.insert(MigrationWhitelist, MigrationWhitelist(
            migration_type=migration_type, kvm_type=MigrationWhitelist.KvmType.VM,

            vm_uuid=server.id, vm_ip=server_ip, vm_name=server.name, vm_az=server.az,
            host_uuid=server.id, host_ip=server_ip, host_name=server.name, host_az=server.az,

            effective_time=now, expiration_time=None,
            platform_name=server.platform_name, platform_type=CloudPlatform.Type.OPENSTACK,

            extra={"task_execution_id": task_execution_id, "exec_key": exec_key}, enabled=True,
            created_by=username, created_at=now, updated_by=username, updated_at=now))
        return {"code": 200, "data": whitelist}


class MigrationBlacklistService:
    @staticmethod
    def get_migration_blacklist(platform_name: str) -> list[MigrationBlacklist]:
        now = get_now()
        with new_session(MigrationBlacklist) as session:
            blacklist: list[MigrationBlacklist] = session.query(MigrationBlacklist).filter(
                MigrationBlacklist.platform_name == platform_name,
                MigrationBlacklist.effective_time < now,
                MigrationBlacklist.expiration_time > now,
                MigrationBlacklist.enabled.is_(True),
                MigrationBlacklist.deleted_at.is_(None)
            ).all()
        return [x for x in blacklist]

    @staticmethod
    def create_migration_blacklist(
            exec_key: str, hypervisor: Hypervisor, migration_type: MigrationType,
            task_execution_id: str = None, username: str = None,
    ) -> dict[str, int | str | MigrationRecord]:
        with new_session(MigrationBlacklist) as session:
            blacklist: MigrationBlacklist | None = session.query(MigrationBlacklist).filter(
                (MigrationBlacklist.platform_name == hypervisor.platform_name) &
                (MigrationBlacklist.host_name == hypervisor.name) &
                (MigrationBlacklist.deleted_at.is_(None))
            ).first()
            if blacklist:
                return {
                    "code": 302,
                    "message": f'hypervisor "{hypervisor.name}" already exsited in blacklist',
                    "data": blacklist
                }

        now = get_now()
        blacklist = ModelCRUD.insert(MigrationBlacklist, MigrationBlacklist(
            migration_type=str(migration_type),

            host_ip=hypervisor.ip, host_name=hypervisor.name, host_az=hypervisor.az,

            effective_time=now, expiration_time=None,
            platform_name=hypervisor.platform_name, platform_type=CloudPlatform.Type.OPENSTACK,

            extra={"task_execution_id": task_execution_id, "exec_key": exec_key}, enabled=True,
            created_by=username, created_at=now, updated_by=username, updated_at=now
        ))
        return {"code": 200, "data": blacklist}
