import random
import sys

from core.handler import SyncHandler
from modules.cloud.migration.services.allocation_service import Allocation, AllocationConfigHelper
from modules.cloud.migration.services.migration_service import (
    MigrationBlacklistService, MigrationWhitelistService, MigrationWhitelist, MigrationType
)
from modules.cloud.providers.openstack.resource import Server
from orm.models.cloud import ClusterMember
from orm.dbtools import new_session
from utils import printutils

CMDB_LANDSCAPE_MAP = {"Production": 3, "Pre-production": 2, None: 1}
CMDB_PRIORITY_MAP = {"critical": 5, "high": 4, "medium": 3, "low": 2, None: 1}

MIGRATION_TYPE = MigrationType.ResourceBalance
MIN_FLAVOR_SERVER_NUM = 5
MAX_TARGET_HYPERVISOR_NUM = 3


class ResourceBalanceConfig:
    def __init__(self, config: dict):
        self.config = config

    @property
    def cpu_threshold(self) -> float:  # CPU utilization threshold (%)
        if not isinstance(self.config, dict) or (cpu_threshold := self.config.get("cpu_threshold")) is None:
            return 1
        return round(cpu_threshold / 100, 4)

    @property
    def mem_threshold(self) -> float:  # Memory utilization threshold (%)
        if not isinstance(self.config, dict) or (mem_threshold := self.config.get("mem_threshold")) is None:
            return 1
        return round(mem_threshold / 100, 4)

    @property
    def max_migrations(self) -> int:  # Maximum number of migrations per balancing run
        if not isinstance(self.config, dict) or (max_migrations := self.config.get("max_migrations")) is None:
            return 1
        return int(max_migrations)

    @property
    def migration_num(self) -> int:  # Number of VMs to migrate per source host
        if not isinstance(self.config, dict) or (migration_num := self.config.get("migration_num")) is None:
            return 1
        return int(migration_num)


def allocate(
        handler: SyncHandler, platform_name: str, az: str,
        hypervisors_with_usages: list, servers: list,
        config: ResourceBalanceConfig
) -> dict[str, int | str | list[Allocation]]:
    # hypervisors <- [hypervisors[i]:(state == "up"), ...];
    # source_hypervisors <- [hypervisors[i]:(mem_usage >= mem_threshold || cpu_usage >= cpu_threshold), ...];
    # target_hypervisors <- [hypervisors[i]:(mem_usage < mem_threshold || cpu_usage < cpu_threshold), ...];
    #
    # // Blacklist: Prohibit migrating VMs to blacklisted hosts
    # target_hypervisors <- [target_hypervisors[i]:(ip !<< blacklist), ...];
    # // VMs must not be migrated to disabled hosts
    # target_hypervisors <- [target_hypervisors[i]:(status == "enabled"), ...];
    #
    # for (source_hypervisor : source_hypervisors) {
    #   source_servers <- source_hypervisor.servers;
    #
    #   // Limit the number of incoming and outgoing migrations per host
    #   ([source_servers[i]:(status == "migrating"), ...].length >= max_migrations) ? continue : ;
    #
    #   // Only migrate VMs in ACTIVE state
    #   source_servers <- [source_servers[i]:(status == "active"), ...];
    #   // Whitelist: Prohibit migrating whitelisted VMs
    #   source_servers <- [source_servers[i]:(uuid !<< whitelist), ...];
    #   // Prioritize migrating non-production VMs with smaller flavor memory
    #   source_servers <- sort([source_servers[i].(landscape,priority,ram), ...]);
    #
    #   // Randomly select N VMs from the top 5 candidates for migration
    #   migrating_servers <- source_servers[:5][random:random+N];
    #
    #   for (migrating_server : migrating_servers) {
    #     for (target_hypervisor : target_hypervisors) {
    #       // Whether the previous migration to the same target host failed
    #       (is_migration_failed_before(migrating_server, target_hypervisor)) ? continue : ;
    #       // Whether the migration violates cluster balance constraints
    #       (is_conflicted_with_mutex(migrating_server, target_servers <- target_hypervisor.servers)) ? continue : ;
    #     } => [target_hypervisors[i], ...] -> final_target_hypervisors;
    #     (final_target_hypervisors.length == 0) ? continue : ;  // No eligible target hosts
    #
    #     // If the VM being migrated belongs to a Critical application,
    #     //  select a target host with relatively fewer Critical applications;
    #     if (migrating_server.priority == "critical") {
    #       for (final_target_hypervisor : final_target_hypervisors) {
    #         critical_vms <- [final_target_hypervisor.servers[i]:(priority == "critical"), ...];
    #       } => sort([final_target_hypervisors[i].critical_vms.length, ...]) -> final_target_hypervisors; }
    #
    #     // Select a random target host from the 5 hosts with the lowest memory utilization in the same AZ,
    #     //  provided its utilization is below the threshold;
    #     final_target_hypervisors <- sort([final_target_hypervisor[i].mem_usage, ...]);
    #
    #     // Migration rule: Migrate only one VM from an overloaded host per cycle, retrying up to 3 times.
    #     // If all 3 attempts fail, try migrating to another host in the next cycle.
    #     target_hostnames <- shuffle(final_target_hypervisors[:3]);
    #
    #     alloc <- {"server": migrating_server, "target_hostnames": target_hostnames};
    #   } => [alloc[migrating_servers[1]], ..., alloc[migrating_servers[N]]];
    # } => [alloc[i], ...] -> allocations;

    cpu_threshold = config.cpu_threshold  # CPU utilization threshold: 0 ~ 1
    mem_threshold = config.mem_threshold  # Memory utilization threshold: 0 ~ 1
    max_migrations = config.max_migrations  # Maximum number of migrations per balancing run: 1 ~ N
    migration_num = config.migration_num  # Number of VMs to migrate per source host: 1 ~ N

    prefix = f'Resource balancing task (Platform: {platform_name}, AZ: {az})'
    handler.logger.print(prefix + "\n" + printutils.tabulate([{
        "cpu_threshold": cpu_threshold, "mem_threshold": mem_threshold,
        "max_migrations": max_migrations, "migration_num": migration_num}]))

    servers = [s for s in servers if str(s.priority).lower() != "critical"]
    if not servers:
        handler.logger.print(message := f'no noncritical servers found')
        handler.add_log(f'{prefix} No other applications found; no VM migration required')
        return {"code": 204, "message": message, "data": []}
    handler.logger.print(
        f"{prefix} :: ({len(servers)} Noncritical VMs across {len(hypervisors_with_usages)} hosts)")

    htable = {x.name: {
        "name": x.name, "ip": x.ip, "az": x.az, "mem": x.usage_info.mem_usage, "cpu": x.usage_info.cpu_usage,
        "status": x.status, "state": x.state, "servers": len([s for s in servers if s.hypervisor_hostname == x.name]),
    } for x in hypervisors_with_usages}

    # // VMs must not be migrated to or from disabled hosts
    # hypervisors <- [hypervisors[i]:(state == "up" && status == "enabled"), ...];
    hypervisors = [h for h in hypervisors_with_usages if h.state == "up" and h.status == "enabled"]
    # // Exclude hosts with unreachable Salt minions
    hypervisors = [h for h in hypervisors if h.usage_info.mem_total < sys.maxsize]
    htable = printutils.add_tag(htable, [x.name for x in hypervisors], "_up&enabled")
    # source_hypervisors <- [hypervisors[i]:(mem_usage >= mem_threshold || cpu_usage >= cpu_threshold), ...];
    # target_hypervisors <- [hypervisors[i]:(mem_usage < mem_threshold || cpu_usage < cpu_threshold), ...];
    source_hypervisors, target_hypervisors = [], []
    for hypervisor in hypervisors:
        if hypervisor.usage_info.mem_usage >= mem_threshold or hypervisor.usage_info.cpu_usage >= cpu_threshold:
            source_hypervisors.append(hypervisor)
        else:
            target_hypervisors.append(hypervisor)
    if not source_hypervisors:
        handler.logger.print(message := f'no source hypervisors found in az "{az}" on platform "{platform_name}"')
        handler.add_log(f'{prefix} No VM migration required')
        return {"code": 302, "message": message, "data": []}
    if not target_hypervisors:
        handler.logger.print(message := f'no target hypervisors found in az "{az}" on platform "{platform_name}"')
        handler.add_log(f'{prefix} No eligible target hosts available; unable to migrate VMs')
        return {"code": 302, "message": message, "data": []}
    htable = printutils.add_tag(htable, [x.name for x in source_hypervisors], "_src")
    htable = printutils.add_tag(htable, [x.name for x in target_hypervisors], "_tar")

    hostname2servers_map: dict[str, list[Server]] = dict()
    for server in servers:
        if server.hypervisor_hostname not in hostname2servers_map:
            hostname2servers_map[server.hypervisor_hostname] = []
        hostname2servers_map[server.hypervisor_hostname].append(server)

    blacklist = {x.host_ip for x in MigrationBlacklistService.get_migration_blacklist(platform_name)}
    whitelist = {str(x.vm_uuid).lower() for x in MigrationWhitelistService.get_migration_whitelist(
        platform_name, kvm_type=MigrationWhitelist.KvmType.VM) if x.vm_uuid}
    for x in MigrationWhitelistService.get_migration_whitelist(
            platform_name, kvm_type=MigrationWhitelist.KvmType.HOST):
        whitelist.update({s.id for s in hostname2servers_map.get(x.host_name, [])})

    with new_session(ClusterMember) as session:
        members: list[ClusterMember] = session.query(ClusterMember).filter(
            ClusterMember.platform_name == platform_name,
            ClusterMember.az == az,
            ClusterMember.deleted_at.is_(None)
        ).all()
    member_server_ids = {str(member.vm_uuid).lower() for member in members if member.vm_uuid}

    # // Blacklist: Prohibit migrating VMs to blacklisted hosts
    # target_hypervisors <- [target_hypervisors[i]:(ip !<< blacklist), ...];
    target_hypervisors = [h for h in target_hypervisors if h.ip not in blacklist]
    htable = printutils.add_tag(htable, [x.name for x in target_hypervisors], "_ftr")
    handler.logger.print(
        f"Hypervisors (Up:{len(hypervisors)} / Sources:{len(source_hypervisors)} / Targets:{len(target_hypervisors)}):")
    handler.logger.print("\n" + printutils.tabulate(
        sorted(list(htable.values()), key=(lambda x: (x["mem"], x["servers"])), reverse=True)))

    allocations: list[Allocation] = []

    # for (source_hypervisor : source_hypervisors) {
    for source_hypervisor in source_hypervisors:
        # source_servers <- source_hypervisor.servers;
        source_servers = hostname2servers_map[source_hypervisor.name]
        stable = {x.id: {
            "id": x.id[:3] + "..." + x.id[-3:], "host": x.hypervisor_hostname,
            "ips": x.ips, "name": x.name, "status": x.status} for x in source_servers}

        # // Limit the number of incoming and outgoing migrations per host
        # ([source_servers[i]:(status == "migrating"), ...].length >= max_migrations) ? continue : ;
        if (migrating_num := len([s for s in source_servers if s.status.lower() == "migrating"])) >= max_migrations:
            handler.logger.print(
                f'Servers (All:{len(source_servers)} / Migrating:{migrating_num} >= MAX:{max_migrations}):')
            stable = printutils.add_tag(
                stable, [s.id for s in source_servers if s.status.lower() == "migrating"], "_migrating")
            handler.logger.print("\n" + printutils.tabulate(list(stable.values())))
            continue

        # // Only migrate VMs in ACTIVE state
        # source_servers <- [source_servers[i]:(status == "active"), ...];
        source_servers = [s for s in source_servers if s.status.lower() == "active"]
        stable = printutils.add_tag(stable, [s.id for s in source_servers], "_active")
        # // Whitelist: Prohibit migrating whitelisted VMs
        # source_servers <- [source_servers[i]:(uuid !<< whitelist), ...];
        source_servers = [x for x in source_servers if x.id not in whitelist]
        stable = printutils.add_tag(stable, [s.id for s in source_servers], "_ftr")
        if not source_servers:
            handler.logger.print(f"Servers (Avail:{len(source_servers)}):")
            handler.logger.print("\n" + printutils.tabulate(list(stable.values())))
            continue

        # // Prioritize migrating non-production VMs with smaller flavor memory
        # source_servers <- sort([source_servers[i].(landscape,priority,ram), ...]);
        try:
            source_servers = sorted(source_servers, key=(
                lambda s: (
                    CMDB_LANDSCAPE_MAP.get(s.landscape, 0),
                    sys.maxsize if s.ram is None else s.ram,
                    CMDB_PRIORITY_MAP.get(s.priority, 0))))
        except Exception as e:
            handler.logger.print(f"sort.error -> {e}")
            source_servers = sorted(source_servers, key=(
                lambda s: (
                    CMDB_LANDSCAPE_MAP.get(s.landscape, 0),
                    sys.maxsize if s.ram is None else s.ram,
                    CMDB_PRIORITY_MAP.get(s.priority, 0))))

        # // Randomly select N VMs from the top 5 candidates for migration
        # migrating_servers <- source_servers[:5][random:random+N];
        if migration_num > MIN_FLAVOR_SERVER_NUM:
            migration_num = MIN_FLAVOR_SERVER_NUM
        migrating_servers = random.sample(source_servers[:MIN_FLAVOR_SERVER_NUM], migration_num)
        stable = printutils.add_tag(stable, [s.id for s in migrating_servers], "_mgr")
        handler.logger.print(f"Servers (Avail:{len(source_servers)} / Migration:{len(migrating_servers)}):")
        handler.logger.print("\n" + printutils.tabulate(list(stable.values())))

        # for (migrating_server : migrating_servers) {
        for migrating_server in migrating_servers:
            # ADDED: adjustment (ST)
            # // Exclude cluster VMs from migration
            # if is_cluster_member(sorted_server):
            if migrating_server.id in member_server_ids:
                handler.logger.print(f'server "{migrating_server.id}" is a cluster member')
                continue
            # ADDED: adjustment (ND)

            # // Select a random target host from the 5 hosts with the lowest memory utilization in the same AZ,
            # //  provided its utilization is below the threshold;
            # final_target_hypervisors <- sort([final_target_hypervisor[i].mem_usage, ...]);
            target_hypervisors = sorted(target_hypervisors, key=(lambda h: h.usage_info.mem_usage))
            target_hypervisors = target_hypervisors[:MAX_TARGET_HYPERVISOR_NUM]

            # // Migration rule: Migrate only one VM from an overloaded host per cycle,
            # // retrying up to 3 times. If all 3 attempts fail, try migrating to another host in the next cycle.
            # target_hostnames <- shuffle(final_target_hypervisors[:3]);
            random.shuffle(target_hypervisors)

            # if (resp := allocate_targets(migrating_server, target_hypervisors, hostname2servers_map))["code"] >= 400:
            #     continue
            # final_target_hypervisors: list[Hypervisor] = resp["data"]

            # alloc <- {"server": migrating_server, "target_hostnames": target_hostnames};
            allocations.append(Allocation(
                platform_name, migrating_server, target_hypervisors, configs=[{"retries": 1, "timeout": 1200}]))
        # } => [alloc[migrating_servers[1]], ..., alloc[migrating_servers[N]]];
    # } => [alloc[i], ...] -> allocations;

    if not allocations:
        handler.logger.print(message := f'no allocation in az "{az}" on platform "{platform_name}"')
        handler.add_log(f'{prefix} No suitable target host found; unable to migrate VMs')
        return {"code": 302, "message": message, "data": []}

    allocations_log = ""
    for alloc in allocations:
        migrating_server = alloc.server
        source_hostname = alloc.server.hypervisor_hostname
        target_hostnames = alloc.target_hostnames
        handler.logger.print(
            alloc_log := f'{source_hostname}:{migrating_server.name}@{migrating_server.ips} ===> {target_hostnames}')
        allocations_log += alloc_log + "\n"
    handler.logger.print(f"Allocations ({len(allocations)}):")
    handler.logger.print("\n" + printutils.tabulate([{
        "platform_name": a.platform_name, "server_id": a.server.id, "target_hostnames": a.target_hostnames,
        "configs": [AllocationConfigHelper.parse_to_input(cfg) for cfg in a.configs]
    } for a in allocations]))
    handler.add_log(f'{prefix} Allocation plan calculated:\n' + allocations_log)

    return {"code": 200, "data": allocations}
