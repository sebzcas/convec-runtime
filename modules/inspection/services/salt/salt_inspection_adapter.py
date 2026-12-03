import asyncio

from modules.inspection.services.salt.salt_service import execute_salt_batch, SaltApi
from modules.inspection.resource import ServerType, EnrichedServer
from modules.cloud.providers.cloud_provider import CloudProvider
from orm.models.cloud import AssetServer
from orm.dbtools import new_session


def _load_asset_servers(global_ids: list[str]) -> list[AssetServer]:
    with new_session(AssetServer) as session:
        return session.query(AssetServer).filter(
            AssetServer.global_id.in_(global_ids),
            AssetServer.deleted_at.is_(None)
        ).all()


async def inspect_salt_outputs(
        opi: CloudProvider, servers: list[ServerType], command: str
) -> tuple[dict[str, EnrichedServer], dict[str, str]]:
    gid2enriched_server_map = {
        opi.get_convec_global_id(server): EnrichedServer(server)
        for server in servers
    }

    if not gid2enriched_server_map:
        return gid2enriched_server_map, dict()

    asset_servers = await asyncio.to_thread(
        _load_asset_servers, list(gid2enriched_server_map)
    )

    master2saltkeys_map: dict[str, list[str]] = dict()
    saltkey2global_ids_map: dict[str, list[str]] = dict()

    for asset_server in asset_servers:
        global_id = asset_server.global_id
        saltinfo = (asset_server.extra or dict()).get("saltinfo") or dict()

        master = saltinfo.get("master")
        saltkey = saltinfo.get("saltkey")

        if not master or not saltkey:
            continue

        master2saltkeys_map.setdefault(master, []).append(saltkey)
        saltkey2global_ids_map.setdefault(saltkey, []).append(global_id)

    async def execute_master(this_master: str, this_saltkeys: list[str]):
        return await asyncio.to_thread(
            execute_salt_batch,
            api=SaltApi(this_master), saltkeys=this_saltkeys,
            func="cmd.run", args=(command,), kwargs=None,
            target_type="list", client="local",
            batch_size=100, retries=1, retry_interval=5, timeout=120,
        )

    master_results = await asyncio.gather(
        *[
            execute_master(master, list(dict.fromkeys(saltkeys)))
            for master, saltkeys in master2saltkeys_map.items()
        ],
        return_exceptions=True
    )

    global_id2output: dict[str, str] = dict()

    for master, result in zip(master2saltkeys_map, master_results):
        if isinstance(result, Exception):
            continue

        if result.get("code", 500) >= 400:
            continue

        for saltkey, output in (result.get("data") or dict()).items():
            for global_id in saltkey2global_ids_map.get(saltkey, []):
                global_id2output[global_id] = output

    return gid2enriched_server_map, global_id2output
