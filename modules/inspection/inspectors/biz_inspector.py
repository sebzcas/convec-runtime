from modules.inspection.resource import BizInfo, EnrichedServer, ServerType
from modules.cloud.providers.cloud_provider import CloudProvider
from orm.models.cloud import AssetServer
from orm.dbtools import new_session


async def inspect_servers(opi: CloudProvider, servers: list[ServerType]) -> list[EnrichedServer]:
    gid2enriched_server_map: dict[str, EnrichedServer] = {
        opi.get_convec_global_id(server): EnrichedServer(server)
        for server in servers
    }

    with new_session(AssetServer) as session:
        asset_servers: list[AssetServer] = session.query(AssetServer).filter(
            AssetServer.global_id.in_(list(gid2enriched_server_map)),
            AssetServer.deleted_at.is_(None)
        ).all()
    for asset_server in asset_servers:
        if (global_id := asset_server.global_id) and global_id in gid2enriched_server_map:
            gid2enriched_server_map[global_id].biz_info = BizInfo(
                priority=asset_server.priority,
                landscape=asset_server.landscape,
                name=asset_server.name,
                owner=asset_server.owner,
                status=asset_server.biz_status
            )
    return list(gid2enriched_server_map.values())
