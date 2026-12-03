import typing
import time

from core.handler import SyncHandler, HandlerExecutionResult
from handlers.balance.critical_balance.controllers import allocation_controller
from modules.inspection.inspectors.inspection_service import inspect_servers_or_hypervisors
from modules.cloud.migration.migration_controller import migrate_in_parallel, RespWithFailedServers, FailedServer
from modules.cloud.migration.services.allocation_service import (
    Allocation, AllocationConfigHelper, substantiate_allocations
)
from modules.cloud.providers import provider_factory
from modules.cloud.providers.openstack.provider import OpenStackProvider
from modules.cloud.providers.openstack.resource import Server
from orm.models.cloud import CloudPlatform
from utils.validators import validate_required_fields
from utils import printutils


class CriticalBalanceHandler(SyncHandler):
    def handle(self, parameters: dict) -> HandlerExecutionResult:
        self.add_log(f"Starting Critical application balancing (TaskExecutionId: {self.task_execution_id})")

        # variables -> {
        #   "platform_name": str  // a specific resource balance task
        #   "azs": [str, ...]  // availability zones to balance
        #   "config": {
        #     "delta_threshold": float,   // Allowed imbalance in the number of VMs, default is 100%
        #     "max_migrations": int,      // Maximum number of migrations per balancing run, default is 1
        #     "weight_vol": float,        // Disk count balancing weight (0 ~ 1), default is 0.5
        #     "weight_ram": float,        // Memory capacity balancing weight (0 ~ 1), default is 0.5
        #     "target_max_usage": float,  // Target maximum memory utilization of the host (%), default is 90%
        #   }
        # }
        variables = parameters or dict()

        if (resp := validate_required_fields(variables, fields := ("platform_name",)))["code"] >= 400:
            self.logger.print(resp["message"])
            self.add_log(f'Invalid input parameters: required fields are {", ".join(fields)}', level="error")
            return HandlerExecutionResult.parse(resp)
        platform_name = variables["platform_name"]
        azs = variables.get("azs") or []
        config = allocation_controller.CriticalBalanceConfig(variables.get("config") or dict())

        self.logger.print("Variables ->", variables)
        self.add_log('Input parameter validation completed')

        opi = typing.cast(OpenStackProvider, provider_factory.create_connected(
            platform_name, provider_type=CloudPlatform.Type.OPENSTACK
        ))
        self.logger.print(f"PlatformName[connected] -> {platform_name}")

        self.logger.print("LoadHypervisorsWithUsages -> ST")
        hypervisors = opi.list_hypervisors()
        hypervisors_with_usages = inspect_servers_or_hypervisors(opi, hypervisors, targets=("usage",))
        self.logger.print(f'LoadHypervisorsWithUsages -> ND: {len(hypervisors_with_usages)} total')

        hypervisors_with_usages = [h for h in hypervisors_with_usages if str(h.state).lower() == "up"]

        self.logger.print("LoadServersWithCMDB -> ST")
        servers = opi.list_servers()
        servers_with_cmdb = inspect_servers_or_hypervisors(opi, servers, targets=("biz",))
        self.logger.print(f'LoadServersWithCMDB -> ND: {len(servers_with_cmdb)} total')

        self.set_progress(10)

        self.logger.print("begin to allocate")
        self.add_log("Starting Critical application balancing plan generation")
        
        az2allocations_map: dict[str, list[Allocation]] = dict()
        for az in azs:
            hypervisors_with_usages = [
                h for h in hypervisors_with_usages if h.platform_name == platform_name and h.az == az]
            servers_with_cmdb = [
                s for s in servers_with_cmdb if s.platform_name == platform_name and s.az == az]

            htable = {x.name: {
                "name": x.name, "ip": x.ip, "az": x.az,
                "mem": x.usage_info.mem_usage, "mem_total": x.usage_info.mem_total,
                "status": x.status, "state": x.state,
                "critical": len([
                    s for s in servers_with_cmdb
                    if s.hypervisor_hostname == x.name and str(s.priority).lower() == "critical"]),
                "servers": len([s for s in servers_with_cmdb if s.hypervisor_hostname == x.name]),
                "vol": sum([len(s.attached_volumes) for s in servers_with_cmdb
                            if s.hypervisor_hostname == x.name and str(s.priority).lower() == "critical"]),
                "ram": sum([
                    s.ram // 1024 for s in servers_with_cmdb
                    if s.hypervisor_hostname == x.name and str(s.priority).lower() == "critical"])
            } for x in hypervisors_with_usages}
            self.logger.print(f"Hypervisors (Up:{len(hypervisors_with_usages)}):")
            self.logger.print("\n" + printutils.tabulate(
                sorted(list(htable.values()), key=(lambda x: (x["critical"], x["vol"], x["ram"])), reverse=True)))

            # [hypervisor&usage, ...] -> allocations;
            resp = allocation_controller.allocate(
                self, platform_name, az, hypervisors_with_usages, servers_with_cmdb, config
            )
            if resp["code"] >= 400:
                continue
            this_allocations: list[Allocation] = resp["data"]
            az2allocations_map[az] = this_allocations
        
        self.logger.print("complete to allocate")
        self.add_log("Plan generation completed")

        self.set_progress(28)

        # allocations -> substantiated_allocations;
        self.logger.print("begin to substantiate allocations")
        self.add_log("Starting resource preparation for migration")
        allocations: list[Allocation] = []
        for az in az2allocations_map:
            allocations.extend(az2allocations_map[az])
        self.logger.print(f"All Allocations ({len(allocations)}):")
        self.logger.print("\n" + printutils.tabulate([{
            "platform_name": a.platform_name, "server_id": a.server.id, "target_hostnames": a.target_hostnames,
            "configs": [AllocationConfigHelper.parse_to_input(cfg) for cfg in a.configs]
        } for a in allocations]))
        if not allocations:
            self.logger.print("no allocation")
            self.add_log("Critical applications are already balanced; no migration required")
            self.set_progress(100)
            return HandlerExecutionResult.parse({"code": 200, "data": None})

        ori_allocations = allocations
        if (resp := substantiate_allocations(allocations))["code"] >= 400:
            self.logger.print("SubstantiateAllocations.error -> " + resp["message"])
            self.add_log("Failed to retrieve migration resources")
            return HandlerExecutionResult.parse(resp)
        allocations: list[Allocation] = resp["data"]
        if resp["code"] >= 300:
            self.logger.print("SubstantiateAllocations.warning -> " + resp["message"])
            new_alloc_keys = {(alloc.platform_name, alloc.server.id) for alloc in allocations}
            for alloc in ori_allocations:
                if (alloc.platform_name, alloc.server.id) in new_alloc_keys:
                    continue
                self.logger.print(f'missed [{alloc.platform_name}] {alloc.server.id} ===> {alloc.target_hostnames}')
        self.logger.print("complete to substantiate allocations")
        self.add_log(f"Preparation completed (migrations can be performed for {len(allocations)} allocations)")

        self.set_progress(35)

        if not allocations:
            self.logger.print("no allocation")
            self.add_log("Critical applications are already balanced; no migration required")
            self.set_progress(100)
            return HandlerExecutionResult.parse({"code": 200, "data": None})

        self.set_progress(40)

        # allocations -> balance -> failed_servers;
        self.logger.print("begin to balance")
        self.add_log("Starting migration")
        start_time = time.time()

        final_resp: RespWithFailedServers = migrate_in_parallel(
            self, allocations,
            migration_type=allocation_controller.MIGRATION_TYPE, username="", timeout=None)
        results: list[Server] = final_resp["data"]
        failed_servers: list[FailedServer] = final_resp["failed"]
        skipped_servers: list[FailedServer] = final_resp.get("skipped", [])

        self.logger.print(f"ND: migration ({(time.time() - start_time):.2f}s)")

        stable = {server.id: {
            "id": server.id[:4] + "..." + server.id[-4:], "host": server.hypervisor_hostname,
            "ips": server.ips, "name": server.name, "status": server.status} for server in results}
        stable = printutils.add_tag(stable, [s.id for s in failed_servers], "_failed", val="x")
        self.logger.print(
            f"Servers (Migrated:{len(results)} / Failed:{len(failed_servers)} / Skipped:{len(skipped_servers)}):")
        self.logger.print("\n" + printutils.tabulate(list(stable.values())))

        self.logger.print("complete to balance")
        self.add_log("Migration completed")

        self.set_progress(100)

        self.logger.print('completed')
        self.add_log("Critical application balancing completed")
        return HandlerExecutionResult.parse({"code": 200, "data": None})
