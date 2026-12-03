import concurrent.futures
import re
import copy
import typing

from modules.cloud.providers import provider_factory
from modules.cloud.providers.openstack.provider import OpenStackProvider
from modules.cloud.providers.openstack.resource import Server, Hypervisor
from orm.models.cloud import CloudPlatform


class AllocationConfig(typing.TypedDict, total=False):
    retries: int
    force: bool | list[bool]
    timeout: float | list[float]


class AllocationConfigHelper:
    CONFIG_KEYMAP = {
        "R": {"name": "retries", "parse": (lambda s: int(s))},
        "F": {"name": "force", "parse": (lambda s: [bool(int(c)) for c in s])},
        "T": {"name": "timeout", "parse": (lambda s: [float(c) for c in s.split(",")])}}

    @staticmethod
    def extract_from_input(config_string: str) -> dict[str, int | str | AllocationConfig]:
        config_string = config_string.lstrip(":").strip('"')
        kv_pairs = config_string.split("&")

        alloc_config: AllocationConfig = dict()
        for kv_pair in kv_pairs:
            if len(kv := kv_pair.split("=")) != 2:
                return {"code": 400, "message": f'config "{kv_pair}" is in invalid format'}
            if kv[0] not in AllocationConfigHelper.CONFIG_KEYMAP:
                return {"code": 400, "message": f'config key "{kv[0]}" is invalid'}
            key = AllocationConfigHelper.CONFIG_KEYMAP[kv[0]]["name"]
            try:
                value = AllocationConfigHelper.CONFIG_KEYMAP[kv[0]]["parse"](kv[1])
            except Exception as e:
                return {"code": 400, "message": f'config value "{kv[1]}" is invalid: {e}'}
            alloc_config.update({key: value})
        return {"code": 200, "data": alloc_config}

    @staticmethod
    def parse_to_input(alloc_config: AllocationConfig) -> str:
        return f'R={alloc_config["retries"]}&' \
               f'F={"".join([str(int(force)) for force in alloc_config["force"]])}&' \
               f'T={",".join([str(timeout) for timeout in alloc_config["timeout"]])}'

    @staticmethod
    def init_configs(
            target_hostnames: list[str],
            configs: list[AllocationConfig]) -> list[AllocationConfig]:
        configs = copy.deepcopy(configs)

        if target_hostnames:
            if not configs:
                configs: list[AllocationConfig] = [{"retries": 2, "force": []}] * len(target_hostnames)
            elif len(configs) < len(target_hostnames):
                configs += [configs[-1]] * (len(target_hostnames) - len(configs))
            else:
                configs = configs[:len(target_hostnames)]

        for alloc_config in configs:
            # default retries: 2
            if "retries" not in alloc_config:
                alloc_config["retries"] = 2
            try_times = alloc_config["retries"] + 1

            # default force: false
            forces = alloc_config.get("force", [])
            if not isinstance(forces, (list, tuple)):
                forces = [forces]
            if len(forces) == 0:
                forces = [False] + [True] * (try_times - 1)
            elif len(forces) < try_times:
                forces += [forces[-1]] * (try_times - len(forces))
            else:
                forces = forces[:try_times]
            alloc_config["force"] = forces

            # default timeout: 1800s
            timeouts = alloc_config.get("timeout", [])
            if not isinstance(timeouts, (list, tuple)):
                timeouts = [timeouts]
            if len(timeouts) == 0:
                timeouts = [1800] * try_times
            elif len(timeouts) < try_times:
                timeouts += [timeouts[-1]] * (try_times - len(timeouts))
            else:
                timeouts = timeouts[:try_times]
            alloc_config["timeout"] = timeouts

        return configs


class Allocation:
    def __init__(
            self, platform_name: str, server: Server, target_hypervisors: list[Hypervisor],
            configs: AllocationConfig | list[AllocationConfig] = None, metadata: dict = None):
        self.platform_name = platform_name
        self.server = server
        self.target_hypervisors = target_hypervisors

        self.opi = None

        configs = [] if configs is None else ([configs] if isinstance(configs, dict) else configs)
        self.configs = AllocationConfigHelper.init_configs([h.name for h in target_hypervisors], configs)

        self.metadata = dict() if metadata is None else metadata

    def add_target_hypervisor(self, target_hypervisor: Hypervisor):
        self.target_hypervisors.append(target_hypervisor)
        self.configs = AllocationConfigHelper.init_configs([h.name for h in self.target_hypervisors], self.configs)

    def __str__(self) -> str:
        cfgs = [AllocationConfigHelper.parse_to_input(alloc_config) for alloc_config in self.configs]
        s = ", ".join([f'{self.target_hypervisors[i].name}:"{cfgs[i]}"' for i in range(len(self.target_hypervisors))])
        return f'<{self.platform_name}> {self.server.id} ===> {[h.name for h in self.target_hypervisors]}' + (
            f' ({s})' if s else "")

    @property
    def target_hostnames(self) -> list[str]:
        return [h.name for h in self.target_hypervisors]


def extract_allocations_from_input(s: str) -> dict[str, int | str | list[Allocation]]:
    allocations = []
    # `platform_name`:`server.id`:[`hypervisor.name`,...],...
    matches = re.findall(r"([^:]+):([\da-z]{8}-[\da-z]{4}-[\da-z]{4}-[\da-z]{4}-[\da-z]{12}):\[([^]]+)],?", s)
    for matched in matches:
        if len(matched) != 3:
            return {"code": 400, "message": f'input "{s}" is in invalid format'}
        platform_name, server_id, target_input = matched[0], matched[1], matched[2]

        target_hostnames = []
        configs: list[AllocationConfig] = []

        target_matches = re.findall(r'([-\w\d]+)(:"[^"]+")?', target_input)
        for target_matched in target_matches:
            if len(target_matched) != 2:
                return {"code": 400, "message": f'target input "{target_input}" is in invalid format'}
            target_hostname, config_string = target_matched[0], target_matched[1]

            target_hostnames.append(target_hostname)

            if (resp := AllocationConfigHelper.extract_from_input(config_string))["code"] >= 400:
                return {"code": 400, "message": f'config input "{config_string}" is in invalid format: {resp}'}
            alloc_config: AllocationConfig = resp["data"]
            configs.append(alloc_config)

        opi = typing.cast(OpenStackProvider, provider_factory.create_connected(
            platform_name, provider_type=CloudPlatform.Type.OPENSTACK
        ))
        server = opi.find_server(server_id)
        target_hypervisors = [opi.find_hypervisor(target_hostname) for target_hostname in target_hostnames]
        allocation = Allocation(platform_name, server, [h for h in target_hypervisors if h], configs=configs)
        allocation.opi = opi
        allocations.append(allocation)

    return {"code": 200, "data": allocations}


def parse_allocations_to_input(allocations: list[Allocation]) -> str:
    strings = []
    for alloc in allocations:
        target_strings = []
        for i in range(len(alloc.target_hypervisors)):
            target_hostname = alloc.target_hypervisors[i].name
            target_strings.append(f'{target_hostname}:"{AllocationConfigHelper.parse_to_input(alloc.configs[i])}"')
        strings.append(f'{alloc.platform_name}:{alloc.server.id}:[{",".join(target_strings)}]')
    # return ",".join([f'{x.platform_name}:{x.server_id}:[{",".join(x.target_hostnames)}]' for x in allocations])
    return ",".join(strings)


def _substantiate_allocations_by_platform(opi: OpenStackProvider, allocations: list[Allocation]) -> list[Allocation]:
    substantiated_allocations: list = []
    for allocation in allocations:
        if not allocation.opi:
            allocation.opi = opi
        if isinstance(allocation.server, str):
            if not (server := opi.find_server(allocation.server)):
                continue
            allocation.server = server
        target_hostnames = allocation.target_hostnames
        for i in range(len(allocation.target_hypervisors)):
            target_hypervisor = allocation.target_hypervisors[i]
            if isinstance(target_hypervisor, str):
                if not (target_hypervisor := opi.find_hypervisor(target_hypervisor)):
                    continue
                allocation.target_hypervisors[i] = target_hypervisor
        if len(target_hostnames) < len(allocation.target_hypervisors):
            continue
        substantiated_allocations.append(allocation)
    return substantiated_allocations


def substantiate_allocations(allocations: list[Allocation]) -> dict[str, int | str | list[Allocation]]:
    platform2allocations_map: dict[str, list[Allocation]] = dict()
    for alloc in allocations:
        if alloc.platform_name not in platform2allocations_map:
            platform2allocations_map[alloc.platform_name] = []
        platform2allocations_map[alloc.platform_name].append(alloc)

    providers: list[OpenStackProvider] = []
    for platform_name in platform2allocations_map:
        opi = typing.cast(OpenStackProvider, provider_factory.create_connected(
            platform_name, provider_type=CloudPlatform.Type.OPENSTACK
        ))
        providers.append(opi)
    platform2opi_map: dict[str, OpenStackProvider] = {opi.platform_name: opi for opi in providers}

    futures: dict[concurrent.futures.Future, str] = {}
    platform2results_map: dict[str, list[Allocation]] = {}

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(platform2allocations_map)) as executor:
        for platform_name, this_allocations in platform2allocations_map.items():
            if platform_name not in platform2opi_map:
                print(f'Substantiate.error -> no opi found for platform "{platform_name}"')
                continue

            opi: OpenStackProvider = platform2opi_map[platform_name]
            future = executor.submit(_substantiate_allocations_by_platform, opi, this_allocations)
            futures[future] = platform_name

        try:
            for future in concurrent.futures.as_completed(futures, timeout=300):
                platform_name = futures[future]
                try:
                    platform2results_map[platform_name] = future.result()
                except Exception as e:
                    print(f'Substantiate.error -> failed to process platform "{platform_name}": {e}')
        except concurrent.futures.TimeoutError:
            print('Substantiate.error -> execution timed out after 300 seconds')

    substantiated_allocations: list[Allocation] = []
    for platform_name in platform2allocations_map:
        for alloc in platform2results_map.get(platform_name, []):
            if not alloc.server:
                server_id = alloc.server.id if isinstance(alloc.server, Server) else alloc.server
                print(f'Substantiate.error -> no server found with id "{server_id}"')
                continue
            substantiated_allocations.append(alloc)

    if not substantiated_allocations:
        return {"code": 404, "message": "no allocation substantiated"}
    if len(substantiated_allocations) < len(allocations):
        return {"code": 302, "message": "partially failed", "data": substantiated_allocations}
    return {"code": 200, "data": substantiated_allocations}
