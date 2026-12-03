import random
import collections
import math
import sys

from core.handler import SyncHandler
from handlers.cluster_management.services.resource import ClusterWithMembers
from modules.cloud.migration.services.allocation_service import Allocation, AllocationConfigHelper
from modules.cloud.migration.services.migration_service import (
    MigrationBlacklistService, MigrationWhitelistService, MigrationWhitelist, MigrationType
)
from utils import printutils, datastructs


MIGRATION_TYPE = MigrationType.ClusterBalance
MAX_TARGET_HYPERVISOR_NUM = 3

CMDB_LANDSCAPE_MAP = {"Production": 3, "Pre-production": 2, None: 1}
CMDB_PRIORITY_MAP = {"critical": 5, "high": 4, "medium": 3, "low": 2, None: 1}


def calc_ram_num(ram_mb: float) -> float:
    return math.log2(ram_mb // 1024) if ram_mb > 0 else 0


def allocate(
        handler: SyncHandler, clusters_with_members: list[ClusterWithMembers], platform_name: str, az: str,
        hypervisors_with_usages: list, servers: list,
        target_num: int = MAX_TARGET_HYPERVISOR_NUM, migration_num: int = 1, target_max_usage: float = .95,
        weight_vol: float = .5, weight_ram: float = .5) -> dict:
    # hypervisors <- [hypervisors[i]:(state == "up" && status == "enabled"), ...];
    #
    # actual <- sort_by_value({hypervisors[i].name: len(members:(hypervisor_hostname == hypervisors[i].name)), ...});
    # // '- actual <- {"h76": 2, "h74": 1, "h50": 0, "h52": 0};
    # expect <- sort_by_value({hypervisors[i].name: expect[i], ...} <= expect <- approx_bisect(actual);
    # // '- expect <- {"h76": 1, "h74": 1, "h50": 1, "h52": 0};
    #
    # is_balanced <- any([actual[hypervisors[i].name] > expect[hypervisors[i].name], ...]);
    # (!is_balanced) ? return : ;  // members are not balanced so that no migration needed
    #
    # source_servers = members;
    # // Prioritize migrating non-production VMs with smaller flavor memory
    # source_servers <- sort([source_servers[i].(landscape,priority,ram), ...]);
    # // '- do this at first to avoid allocations of other servers run out of hypervisor
    # //    that should have been allocated to server with the highest priority.
    #
    # for (i = 0; i < target_num; ++i) {
    #   counter <- {hypervisors[i].name: actual[i].value, ...};  // = actual
    #
    #   for (migrating_server = member : source_servers = members) {
    #     source_hostname <- member.hypervisor_hostname;
    #
    #     if (expect[source_hostname] >= counter[source_hostname])
    #         continue;  // no need to migrate this member from source hypervisor
    #
    #     potential_target_hostnames <- [counter[i].val:(val == min(counter.values)), ...];
    #     // '- find hostnames that contain minimum number of members
    #     (potential_target_hostnames.length == 0) ? continue : ;  // no target hypervisor found for this member
    #
    #     target_hypervisors <= potential_target_hostnames;
    #
    #     // Blacklist: Prohibit migrating VMs to blacklisted hosts
    #     target_hypervisors <- [target_hypervisors[i]:(ip !<< blacklist), ...];
    #     // VMs must not be migrated to disabled hosts
    #     target_hypervisors <- [target_hypervisors[i]:(status == "enabled"), ...];
    #
    #     for (target_hypervisor : target_hypervisors) {
    #       // Whether the previous migration to the same target host failed
    #       (is_migration_failed_before(migrating_server, target_hypervisor)) ? continue : ;
    #     } => [target_hypervisors[i], ...] -> final_target_hypervisors;
    #     (final_target_hypervisors.length == 0) ? continue : ;  // No eligible target hosts
    #
    #     // When selecting a target host for a VM belonging to a Critical application,
    #     //  prioritize hosts with relatively fewer Critical applications
    #     if (migrating_server.priority == "critical") {
    #       for (final_target_hypervisor : final_target_hypervisors) {
    #         critical_vms <- [final_target_hypervisor.servers[i]:(priority == "critical"), ...];
    #       } => sort([final_target_hypervisors[i].critical_vms.length, ...]) -> final_target_hypervisors; }
    #
    #     target_hostname <- final_target_hypervisors[random].name;
    #
    #     // update counter for instructing allocations of the next member
    #     counter[source_hostname] -= 1;
    #     counter[target_hostname] += 1;
    #
    #     alloc <- {"server": migrating_server, "target_hostnames": [target_hostname]};
    #   } => [alloc[migrating_servers[1]], ..., alloc[migrating_servers[N]]];
    # } => [alloc[i], ...] -> allocations;
    #
    # source_servers = members;
    # // Only migrate VMs in ACTIVE state
    # source_servers <- [source_servers[i]:(status == "active"), ...];
    # // Whitelist: Prohibit migrating whitelisted VMs
    # source_servers <- [source_servers[i]:(uuid !<< whitelist), ...];
    # // '- do these two steps here to make sure that
    #       once an unavailable server restarted or moved out from whitelist the cluster goes to balance again.

    prefix = f'Cluster balancing task (Platform: {platform_name}, AZ: {az})'
    handler.logger.print(f'{prefix} :: ({len(clusters_with_members)} clusters)')

    if not clusters_with_members:
        handler.logger.print(message := f'no cluster found in az "{az}" on platform "{platform_name}"')
        handler.add_log(f'{prefix} No clusters found; no VM migration required')
        return {"code": 204, "message": message, "data": []}

    critical_servers = [server for server in servers if str(server.priority).lower() == "critical"]

    # // VMs must not be migrated to or from disabled hosts
    # hypervisors <- [hypervisors[i]:(state == "up" && status == "enabled"), ...];
    hypervisors = [h for h in hypervisors_with_usages if h.state == "up" and h.status == "enabled"]
    # // Exclude hosts with unreachable Salt minions
    hypervisors = [h for h in hypervisors if h.usage_info.mem_total < sys.maxsize]

    name2hypervisor_map: dict = {h.name: h for h in hypervisors}

    hostname2servers_dyn_map: dict[str, list] = dict()
    for server in servers:
        if server.hypervisor_hostname not in name2hypervisor_map:
            continue
        if server.hypervisor_hostname not in hostname2servers_dyn_map:
            hostname2servers_dyn_map[server.hypervisor_hostname] = []
        hostname2servers_dyn_map[server.hypervisor_hostname].append(server)

    blacklist = {x.host_ip for x in MigrationBlacklistService.get_migration_blacklist(platform_name)}
    whitelist = {str(x.vm_uuid).lower() for x in MigrationWhitelistService.get_migration_whitelist(
        platform_name, kvm_type=MigrationWhitelist.KvmType.VM) if x.vm_uuid}
    for x in MigrationWhitelistService.get_migration_whitelist(
            platform_name, kvm_type=MigrationWhitelist.KvmType.HOST):
        whitelist.update({s.id for s in hostname2servers_dyn_map.get(x.host_name, [])})

    sid2allocation_map: dict[str, Allocation] = dict()

    for cluster_with_members in clusters_with_members:
        cluster_name = cluster_with_members["name"]
        this_prefix = f'Cluster {cluster_name} ({len(cluster_with_members["uuid2member_map"])} members)'

        member_servers: list = []
        for server in servers:
            if server.id not in cluster_with_members["uuid2member_map"]:
                continue
            member_servers.append(server)
            handler.logger.print("Member ->", server.id, server.hypervisor_hostname)
        if len(member_servers) < 2:
            handler.logger.print(f'member servers is less than 2 and no need to balance in cluster {cluster_name}')
            handler.add_log(f'{this_prefix} Fewer than 2 members; no VM migration required')
            continue

        hostname2members_map: dict[str, list] = dict()
        for member_server in member_servers:
            if member_server.hypervisor_hostname not in name2hypervisor_map:
                continue
            if member_server.hypervisor_hostname not in hostname2members_map:
                hostname2members_map[member_server.hypervisor_hostname] = []
            hostname2members_map[member_server.hypervisor_hostname].append(member_server)

        # actual <- sort_by_value({hypervisors[i].name: len(members:(hypervisor_hostname == hypervisors[i].name)), ...})
        # // '- actual <- {"h76": 2, "h74": 1, "h50": 0, "h52": 0};
        actual_hostname2num_map = {
            **{h.name: 0 for h in hypervisors},
            **{hostname: len(hostname2members_map[hostname]) for hostname in hostname2members_map}}
        actual_hostname2num_map = datastructs.sort_dict(actual_hostname2num_map, reverse=True)
        # expect <- sort_by_value({hypervisors[i].name: expect[i], ...} <= expect <- approx_bisect(actual);
        # // '- expect <- {"h76": 1, "h74": 1, "h50": 1, "h52": 0};
        expected_hostname2num_map: dict[str, int] = dict()
        expected = sorted([len(x) for x in datastructs.approx_bisect(
            member_servers, len(actual_hostname2num_map))], reverse=True)
        index = 0
        for hostname in actual_hostname2num_map:
            expected_hostname2num_map[hostname] = expected[index]
            index += 1
            if actual_hostname2num_map[hostname]:
                handler.logger.print(hostname, "::", actual_hostname2num_map[hostname])

        # not_balanced <- any([actual[hypervisors[i].name] > expect[hypervisors[i].name], ...]);
        not_balanced = False
        for hostname in actual_hostname2num_map:
            if (actual_num := actual_hostname2num_map[hostname]) > (
                    expected_num := expected_hostname2num_map[hostname]):
                handler.logger.print(hostname, "-> ", expected_num - actual_num)
                not_balanced = True
                break
            # elif len(members) < expected_num:
            #     print(hostname, "-> ", expected_num - len(members))
        # (!not_balanced) ? return : ;  // members has already been balanced so that no migration needed
        if not not_balanced:
            handler.logger.print(f'member servers has already been balanced in cluster {cluster_name}')
            handler.add_log(f'{this_prefix} Already satisfies balance constraints; no VM migration required')
            continue

        # source_servers = members;
        # // Prioritize migrating non-production VMs with smaller flavor memory
        # source_servers <- sort([source_servers[i].(landscape,priority,ram), ...]);
        # // '- do this at first to avoid allocations of other servers run out of hypervisor
        # //    that should have been allocated to server with the highest priority.
        try:
            member_servers = sorted(member_servers, key=(
                lambda s: (
                    CMDB_PRIORITY_MAP.get(s.priority, 0),
                    CMDB_LANDSCAPE_MAP.get(s.landscape, 0),
                    sys.maxsize if s.ram is None else s.ram)))
        except Exception as e:
            handler.logger.print(f"sort.error -> {e}")
            member_servers = sorted(member_servers, key=(
                lambda s: (
                    CMDB_PRIORITY_MAP.get(s.priority, 0),
                    CMDB_LANDSCAPE_MAP.get(s.landscape, 0),
                    sys.maxsize if s.ram is None else s.ram)))

        # counter <- {hypervisors[i].name: actual[i].value, ...};  // = actual
        hostname2counter_map: dict[str, int] = {
            hostname: actual_hostname2num_map[hostname] for hostname in actual_hostname2num_map}

        handler.logger.print(f'Alloc.ST')
        handler.logger.print(f'Alloc: ACT', {k: actual_hostname2num_map[k] for k in actual_hostname2num_map})
        handler.logger.print(f'Alloc: EXP', {k: expected_hostname2num_map[k] for k in expected_hostname2num_map})
        handler.logger.print(f'Alloc: cnt', {k: hostname2counter_map[k] for k in hostname2counter_map})

        # for (migrating_server = member : source_servers = members) {
        for this_member in member_servers:
            # source_hostname <- member.hypervisor_hostname;
            source_hostname = this_member.hypervisor_hostname

            if this_member.id in sid2allocation_map:
                handler.logger.print(f'\'- "{this_member.id}" has already been allocated')
                continue

            allocated_source_hostnames_counter = collections.Counter([
                a.server.hypervisor_hostname for a in sid2allocation_map.values()])
            if allocated_source_hostnames_counter.get(source_hostname, 0) >= migration_num:
                handler.logger.print(f'\'- "{source_hostname}" has already allocated {migration_num} servers out')
                continue

            # // Only migrate VMs in ACTIVE state
            # source_servers <- [source_servers[i]:(status == "active"), ...];
            # // Whitelist: Prohibit migrating whitelisted VMs
            # source_servers <- [source_servers[i]:(uuid !<< whitelist), ...];
            if str(this_member.status).lower() != "active" or this_member.id in whitelist:
                continue

            # if (expect[source_hostname] >= counter[source_hostname])
            #    continue;  // no need to migrate this member from source hypervisor
            if source_hostname not in expected_hostname2num_map or source_hostname not in hostname2counter_map:
                handler.logger.print(
                    f'no "{source_hostname}" found in `expected_hostname2num_map` and `hostname2counter_map`')
                continue
            if expected_hostname2num_map[source_hostname] >= hostname2counter_map[source_hostname]:
                handler.logger.print(
                    f"Alloc: {expected_hostname2num_map[source_hostname]} <= {hostname2counter_map[source_hostname]}")
                continue

            # potential_target_hostnames <- [counter[i].val:(val == min(counter.values)), ...];
            # // '- find hostnames that contain minimum number of members
            min_member_num = min([hostname2counter_map[k] for k in hostname2counter_map])
            potential_target_hostnames = [k for k in hostname2counter_map if hostname2counter_map[k] == min_member_num]
            # (potential_target_hostnames.length == 0) ? continue : ;  // no target hypervisor found for this member
            if not potential_target_hostnames:
                handler.logger.print(f'Alloc: {this_member.id}:{source_hostname} has no potential targets')
                continue

            # target_hypervisors <= potential_target_hostnames;
            target_hypervisors = [name2hypervisor_map[hostname] for hostname in potential_target_hostnames]

            # // Blacklist: Prohibit migrating VMs to blacklisted hosts
            # target_hypervisors <- [target_hypervisors[i]:(ip !<< blacklist), ...];
            target_hypervisors = [h for h in target_hypervisors if h.ip not in blacklist]
            handler.logger.print(
                f'Target Hypervisors (Up:{len(potential_target_hostnames)} / Filtered: {len(target_hypervisors)})')

            if str(this_member.priority).lower() == "critical":
                # // When selecting a target host for a VM belonging to a Critical application,
                # //  prioritize hosts with relatively fewer Critical applications
                # // Prioritize hosts with fewer Critical applications and lower memory utilization
                # final_target_hypervisors <- sort([final_target_hypervisor[i]:(critical_num, mem_usage), ...]);
                for h in target_hypervisors:
                    h_vol = sum([len(s.attached_volumes) for s in critical_servers if s.hypervisor_hostname == h.name])
                    h_ram = sum([calc_ram_num(s.ram) for s in critical_servers if s.hypervisor_hostname == h.name])
                    h.extinfo["score"] = weight_vol * h_vol + weight_ram * h_ram
                target_hypervisors = sorted(target_hypervisors, key=(lambda h: (
                    len([s for s in hostname2servers_dyn_map.get(h.name, []) if str(s.priority).lower() == "critical"]),
                    h.extinfo["score"])))

            # // Target host memory utilization must not exceed 90%
            target_hypervisors = [h for h in target_hypervisors if h.usage_info.mem_usage < target_max_usage]

            target_hypervisors = target_hypervisors[:target_num]

            if not target_hypervisors:
                handler.logger.print(f'Alloc: {this_member.id}:{source_hostname} got no final targets')
                continue

            # target_hostname <- final_target_hypervisors[random].name;
            target_hostname = random.choice(target_hypervisors).name  # target_hypervisors[0].name

            # // update counter for instructing allocations of the next member
            # counter[source_hostname] -= 1;
            # counter[target_hostname] += 1;
            hostname2counter_map[source_hostname] -= 1
            hostname2counter_map[target_hostname] += 1

            hostname2servers_dyn_map[source_hostname] = [
                s for s in hostname2servers_dyn_map[source_hostname] if s.id != this_member.id]
            if target_hostname not in hostname2servers_dyn_map:
                hostname2servers_dyn_map[target_hostname] = []
            hostname2servers_dyn_map[target_hostname].append(this_member)

            # alloc <- {"server": migrating_server, "target_hostnames": [target_hostname]};
            if this_member.id not in sid2allocation_map:
                sid2allocation_map[this_member.id] = Allocation(
                    platform_name, this_member, [], configs=[{"retries": 1, "timeout": 1200}],
                    metadata={"cluster_name": cluster_name})
            sid2allocation_map[this_member.id].add_target_hypervisor(name2hypervisor_map[target_hostname])

            handler.logger.print(f'{this_prefix} Alloc: {this_member.id}:{source_hostname} ===> {target_hostname}')
            handler.logger.print(f'Alloc:', hostname2counter_map)
        handler.logger.print("-")

    if not (allocations := list(sid2allocation_map.values())):
        handler.logger.print(message := f'no allocation in az "{az}" on platform "{platform_name}"')
        handler.add_log(f'{prefix} Allocation plan completed; no VM migration required')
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
