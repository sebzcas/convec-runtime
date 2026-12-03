import random
import math
import sys
import copy

from core.handler import SyncHandler
from handlers.cluster_management.services.loader import load_cluster_with_members
from handlers.cluster_management.services.resource import ClusterWithMembers
from modules.cloud.migration.services.allocation_service import Allocation, AllocationConfigHelper
from modules.cloud.migration.services.migration_service import (
    MigrationBlacklistService, MigrationWhitelistService, MigrationWhitelist, MigrationType
)
from modules.cloud.providers.openstack.resource import Server
from orm.models.cloud import Cluster, ClusterMember
from orm.dbtools import new_session
from utils import printutils, sciutils, datastructs

MIGRATION_TYPE = MigrationType.CriticalBalance
MIN_FLAVOR_SERVER_NUM = 5
MAX_TARGET_HYPERVISOR_NUM = 3


class CriticalBalanceConfig:
    def __init__(self, config: dict):
        self.config = config

    @property
    def delta_threshold(self) -> int:  # Allowed VM count imbalance
        if not isinstance(self.config, dict) or (delta_threshold := self.config.get("delta_threshold")) is None:
            return 1
        return int(delta_threshold)

    @property
    def max_migrations(self) -> int:  # Maximum number of migrations per balancing run
        if not isinstance(self.config, dict) or (max_migrations := self.config.get("max_migrations")) is None:
            return 1
        return int(max_migrations)

    @property
    def weight_vol(self) -> float:
        if not isinstance(self.config, dict) or (weight_vol := self.config.get("weight_vol")) is None:
            return .5
        return float(weight_vol)

    @property
    def weight_ram(self) -> float:
        if not isinstance(self.config, dict) or (weight_ram := self.config.get("weight_ram")) is None:
            return .5
        return float(weight_ram)

    @property
    def target_max_usage(self) -> float:
        if not isinstance(self.config, dict) or (target_max_usage := self.config.get("target_max_usage")) is None:
            return .9
        return round(target_max_usage / 100, 4)


def trunc_approx_bisect(array: list[int], max_delta: int = 1) -> list[int]:
    if len(array) < 2:
        return array

    array = sorted(array, reverse=True)
    while array[0] - array[-1] > max_delta:
        while array[0] - array[-1] > max_delta:
            array[0] -= 1
            array[-1] += 1
        array = sorted(array, reverse=True)
    return sorted(array, reverse=True)


def calc_ram_num(ram_mb: float) -> float:
    if ram_mb <= 0:
        return 0
    return math.log2(ram_mb // 1024)


def allocate(
        handler: SyncHandler, platform_name: str, az: str,
        hypervisors_with_usages: list, servers: list,
        config: CriticalBalanceConfig
) -> dict:
    # // VMs must not be migrated to or from disabled hosts
    # hypervisors <- [hypervisors[i]:(state == "up" && status == "enabled"), ...];
    #
    # actual <- sort_by_value({
    #   hypervisors[i].name: len(critical_servers:(hypervisor_hostname == hypervisors[i].name)), ...});
    # // '- actual <- {"h76": 2, "h74": 1, "h50": 0, "h52": 0};
    # expect <- sort_by_value({hypervisors[i].name: expect[i], ...} <= expect <- approx_bisect(actual);
    # // '- expect <- {"h76": 1, "h74": 1, "h50": 1, "h52": 0};
    #
    # is_imbalance <- any([actual[hypervisors[i].name] > expect[hypervisors[i].name], ...]);
    # (!is_imbalance) ? return : ;  // critical servers has been balanced so that no migration needed
    #
    # source_servers = critical_servers;
    # // Prioritize migrating non-production VMs with smaller flavor memory
    # source_servers <- sort([source_servers[i].(landscape,ram), ...]);
    # // '- do this at first to avoid allocations of other servers run out of hypervisor
    # //    that should have been allocated to server with the highest priority.
    #
    # for (i = 0; i < target_num; ++i) {
    #   counter <- {hypervisors[i].name: actual[i].value, ...};  // = actual
    #
    #   for (migrating_server = critical_server : source_servers = critical_servers) {
    #     source_hostname <- critical_server.hypervisor_hostname;
    #
    #     if (expect[source_hostname] >= counter[source_hostname])
    #         continue;  // no need to migrate this critical server from source hypervisor
    #
    #     potential_target_hostnames <- [counter[i].val:(val == min(counter.values)), ...];
    #     // '- find hostnames that contain minimum number of critical servers
    #     (potential_target_hostnames.length == 0) ? continue : ;  // no target hypervisor found for this server
    #
    #     target_hypervisors <= potential_target_hostnames;
    #
    #     // Blacklist: Prohibit migrating VMs to blacklisted hosts
    #     target_hypervisors <- [target_hypervisors[i]:(ip !<< blacklist), ...];
    #
    #     for (target_hypervisor : target_hypervisors) {
    #       // Whether the previous migration to the same target host failed
    #       (is_migration_failed_before(migrating_server, target_hypervisor)) ? continue : ;
    #     } => [target_hypervisors[i], ...] -> final_target_hypervisors;
    #     (final_target_hypervisors.length == 0) ? continue : ;  // No eligible target hosts
    #
    #     target_hostname <- final_target_hypervisors[random].name;
    #
    #     // update counter for instructing allocations of the next critical server
    #     counter[source_hostname] -= 1;
    #     counter[target_hostname] += 1;
    #
    #     alloc <- {"server": migrating_server, "target_hostnames": [target_hostname]};
    #   } => [alloc[migrating_servers[1]], ..., alloc[migrating_servers[N]]];
    # } => [alloc[i], ...] -> allocations;
    #
    # source_servers = critical_servers;
    # // Only migrate VMs in ACTIVE state
    # source_servers <- [source_servers[i]:(status == "active"), ...];
    # // Whitelist: Prohibit migrating whitelisted VMs
    # source_servers <- [source_servers[i]:(uuid !<< whitelist), ...];
    # // '- do these two steps here to make sure that
    #       once an unavailable server restarted or moved out from whitelist critical servers goes imbalanced again.

    for server in servers:
        server.extinfo = dict()

    clusters_with_members: list[ClusterWithMembers] = []
    # clusters -> cluster&members;
    try:
        with new_session(Cluster) as session:
            clusters: list[Cluster] = session.query(Cluster).filter(Cluster.deleted_at.is_(None)).all()
            members: list[ClusterMember] = session.query(ClusterMember).filter(
                ClusterMember.cluster_id.in_({cluster.id for cluster in clusters}),
                ClusterMember.deleted_at.is_(None)
            ).all()
        if (resp := load_cluster_with_members(clusters, members))["code"] < 400:
            clusters_with_members: list[ClusterWithMembers] = resp["data"]
        else:
            handler.logger.print("LoadClusterWithMembers.error -> " + resp["message"])
    except Exception as e:
        handler.logger.print(f"LoadClusterWithMembers.error' -> {e}")
    clusters_with_members = [x for x in clusters_with_members if len(x["uuid2member_map"]) > 1]
    handler.logger.print(f"Clusters (with more than 1 members) -> {len(clusters_with_members)}")

    migration_num = config.max_migrations
    delta_threshold = config.delta_threshold
    weight_vol = config.weight_vol
    weight_ram = config.weight_ram
    target_max_usage = config.target_max_usage

    prefix = f'Critical application balancing task (Platform: {platform_name}, AZ: {az})'
    handler.logger.print(prefix + "\n" + printutils.tabulate([{
        "migration_num": migration_num, "delta_threshold": delta_threshold,
        "weight_vol": weight_vol, "weight_ram": weight_ram, "target_max_usage": target_max_usage}]))

    critical_servers = [s for s in servers if str(s.priority).lower() == "critical"]

    if not critical_servers:
        handler.logger.print(message := f'no critical servers found')
        handler.add_log(f'{prefix} No Critical applications found; no VM migration required')
        return {"code": 204, "message": message, "data": []}

    # scaled_vol_values = [len(s.attached_volumes) for s in servers]
    scaled_vol_values = sciutils.minmax_scaling([len(s.attached_volumes) for s in critical_servers])
    for i in range(len(critical_servers)):
        critical_servers[i].extinfo["vol"] = scaled_vol_values[i]
    # scaled_ram_values = [calc_ram_num(s.ram) for s in servers]
    scaled_ram_values = sciutils.minmax_scaling([calc_ram_num(s.ram) for s in critical_servers])
    for i in range(len(critical_servers)):
        critical_servers[i].extinfo["ram"] = scaled_ram_values[i]

    handler.logger.print(
        f"{prefix} :: ({len(critical_servers)} Critical VMs across {len(hypervisors_with_usages)} hosts)")

    # htable = {x.name: {
    #     "name": x.name, "ip": x.ip, "mem": x.usage_info.mem_usage, "cpu": x.usage_info.cpu_usage,
    #     "mem_used": x.usage_info.mem_used, "mem_total": x.usage_info.mem_total, "status": x.status
    # } for x in hypervisors_with_usages}

    # // VMs must not be migrated to or from disabled hosts
    # hypervisors <- [hypervisors[i]:(state == "up" && status == "enabled"), ...];
    hypervisors = [h for h in hypervisors_with_usages if h.state == "up" and h.status == "enabled"]
    # // Exclude hosts with unreachable Salt minions
    hypervisors = [h for h in hypervisors if h.usage_info.mem_total < sys.maxsize]
    # htable = printutils.add_tag(htable, [x.name for x in hypervisors], "_up")

    name2hypervisor_map: dict = {h.name: h for h in hypervisors}

    hostname2servers_map: dict[str, list] = dict()
    for server in critical_servers:
        if server.hypervisor_hostname not in name2hypervisor_map:
            continue
        if server.hypervisor_hostname not in hostname2servers_map:
            hostname2servers_map[server.hypervisor_hostname] = []
        hostname2servers_map[server.hypervisor_hostname].append(server)

    # actual <- sort_by_value({
    #   hypervisors[i].name: len(critical_servers:(hypervisor_hostname == hypervisors[i].name)), ...});
    # // '- actual <- {"h76": 2, "h74": 1, "h50": 0, "h52": 0};
    actual_hostname2num_map = {
        **{h.name: 0 for h in hypervisors},
        **{hostname: len(hostname2servers_map[hostname]) for hostname in hostname2servers_map}}
    actual_hostname2num_map = datastructs.sort_dict(actual_hostname2num_map, reverse=True)
    # expect <- sort_by_value({hypervisors[i].name: expect[i], ...} <= expect <- approx_bisect(actual);
    # // '- expect <- {"h76": 1, "h74": 1, "h50": 1, "h52": 0};
    expected_hostname2num_map: dict[str, int] = dict()

    if delta_threshold is None or delta_threshold < 0:
        expected = sorted([
            len(x) for x in datastructs.approx_bisect(critical_servers, len(actual_hostname2num_map))], reverse=True)
    else:
        expected = sorted([
            x for x in trunc_approx_bisect(list(actual_hostname2num_map.values()), delta_threshold)], reverse=True)

    index = 0
    for hostname in actual_hostname2num_map:
        expected_hostname2num_map[hostname] = expected[index]
        index += 1
        if actual_hostname2num_map[hostname]:
            print(hostname, "::", actual_hostname2num_map[hostname])

    # is_imbalance <- any([actual[hypervisors[i].name] > expect[hypervisors[i].name], ...]);
    is_imbalance = False
    for hostname in actual_hostname2num_map:
        if (actual_num := actual_hostname2num_map[hostname]) > (expected_num := expected_hostname2num_map[hostname]):
            print(hostname, "->", expected_num - actual_num)
            is_imbalance = True
            break
        # elif len(critical_servers) < expected_num:
        #     print(hostname, "-> ", expected_num - len(critical_servers))
    # (!is_imbalance) ? return : ;  // critical servers has been balanced so that no migration needed
    if not is_imbalance:
        handler.logger.print(message := f'critical servers has already been balanced')
        handler.add_log(f'{prefix} Already balanced; no VM migration required')
        return {"code": 204, "message": message, "data": []}

    blacklist = {x.host_ip for x in MigrationBlacklistService.get_migration_blacklist(platform_name)}
    whitelist = {str(x.vm_uuid).lower() for x in MigrationWhitelistService.get_migration_whitelist(
        platform_name, kvm_type=MigrationWhitelist.KvmType.VM) if x.vm_uuid}
    for x in MigrationWhitelistService.get_migration_whitelist(
            platform_name, kvm_type=MigrationWhitelist.KvmType.HOST):
        whitelist.update({s.id for s in hostname2servers_map.get(x.host_name, [])})

    # counter <- {hypervisors[i].name: actual[i].value, ...};  // = actual
    hostname2counter_map: dict[str, int] = {
        hostname: actual_hostname2num_map[hostname] for hostname in actual_hostname2num_map}

    handler.logger.print(f'Alloc.ST')
    handler.logger.print(f'Alloc: ACT', {k: actual_hostname2num_map[k] for k in actual_hostname2num_map})
    handler.logger.print(f'Alloc: EXP', {k: expected_hostname2num_map[k] for k in expected_hostname2num_map})
    handler.logger.print(f'Alloc: cnt', {k: hostname2counter_map[k] for k in hostname2counter_map})

    source_hostname2num_map = {hostname: 0 for hostname in actual_hostname2num_map}
    source_hostnames = list(hostname2servers_map)

    s8t2num_map: dict[tuple[str, str], int] = dict()
    for source_hostname in source_hostnames:
        if source_hostname2num_map[source_hostname] >= migration_num:
            handler.logger.print(f'\'- "{source_hostname}" has already allocated {migration_num} servers out')
            continue
        source_hostname2num_map[source_hostname] += 1

        # if (expect[source_hostname] >= counter[source_hostname])
        #    continue;  // no need to migrate this critical server from source hypervisor
        if expected_hostname2num_map[source_hostname] >= hostname2counter_map[source_hostname]:
            handler.logger.print(
                f"'- {expected_hostname2num_map[source_hostname]} >= {hostname2counter_map[source_hostname]}")
            continue

        # potential_target_hostnames <- [counter[i].val:(val == min(counter.values)), ...];
        # // '- find hostnames that contain minimum number of critical servers
        min_critical_num = min([hostname2counter_map[k] for k in hostname2counter_map])
        target_hostnames = [k for k in hostname2counter_map if hostname2counter_map[k] == min_critical_num]

        # target_hypervisors <= potential_target_hostnames;
        target_hypervisors = [name2hypervisor_map[hostname] for hostname in target_hostnames]

        # // Blacklist: Prohibit migrating VMs to blacklisted hosts
        # target_hypervisors <- [target_hypervisors[i]:(ip !<< blacklist), ...];
        target_hypervisors = [h for h in target_hypervisors if h.ip not in blacklist]

        # htable = printutils.add_tag(htable, [x.name for x in target_hypervisors], "_ftr")
        # print(f"Hypervisors (Up:{len(hypervisors)} / Filtered:{len(target_hypervisors)}):")
        # print("\n" + printutils.tabulate(list(htable.values())))

        # // Select a random target host from the 5 hosts with the lowest memory utilization in the same AZ,
        # //  provided its utilization is below the threshold
        # final_target_hypervisors <- sort([final_target_hypervisor[i].mem_usage, ...]);
        # target_hypervisors = sorted(target_hypervisors, key=(lambda h: h.usage_info.mem_usage))
        # # // Exclude target hosts with unreachable Salt minions
        # target_hypervisors = [h for h in target_hypervisors if h.usage_info.mem_total < sys.maxsize]
        for hypervisor in target_hypervisors:
            this_critical_servers = hostname2servers_map.get(hypervisor.name, [])
            h_vol = sum([len(s.attached_volumes) for s in this_critical_servers])
            h_ram = sum([calc_ram_num(s.ram) for s in this_critical_servers])
            hypervisor.extinfo["score"] = weight_vol * h_vol + weight_ram * h_ram
            hypervisor.extinfo["servers"] = len([s for s in servers if s.hypervisor_hostname == hypervisor.name])
        target_hypervisors = sorted(target_hypervisors, key=(lambda h: (h.extinfo["score"], h.extinfo["servers"])))[:5]

        # ADDED: adjustment (ST)
        # // Target host memory utilization must not exceed 90%
        target_hypervisors = [h for h in target_hypervisors if h.usage_info.mem_usage < target_max_usage]
        # ADDED: adjustment (ND)

        # (potential_target_hostnames.length == 0) ? continue : ;
        # // '- no target hypervisor found for this critical server
        if not target_hypervisors:
            handler.logger.print(f'\'- "{source_hostname}" has no potential targets')
            continue

        # target_hostname <- final_target_hypervisors[random].name;
        target_hostname = random.choice(target_hypervisors).name  # target_hypervisors[0].name

        if (source_hostname, target_hostname) not in s8t2num_map:
            s8t2num_map[(source_hostname, target_hostname)] = 0
        s8t2num_map[(source_hostname, target_hostname)] += 1

        # // update counter for instructing allocations of the next critical server
        # counter[source_hostname] -= 1;
        # counter[target_hostname] += 1;
        hostname2counter_map[source_hostname] -= 1
        hostname2counter_map[target_hostname] += 1

    handler.logger.print(f'Alloc: S8T2N ->', s8t2num_map)
    handler.logger.print(f'Alloc: result ->', hostname2counter_map, "\n")

    sid2allocation_map: dict[str, Allocation] = dict()

    critical_sid2server_map: dict[str, Server] = {s.id: s for s in critical_servers}
    critical_sid2cluster_map: dict[str, ClusterWithMembers] = dict()
    for cluster_with_members in clusters_with_members:
        for server_id in cluster_with_members["uuid2member_map"]:
            if server_id not in critical_sid2server_map:
                continue
            critical_sid2cluster_map[server_id] = cluster_with_members

    hostname2servers_dyn_map = copy.deepcopy(hostname2servers_map)
    for source_hostname, target_hostname in s8t2num_map:
        for _ in range(s8t2num_map[(source_hostname, target_hostname)]):
            source_servers = hostname2servers_dyn_map[source_hostname]
            target_servers = hostname2servers_dyn_map.get(target_hostname, [])

            # // Only migrate VMs in ACTIVE state
            # source_servers <- [source_servers[i]:(status == "active"), ...];
            # // Whitelist: Prohibit migrating whitelisted VMs
            # source_servers <- [source_servers[i]:(uuid !<< whitelist), ...];
            source_servers = [s for s in source_servers if str(s.status).lower() == "active" and s.id not in whitelist]
            if not source_servers:
                continue

            source_vol_num = sum([s.extinfo["vol"] for s in source_servers])
            source_ram_num = sum([s.extinfo["ram"] for s in source_servers])
            target_vol_num = sum([s.extinfo["vol"] for s in target_servers])
            target_ram_num = sum([s.extinfo["ram"] for s in target_servers])
            exp_dist = (source_vol_num - (source_vol_num + target_vol_num) / 2,
                        source_ram_num - (source_ram_num + target_ram_num) / 2)

            try:
                source_servers = sorted(source_servers, key=(
                    lambda s: (
                        -int(s.id in critical_sid2cluster_map),  # migrate member server at first
                        (weight_vol * abs(s.extinfo["vol"] - exp_dist[0]) +
                         weight_ram * abs(s.extinfo["ram"] - exp_dist[1])))))
            except Exception as e:
                handler.logger.print(f"sort.error -> {e}")
                source_servers = sorted(source_servers, key=(
                    lambda s: (
                        -int(s.id in critical_sid2cluster_map),  # migrate member server at first
                        (weight_vol * abs(s.extinfo["vol"] - exp_dist[0]) +
                         weight_ram * abs(s.extinfo["ram"] - exp_dist[1])))))

            print(f'[{source_hostname}] ({source_vol_num:.1f}, {source_ram_num:.1f})',
                  f'- ({((source_vol_num + target_vol_num) / 2):.1f}, {((source_ram_num + target_ram_num) / 2):.1f}) '
                  f'= ({exp_dist[0]:.1f}, {exp_dist[1]:.1f})',
                  [(s.id, "isMember" if s.id in critical_sid2cluster_map else "",
                    len(s.attached_volumes), round(calc_ram_num(s.ram), 2)) for s in source_servers])

            server = None
            for source_server in source_servers:
                if source_server.id in critical_sid2cluster_map:
                    try:
                        cluster_with_members: ClusterWithMembers = critical_sid2cluster_map[source_server.id]
                        cluster_members: list[Server] = [
                            critical_sid2server_map[sid]
                            for sid in cluster_with_members["uuid2member_map"] if sid in critical_sid2server_map]

                        critical_num = len(cluster_members)
                        avail_h_num = len(name2hypervisor_map)
                        member_average_num = math.ceil(critical_num / avail_h_num) if avail_h_num else 0

                        # source_contained_members: list[ServerWithCMDB] = [
                        #     critical_sid2server_map[s.id] for s in source_servers if s.id in critical_sid2cluster_map]
                        # target_contained_members: list[ServerWithCMDB] = [
                        #     critical_sid2server_map[s.id] for s in target_servers if s.id in critical_sid2cluster_map]
                        # if not (len(source_contained_members) > member_average_num > len(target_contained_members)):
                        #     handler.logger.print(
                        #         f'member {source_server.id} in '
                        #         f'cluster {cluster["name"]} ({member_average_num}) on '
                        #         f'source {source_hostname} ({len(source_contained_members)}) is out of '
                        #         f'target {target_hostname} ({len(target_contained_members)})')
                        #     continue

                        source_contained_members: list[Server] = [
                            critical_sid2server_map[s.id] for s in source_servers
                            if s.id in cluster_with_members["uuid2member_map"] and s.id in critical_sid2server_map]
                        target_contained_members: list[Server] = [
                            critical_sid2server_map[s.id] for s in target_servers
                            if s.id in cluster_with_members["uuid2member_map"] and s.id in critical_sid2server_map]
                        if not (len(source_contained_members) >= member_average_num > len(target_contained_members)):
                            handler.logger.print(
                                f'member {source_server.id} in '
                                f'cluster {cluster_with_members["name"]} ({member_average_num}) on '
                                f'source {source_hostname} ({len(source_contained_members)}) is out of '
                                f'target {target_hostname} ({len(target_contained_members)})')
                            continue
                    except Exception as e:
                        handler.logger.print(f'failed to process member "{source_server.id}": {e}')

                if target_hypervisor := name2hypervisor_map.get(target_hostname):
                    mem_left = target_max_usage * target_hypervisor.usage_info.mem_total - \
                               target_hypervisor.usage_info.mem_used
                    if mem_left <= source_server.ram // 1024:
                        handler.logger.print(
                            f'server {source_server.id} with ram {source_server.ram // 1024}GB is out of '
                            f'hypervisor {target_hypervisor.name} left ram {mem_left:.2f}GB')
                        continue
                server = source_server
                break
            if not server:
                handler.logger.print(f'no server chose on source hypervisor "{source_hostname}"')
                continue

            hostname2servers_dyn_map[source_hostname] = [
                s for s in hostname2servers_dyn_map[source_hostname] if s.id != server.id]
            if target_hostname not in hostname2servers_dyn_map:
                hostname2servers_dyn_map[target_hostname] = []
            hostname2servers_dyn_map[target_hostname].append(server)

            if server.id not in sid2allocation_map:
                sid2allocation_map[server.id] = Allocation(
                    platform_name, server, [], configs=[{"retries": 1, "timeout": 1200}])
            if not sid2allocation_map[server.id].target_hostnames:  # ADDED: limit target to exactly 1
                sid2allocation_map[server.id].add_target_hypervisor(name2hypervisor_map[target_hostname])

            handler.logger.print(f'\'- {server.id}:"{source_hostname}" ===> {target_hostname}')
        handler.logger.print("-")

    # allocations <- [alloc[migrating_servers[1]], ..., alloc[migrating_servers[N]]];
    if not (allocations := list(sid2allocation_map.values())):
        handler.logger.print(message := f'no allocation for critical balance task')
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
