import typing
import time

from core.handler import SyncHandler, HandlerExecutionResult
from handlers.cluster_management.cluster_balance.controllers import allocation_controller
from handlers.cluster_management.services.loader import ClusterWithMembers, Member, load_cluster_with_members
from modules.inspection.inspectors.inspection_service import inspect_servers_or_hypervisors_many
from modules.cloud.migration.migration_controller import migrate_in_parallel, RespWithFailedServers, FailedServer
from modules.cloud.migration.services.allocation_service import (
    Allocation, AllocationConfigHelper, substantiate_allocations
)
from modules.cloud.providers import provider_factory
from modules.cloud.providers.cloud_provider import CloudProvider
from modules.cloud.providers.openstack.provider import OpenStackProvider
from modules.cloud.providers.openstack.resource import Server
from orm.models.cloud import CloudPlatform, Cluster, ClusterMember
from orm.dbtools import new_session
from utils import printutils


class ClusterBalanceHandler(SyncHandler):
    def handle(self, parameters: dict) -> HandlerExecutionResult:
        self.add_log(f"Starting cluster balancing (TaskExecutionId: {self.task_execution_id})")

        # variables -> {
        #   "cluster_id": null        // for all clusters
        #               | [str, ...]  // for multiple clusters
        #               | str         // for a specific cluster
        #
        #   "platform_name": null        // for all platforms
        #                  | [str, ...]  // for multiple platforms
        #                  | str         // for a specific platform
        # }
        variables = parameters or dict()

        # load clusters
        with new_session(Cluster) as session:
            clusters: list[Cluster] = session.query(Cluster).filter(Cluster.deleted_at.is_(None)).all()

        # ALL - null, MULTIPLE - [str, ...], SINGLE - str
        cluster_ids = variables.get("cluster_id")
        if not cluster_ids:
            mode = "ALL"
        elif isinstance(cluster_ids, list):
            mode = "MULTIPLE"
            clusters = [cluster for cluster in clusters if cluster.id in cluster_ids]
        elif isinstance(cluster_ids, str):
            mode = "SINGLE"
            clusters = [cluster for cluster in clusters if cluster.id == cluster_ids]
        else:
            self.logger.print(f'`cluster_id` must be a specific string value, a list of strings, or null')
            self.add_log('Invalid input parameters: field "cluster_id" has an invalid type')
            return HandlerExecutionResult.parse({"code": 400, "message": f'`id` {cluster_ids} is in illegal format'})
        
        with new_session(CloudPlatform) as session:
            cloud_platforms: list[CloudPlatform] = session.query(CloudPlatform).filter(
                CloudPlatform.type == CloudPlatform.Type.OPENSTACK,
                CloudPlatform.enabled.is_(True),
                CloudPlatform.deleted_at.is_(None)
            ).all()
        allowed_platform_names = [x.name for x in cloud_platforms]

        selected_platform_names = variables.get("platform_name")
        if not selected_platform_names:
            p_mode = "ALL"
            selected_platform_names = allowed_platform_names
        elif isinstance(selected_platform_names, list):
            p_mode = "MULTIPLE"
            selected_platform_names = [x for x in selected_platform_names if x in allowed_platform_names]
        elif isinstance(selected_platform_names, str):
            p_mode = "SINGLE"
            selected_platform_names = [x for x in allowed_platform_names if x == selected_platform_names]
        else:
            self.logger.print(f'`platform_name` must be a specific string value, a list of strings, or null')
            self.add_log('Invalid input parameters: field "platform_names" has an invalid type')
            return HandlerExecutionResult.parse({
                "code": 400, "message": f'`platform_name` {selected_platform_names} is in illegal format'
            })

        self.logger.print("Variables ->", variables)
        self.add_log('Input parameter validation completed')

        if not clusters:
            message = f'Clusters({mode}:0) -> no cluster found'
            self.logger.print(message)
            self.add_log(f'No clusters are participating in this balance run')
            return HandlerExecutionResult.parse({"code": 302, "message": message, "data": None})
        self.logger.print(
            f"Clusters({mode}:{len(clusters)}) -> {('*' if mode == 'ALL' else [cluster.name for cluster in clusters])}")
        self.add_log(
            ("All clusters" if mode == "ALL" else f'Clusters {[cluster.name for cluster in clusters]} ')
            + 'will participate in this balance run')

        self.set_progress(5)

        # load clusters with members
        self.logger.print(f"PlatformNames[allowed] -> ({len(allowed_platform_names)})", allowed_platform_names)
        allowed_platform_names = [x for x in allowed_platform_names if x in selected_platform_names]
        self.logger.print(f"PlatformNames[input:{p_mode}] -> ({len(allowed_platform_names)})", allowed_platform_names)

        with new_session(ClusterMember) as session:
            members = session.query(ClusterMember).filter(
                ClusterMember.platform_name.in_(allowed_platform_names),
                ClusterMember.cluster_id.in_({cluster.id for cluster in clusters}),
                ClusterMember.deleted_at.is_(None)
            ).all()
        platform_names = list({member.platform_name for member in members})
        cluster_ids = {member.cluster_id for member in members}
        clusters = [cluster for cluster in clusters if cluster.id in cluster_ids]
        self.logger.print(f"Clusters (in selected platforms) ->", len(clusters))

        # clusters -> cluster&members;
        if (resp := load_cluster_with_members(clusters, members))["code"] >= 400:
            self.logger.print("LoadClusterWithMembers.error -> " + resp["message"])
            self.add_log("Failed to load clusters")
            return HandlerExecutionResult.parse(resp)
        all_cluster_with_members: list[ClusterWithMembers] = resp["data"]

        all_cluster_with_members = [x for x in all_cluster_with_members if len(x["uuid2member_map"]) > 1]
        self.logger.print(f"Clusters (with more than 1 members) ->", len(all_cluster_with_members))
        self.add_log(f'{len(clusters)} clusters will participate in balance across platforms {platform_names}')

        self.set_progress(8)

        opi2hypervisors_map: dict[CloudProvider, list] = dict()
        opi2servers_map: dict[CloudProvider, list] = dict()
        for platform_name in platform_names:
            opi = typing.cast(OpenStackProvider, provider_factory.create_connected(
                platform_name, provider_type=CloudPlatform.Type.OPENSTACK
            ))
            opi2hypervisors_map[opi] = opi.list_hypervisors()
            opi2servers_map[opi] = opi.list_servers()

        self.logger.print("LoadHypervisorsWithUsages -> ST")
        opi2hypervisors_map = inspect_servers_or_hypervisors_many(opi2hypervisors_map, targets=("usage",))
        all_hypervisors_with_usages = [h for hypervisors in opi2hypervisors_map.values() for h in hypervisors]
        self.logger.print(f'LoadHypervisorsWithUsages -> ND: {len(all_hypervisors_with_usages)} total')

        all_hypervisors_with_usages = [h for h in all_hypervisors_with_usages if h.state.lower() == "up"]

        self.logger.print("LoadServersWithCMDB -> ST")
        opi2servers_map = inspect_servers_or_hypervisors_many(opi2servers_map, targets=("biz",))
        all_servers_with_cmdb = [s for servers in opi2servers_map.values() for s in servers]
        self.logger.print(f'LoadServersWithCMDB -> ND: {len(all_servers_with_cmdb)} total')

        id2server_cmdb_map: dict = {x.id: x for x in all_servers_with_cmdb}

        for cluster_with_members in all_cluster_with_members:
            # missing_member_ids: list[str] = []
            for server_id in cluster_with_members["uuid2member_map"]:
                if not (server_with_cmdb := id2server_cmdb_map.get(server_id)):
                    self.logger.print(
                        f'Match.error -> no member found with `vm_uuid` "{server_id}" in `all_servers_with_cmdb`')
                    # missing_member_ids.append(server_id)
                    continue
                cluster_with_members["uuid2member_map"][server_id].update({
                    "az": server_with_cmdb.az,
                    "priority": server_with_cmdb.priority, "landscape": server_with_cmdb.landscape})
        all_cluster_members: list[Member] = sum(
            [list(x["uuid2member_map"].values()) for x in all_cluster_with_members], [])
        all_cid2cluster_with_members_map: dict[str, ClusterWithMembers] = {
            x["id"]: x for x in all_cluster_with_members}

        self.set_progress(10)

        self.logger.print("begin to allocate")
        self.add_log("Starting cluster balancing plan generation")
        platform2az2allocations_map: dict[str, dict[str, list[Allocation]]] = dict()

        for platform_name in platform_names:
            azs = list({h.az for h in all_hypervisors_with_usages if h.platform_name == platform_name})

            platform2az2allocations_map[platform_name]: dict[str, list[Allocation]] = dict()

            for az in azs:
                if az not in platform2az2allocations_map[platform_name]:
                    platform2az2allocations_map[platform_name][az] = []

                hypervisors_with_usages = [
                    h for h in all_hypervisors_with_usages if h.platform_name == platform_name and h.az == az]
                servers_with_cmdb = [
                    s for s in all_servers_with_cmdb if s.platform_name == platform_name and s.az == az]
                cluster_members = [
                    m for m in all_cluster_members
                    if m["platform_name"] == platform_name and "az" in m and m["az"] == az]

                cid2cluster_with_members_map = dict()
                for cluster_member in cluster_members:
                    cluster_member: Member = cluster_member
                    if (cluster_id := cluster_member["cluster_id"]) not in all_cid2cluster_with_members_map:
                        self.logger.print(f'no cluster found with id "{cluster_id}" in cid-cluster map')
                        continue
                    cluster_with_members = all_cid2cluster_with_members_map[cluster_id]
                    if cluster_id not in cid2cluster_with_members_map:
                        cid2cluster_with_members_map[cluster_id] = {
                            "id": cluster_id, "name": cluster_with_members["name"], "uuid2member_map": dict()
                        }
                    cid2cluster_with_members_map[cluster_id]["uuid2member_map"][cluster_member["uuid"]] = cluster_member
                clusters_with_members = list(cid2cluster_with_members_map.values())

                resp = allocation_controller.allocate(
                    self, clusters_with_members, platform_name, az, hypervisors_with_usages, servers_with_cmdb)
                if resp["code"] == 204:
                    self.logger.print("IsMembersBalanced: true\n")
                    continue
                self.logger.print()
                if resp["code"] >= 400:
                    continue
                this_allocations: list[Allocation] = resp["data"]
                platform2az2allocations_map[platform_name][az] = this_allocations
        self.logger.print("complete to allocate")
        self.add_log(f"Plan generation completed")

        self.set_progress(30)

        # allocations -> substantiated_allocations;
        self.logger.print("begin to substantiate allocations")
        self.add_log("Starting resource preparation for migration")
        allocations: list[Allocation] = []
        for platform_name in platform2az2allocations_map:
            for az in platform2az2allocations_map[platform_name]:
                allocations.extend(platform2az2allocations_map[platform_name][az])
        self.logger.print(f"All Allocations ({len(allocations)}):")
        self.logger.print("\n" + printutils.tabulate([{
            "platform_name": a.platform_name, "server_id": a.server.id, "target_hostnames": a.target_hostnames,
            "configs": [AllocationConfigHelper.parse_to_input(cfg) for cfg in a.configs]
        } for a in allocations]))
        if not allocations:
            self.logger.print("no allocation")
            self.add_log("Clusters already satisfy balance constraints; no migration required")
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

        self.logger.print("ND: migration (%.2fs)" % (time.time() - start_time,))

        stable = {server.id: {
            "id": server.id[:4] + "..." + server.id[-4:], "host": server.hypervisor_hostname,
            "ips": server.ips, "name": server.name, "status": server.status} for server in results}
        stable = printutils.add_tag(stable, [s.id for s in failed_servers], "_failed", val="x")
        self.logger.print(f"Servers (Migrated:{len(results)} / Failed:{len(failed_servers)}):")
        self.logger.print("\n" + printutils.tabulate(list(stable.values())))

        self.logger.print("complete to balance")
        self.add_log("Migration completed")

        self.set_progress(100)

        self.logger.print('completed')
        self.add_log("Cluster balancing completed")

        return HandlerExecutionResult.parse({"code": 200, "data": None})
