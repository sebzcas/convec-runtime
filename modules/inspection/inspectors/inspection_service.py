import asyncio
import typing

from modules.inspection.inspectors import usage_inspector, os_inspector, biz_inspector
from modules.inspection.resource import EnrichedServer, ServerType, UsageInfo, OSInfo, BizInfo
from modules.cloud.providers.cloud_provider import CloudProvider


async def async_inspect_servers_or_hypervisors(
        opi: CloudProvider,
        servers_or_hypervisors: list[ServerType],
        targets: tuple[typing.Literal["usage", "os", "biz"] | str, ...]
) -> list[ServerType]:
    for x in servers_or_hypervisors:
        x.usage_info = UsageInfo()
        x.os_info = OSInfo()
        x.biz_info = BizInfo()

    tasks = []

    for target in targets:
        if target == "usage":
            tasks.append(usage_inspector.inspect_servers(opi, servers_or_hypervisors))
        elif target == "os":
            tasks.append(os_inspector.inspect_servers(opi, servers_or_hypervisors))
        elif target == "biz":
            tasks.append(asyncio.to_thread(biz_inspector.inspect_servers, opi, servers_or_hypervisors))

    if not tasks:
        # return [EnrichedServer(server) for server in servers_or_hypervisors]
        return servers_or_hypervisors

    results = await asyncio.gather(*tasks)

    gid2enriched_server_map = {
        opi.get_convec_global_id(server): EnrichedServer(server)
        for server in servers_or_hypervisors
    }

    for result in results:
        for enriched_server in result:
            global_id = opi.get_convec_global_id(enriched_server.resource)
            if global_id in gid2enriched_server_map:
                target = gid2enriched_server_map[global_id]
                target.usage_info = enriched_server.usage_info
                target.os_info = enriched_server.os_info
                target.biz_info = enriched_server.biz_info

    # return list(gid2enriched_server_map.values())
    for x in servers_or_hypervisors:
        if (global_id := opi.get_convec_global_id(x)) in gid2enriched_server_map:
            enriched_server = gid2enriched_server_map[global_id]
            x.usage_info = enriched_server.usage_info
            x.os_info = enriched_server.os_info
            x.biz_info = enriched_server.biz_info
    return servers_or_hypervisors


def inspect_servers_or_hypervisors(
        opi: CloudProvider,
        servers_or_hypervisors: list[ServerType],
        targets: tuple[typing.Literal["usage", "os", "biz"] | str, ...]
) -> list[ServerType]:
    return asyncio.run(async_inspect_servers_or_hypervisors(
        opi, servers_or_hypervisors, targets=targets
    ))


async def asynch_inspect_servers_or_hypervisors_many(
        opi2servers_or_hypervisors_map: dict[CloudProvider, list[ServerType]],
        targets: tuple[typing.Literal["usage", "os", "biz"] | str, ...]
) -> dict[CloudProvider, list[ServerType]]:
    opi_list = list(opi2servers_or_hypervisors_map)

    results = await asyncio.gather(*[
        inspect_servers_or_hypervisors(
            opi, opi2servers_or_hypervisors_map[opi], targets=targets
        )
        for opi in opi_list
    ])

    return dict(zip(opi_list, results))


def inspect_servers_or_hypervisors_many(
        opi2servers_or_hypervisors_map: dict[CloudProvider, list[ServerType]],
        targets: tuple[typing.Literal["usage", "os", "biz"] | str, ...]
) -> dict[CloudProvider, list[ServerType]]:
    return asyncio.run(asynch_inspect_servers_or_hypervisors_many(
        opi2servers_or_hypervisors_map, targets=targets
    ))
