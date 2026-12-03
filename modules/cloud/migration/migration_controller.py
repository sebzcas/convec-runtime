from concurrent.futures import ThreadPoolExecutor, wait
import typing
import time
import datetime

from core.handler import SyncHandler
from modules.cloud.migration.services.migration_service import (
    MigrationRecordService, MigrationWhitelistService, MigrationBlacklistService, get_failed_migration_records
)
from modules.cloud.migration.services.allocation_service import Allocation, AllocationConfig, AllocationConfigHelper
from modules.cloud.migration.services.openstacksdk_service import (
    migrate, reset_state, RespWithServer
)
from modules.cloud.migration.services.resource import FailedServer
from modules.cloud.providers.openstack.provider import OpenStackProvider
from modules.cloud.providers.openstack.resource import Server, Hypervisor
from orm.models.cloud import MigrationRecord, MigrationType
from utils.logutils import Logger
from utils.iputils import ping


def _migrate_server(
        handler: SyncHandler, opi: OpenStackProvider,
        server: Server, target_hypervisors: list[Hypervisor],
        allocation_configs: list[AllocationConfig] = (),
        migration_type: MigrationType = None,
        task_execution_id: str = None, username: str = None
) -> RespWithServer:
    if not (target_hostnames := [h.name for h in target_hypervisors]):
        return {"code": 204, "message": "no target hostname allocated", "data": server}
    
    allocation_configs = AllocationConfigHelper.init_configs(target_hostnames, allocation_configs)

    # logdir <- "logs/handlers/.../migrations-`task_execution_id`/`platform_name`/"
    logdir = handler.logger.directory
    this_logger = Logger(f'Server:{server.id}', directory=logdir, fmt="[%(asctime)s] * %(message)s")

    prefix = f'{server.id} ->'  # "MigrationEngine.Migrate ->"
    warning_prefix = f'{server.id} (waring) ->'  # "MigrationEngine.Migrate.warning ->"

    this_logger.print(f'{prefix} ST: {server.id} ===> {target_hostnames}')

    if not (source_hypervisor := opi.find_hypervisor(server.hypervisor_hostname)):
        source_hypervisor = Hypervisor({"name": server.hypervisor_hostname})
        this_logger.print(warning_prefix, f'no source hypervisor "{server.hypervisor_hostname}" found')

    migration_exec_key = datetime.datetime.now().strftime("%Y%m%d%H%M%S.%f")

    final_resp: RespWithServer = {"code": 520, "message": "failed to migrate server", "data": server}
    final_target_hypervisor: Hypervisor | None = None

    # Pre-migration checks:
    # 1. Ping the VM first; if unreachable, exit without performing any operations
    # 2. If reachable, record the following information:
    # vm_uuid, host, power_state, task_state, vm_state, az, name, status, volumes, security_group, IP, etc.
    this_logger.print(f'{prefix} st: check before migration')
    start_time = time.time()

    server_ip = server.ips[0] if server.ips else ""
    for this_ip in server.ips:
        if this_ip.startswith("10."):
            server_ip = this_ip
            break
    this_logger.print(f'{prefix} got "{server_ip}" as server ip from {server.ips}')

    if server_ip.startswith("10.") and (ping_resp := ping(server_ip))["code"] >= 400:
        this_logger.print(f'{warning_prefix} failed to ping server before migration: {ping_resp}')
        if (resp := MigrationWhitelistService.create_migration_whitelist(
                migration_exec_key, server,
                migration_type=migration_type, task_execution_id=task_execution_id, username=username))["code"] >= 400:
            this_logger.print(f'{warning_prefix} failed to create whitelist: {resp}')
        if (resp := MigrationRecordService.create_migration_record(
                migration_exec_key, server,
                source_hypervisor=source_hypervisor, target_hypervisor=Hypervisor({
                    "name": target_hostnames[0] if target_hostnames else ""}),
                platform_name=opi.platform_name, migration_type=migration_type,
                task_execution_id=task_execution_id, username=username,
                state=MigrationRecord.State.Failed, failed_reason="Address unreachable via ping before migration"
        ))["code"] >= 400:
            this_logger.print(f'{warning_prefix} failed to create record: {resp}')
        return {"code": 401, "message": "Address unreachable via ping before migration", "data": server}
    this_logger.print(f'{prefix} nd: checked before migration ({(time.time() - start_time):.2f}s)')

    glob_start_time = time.time()

    index = -1
    for target_hypervisor in target_hypervisors:
        index += 1
        alloc_config = allocation_configs[index]

        migration_state = MigrationRecord.State.Active

        if (resp := MigrationRecordService.create_migration_record(
                migration_exec_key, server, source_hypervisor=source_hypervisor, target_hypervisor=target_hypervisor,
                platform_name=opi.platform_name, migration_type=migration_type,
                task_execution_id=task_execution_id, username=username,
                state=migration_state
        ))["code"] >= 400:
            this_logger.print(f'{warning_prefix} failed to create record to target "{target_hypervisor.name}": {resp}')
            migration_record = None
        else:
            migration_record: MigrationRecord | None = resp["data"]

        retries = alloc_config["retries"]
        for i in range(1 + retries):
            force = alloc_config["force"][i]
            timeout = alloc_config["timeout"][i]
            postfix = f'[{i + 1} / {1 + retries}] force: {int(force)}, timeout: {timeout}'
            this_logger.print(f'{prefix} st: ===> {target_hypervisor.name} {postfix}')
            start_time = time.time()
            final_resp = migrate(opi, server, target_hypervisor.name, force=force, timeout=timeout)
            running_time = time.time() - start_time
            if final_resp["code"] < 400:
                migration_state = MigrationRecord.State.Completed
                this_logger.print(f'{prefix} nd: =v=> {target_hypervisor.name} {postfix} ({running_time:.2f}s)')
                break
            this_logger.print(
                f'{prefix} nd: =X=> {target_hypervisor.name} {postfix} ({running_time:.2f}s)',
                f'[{final_resp["code"]}]', final_resp.get("message", ""))
            if final_resp["code"] in (504,):
                migration_state = MigrationRecord.State.Timeout
                break
            migration_state = MigrationRecord.State.Failed
        server: Server = final_resp["data"]

        # Post-migration checks:
        # 1. Record uuid, host, power_state, task_state, vm_state, az, name, status, volumes, security_group, IP, etc.
        # 2. Reset VMs in the error state to active after migration
        if migration_record and (resp := MigrationRecordService.update_migration_record(
                migration_record, server,
                state=migration_state, failed_reason=final_resp.get("message"), retries=retries))["code"] >= 400:
            this_logger.print(f'{warning_prefix} failed to update record to target "{target_hypervisor.name}": {resp}')
        if str(server.status).lower() == "error":
            reset_state(opi, server, "active")

        final_target_hypervisor = target_hypervisor
        # < 400: completed, < 500: error, >= 500: failed, 504: timeout
        if not (400 <= final_resp["code"] < 500):  # completed | failed | timeout
            break

    if len(failed_migration_records := get_failed_migration_records(server)) >= 3:
        if (resp := MigrationWhitelistService.create_migration_whitelist(
                migration_exec_key, server,
                migration_type=migration_type, task_execution_id=task_execution_id, username=username))["code"] >= 400:
            this_logger.print(f'{warning_prefix} failed to create whitelist: {resp}')
        else:
            for migration_record in failed_migration_records:
                MigrationRecordService.reset_migration_record(migration_record)

    if final_resp["code"] == 507:  # No valid host was found. There are not enough hosts available.
        if (resp := MigrationBlacklistService.create_migration_blacklist(
                migration_exec_key, final_target_hypervisor,
                migration_type=migration_type, task_execution_id=task_execution_id, username=username))["code"] >= 400:
            this_logger.print(f'{warning_prefix} failed to create blacklist: {resp}')

    if final_resp["code"] >= 400:
        this_logger.print(f'{prefix} ND: =X=> {target_hostnames} ({(time.time() - glob_start_time):.2f}s)')
        return final_resp

    if final_resp["code"] >= 400:
        this_logger.print(f"{prefix} ND: =X=> {final_target_hypervisor.name} ({(time.time() - glob_start_time):.2f}s)")
    else:
        this_logger.print(f'{prefix} ND: =v=> {final_target_hypervisor.name} ({(time.time() - glob_start_time):.2f}s)')
    return final_resp


class RespWithFailedServers(typing.TypedDict):
    code: int
    message: str
    data: list[Server]
    failed: list[FailedServer]
    skipped: list[FailedServer]


def _migrate_allocations(
        handler: SyncHandler, allocations: list[Allocation],
        migration_type: MigrationType, username: str,
) -> RespWithFailedServers:
    task_execution_id = handler.task_execution_id

    results: list[Server] = []
    failed_servers: list[FailedServer] = []
    skipped_servers: list[FailedServer] = []
    for alloc in allocations:
        resp = _migrate_server(
            handler, alloc.opi, alloc.server, alloc.target_hypervisors, alloc.configs,
            migration_type=migration_type, task_execution_id=task_execution_id, username=username
        )
        results.append(resp["data"])
        if resp["code"] >= 400:  # and resp["code"] not in (504,):
            failed_server = FailedServer(resp["data"])
            failed_server.failed_code = resp["code"]
            failed_server.failed_reason = resp.get("message", "")
            failed_servers.append(failed_server)
        elif resp["code"] == 205:
            skipped_server = FailedServer(resp["data"])
            skipped_server.failed_code = resp["code"]
            skipped_server.failed_reason = resp.get("message", "")
            skipped_servers.append(skipped_server)
    return {"code": 200, "message": "", "data": results, "failed": failed_servers, "skipped": skipped_servers}


def migrate_in_order(
        handler: SyncHandler, allocations: list[Allocation],
        migration_type: MigrationType, username: str,
        timeout: float = None
) -> RespWithFailedServers:
    return _migrate_allocations(handler, allocations, migration_type, username)


def _run_migration_tasks(
        task_args: list[tuple], timeout: float = None
) -> RespWithFailedServers:
    results: list[Server] = []
    failed_servers: list[FailedServer] = []
    skipped_servers: list[FailedServer] = []

    if not task_args:
        return {
            "code": 200, "message": "",
            "data": results, "failed": failed_servers, "skipped": skipped_servers
        }

    executor = ThreadPoolExecutor(max_workers=min(32, len(task_args)))
    futures = [
        executor.submit(_migrate_allocations, *args)
        for args in task_args
    ]

    try:
        done, pending = wait(futures, timeout=timeout)

        errors = []
        for future in futures:
            if future not in done:
                continue

            try:
                ar = future.result()
                results.extend(ar["data"])
                failed_servers.extend(ar["failed"])
                skipped_servers.extend(ar["skipped"])
            except Exception as e:
                errors.append(str(e))

        if pending:
            code = 504
            message = f"Migration tasks timed out; {len(pending)} tasks are still pending"
        elif errors:
            code = 500
            message = f"Some migration tasks failed: {'; '.join(errors)}"
        else:
            code = 200
            message = ""

        return {
            "code": code,
            "message": message,
            "data": results,
            "failed": failed_servers,
            "skipped": skipped_servers
        }
    finally:
        for future in futures:
            if not future.done():
                future.cancel()
        executor.shutdown(wait=False, cancel_futures=True)


def migrate_from_sources(
        handler: SyncHandler, allocations: list[Allocation],
        migration_type: MigrationType, username: str,
        timeout: float = None
) -> RespWithFailedServers:
    platform2host2allocations_map: dict[str, dict[str, list[Allocation]]] = dict()

    for alloc in allocations:
        platform_name = alloc.opi.platform_name
        source_hostname = alloc.server.hypervisor_hostname

        if platform_name not in platform2host2allocations_map:
            platform2host2allocations_map[platform_name] = dict()
        if source_hostname not in platform2host2allocations_map[platform_name]:
            platform2host2allocations_map[platform_name][source_hostname] = []

        platform2host2allocations_map[platform_name][source_hostname].append(alloc)

    task_args = [
        (
            handler,
            host_allocations,
            migration_type,
            username
        )
        for host2allocations in platform2host2allocations_map.values()
        for host_allocations in host2allocations.values()
    ]

    return _run_migration_tasks(task_args, timeout=timeout)


def migrate_in_parallel(
        handler: SyncHandler, allocations: list[Allocation],
        migration_type: MigrationType, username: str,
        timeout: float = None
) -> RespWithFailedServers:
    task_args = [
        (
            handler,
            [alloc],
            migration_type,
            username
        )
        for alloc in allocations
    ]

    return _run_migration_tasks(task_args, timeout=timeout)
