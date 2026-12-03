import sqlalchemy
import typing
import copy

from core.handler import SyncHandler
from modules.cloud.providers.provider_factory import create_connected
from modules.cloud.providers.openstack.provider import OpenStackProvider
from modules.cloud.providers.openstack.resource import Server, Volume
from modules.zabbix.zabbixapi import ZabbixApi
from orm.models.task_transaction import TaskTransactionLog
from orm.models.cloud import CloudPlatform, AssetServer
from orm.dbtools import new_session


def load_dynamic_resources(handler: SyncHandler, platform_name: str, server_id: str) -> dict:
    prefix = "LoadDynamicResources"

    with new_session(CloudPlatform) as session:
        cloud_platform = session.query(CloudPlatform).filter_by(
            name=platform_name, provider=CloudPlatform.Type.OPENSTACK,
            enabled=True, deleted_at=None
        ).first()
    if not cloud_platform:
        handler.logger.print(f'{prefix}.error', message := f'no openstack platform "{platform_name}" found')
        handler.add_log(f'Platform "{platform_name}" not found', level="error")
        return {"code": 404, "message": message}
    
    try:
        admin_opi = typing.cast(OpenStackProvider, create_connected(cloud_platform, retries=2))
    except Exception as e:
        handler.logger.print(f'{prefix}.error', message := f'failed to connect to platform "{platform_name}"')
        handler.add_log(f'Failed to connect to platform "{platform_name}" (admin): {e}', level="error")
        return {"code": 401, "message": message}
    
    if not (server := admin_opi.find_server(server_id)):
        handler.logger.print(f'{prefix}.error', message := f'no server found with id "{server_id}"')
        handler.add_log(f'OpenStack VM "{server_id}" not found', level="error")
        return {"code": 404, "message": message}
    
    if not (project := admin_opi.find_project(project_id := server.project_id)):
        handler.logger.print(f'{prefix}.error', message := f'no project found with id "{project_id}"')
        handler.add_log(f'Tenant "{project_id}" not found')
        return {"code": 404, "message": message}
    
    platform_config = copy.deepcopy(dict(cloud_platform.config))
    platform_config["project_id"] = project.id
    platform_config["project_name"] = project.name
    
    try:
        opi = typing.cast(OpenStackProvider, create_connected(cloud_platform, config=platform_config, retries=2))
    except Exception as e:
        handler.logger.print(f'{prefix}.error', message := f'failed to connect to platform "{platform_name}"')
        handler.add_log(f'Failed to connect to platform "{platform_name}" (tenant: {project_id}): {e}', level="error")
        return {"code": 401, "message": message}
    handler.add_log(f'Connected to platform "{platform_name}" (tenant: {project_id})')

    return {"code": 200, "data": {"admin_opi": admin_opi, "opi": opi}}


def load_static_resources(
        handler: SyncHandler,
        admin_opi: OpenStackProvider, opi: OpenStackProvider,
        server_id: str, server_ip: str, target_image_name: str) -> dict:
    prefix = "LoadStaticResources"

    handler.add_log(f'Starting to load data for VM {server_id} ({server_ip}) on platform {opi.platform_name}')

    if not (server := admin_opi.find_server(server_id)):
        handler.logger.print(f'{prefix}.error', f'no server found with id "{server_id}" (A)')
        handler.add_log(f'OpenStack VM "{server_id}" not found (admin)', level="error")
        if not (server := opi.find_server(server_id)):
            handler.logger.print(f'{prefix}.error', message := f'no server found with id "{server_id}" (U)')
            handler.add_log(f'OpenStack VM "{server_id}" not found (user)', level="error")
            return {"code": 404, "message": message}

    volumes: list[Volume] = []
    for attached_volume in server.attached_volumes:
        if not (volume := opi.get_volume(vol_id := attached_volume.get("id"))):
            handler.logger.print(
                f'{prefix}.error ->', message := f'no volume found with id "{vol_id}" in attached volumes')
            handler.add_log(f'Disk "{vol_id}" not found', level="error")
            return {"code": 404, "message": message}
        volumes.append(volume)
    os_volumes = [volume for volume in volumes if volume.is_bootable]
    data_volumes = [volume for volume in volumes if not volume.is_bootable]

    if not os_volumes and opi.platform_name in ("va32_o1",):
        volume_type = "ceph"
        az = "nova"
        if data_volumes:
            volume_type = data_volumes[0].volume_type
            az = data_volumes[0].az
        os_volumes = [Volume(dict(
            id="", name="", size=100, volume_type=volume_type,
            az=az, platform_name=opi.platform_name, status="in-use", is_bootable=True))]

    handler.add_log(f'Found {len(volumes)} disks ({len(os_volumes)} system disks, {len(data_volumes)} data disks)')

    try:
        ports = [x for x in opi.conn.network.ports(device_id=server.id)]
        ports = sorted(ports, key=(lambda x: 0 if server_ip in {ip["ip_address"] for ip in x.fixed_ips} else 1))
    except Exception as e:
        handler.logger.print(f'{prefix}.error ->', message := f'failed to get ports of server "{server.id}": {e}')
        handler.add_log(f'Failed to find VM "{server_id}" network ports: {e}', level="error")
        return {"code": 500, "message": message}
    try:
        floating_ips = sum([[x for x in opi.conn.network.ips(port_id=x.id)] for x in ports], [])
    except Exception as e:
        handler.logger.print(f'{prefix}.error ->', message := f'failed to get floating-ips: {e}')
        handler.add_log(f'Failed to find floating IPs: {e}', level="error")
        return {"code": 500, "message": message}
    handler.add_log(f'Found {len(ports)} network ports and {len(floating_ips)} floating IPs')

    try:
        if not (native_server := opi.conn.compute.find_server(server.id, all_projects=True)) or not (
                flavor := opi.conn.get_flavor(native_server.flavor.id)):
            handler.logger.print(f'{prefix}.error ->', message := f'no flavor found')
            handler.add_log(f'Flavor not found', level="error")
            return {"code": 404, "message": message}
    except Exception as e:
        handler.logger.print(f'{prefix}.error ->', message := f'failed to get flavor: {e}')
        handler.add_log(f'Failed to find Flavor: {e}', level="error")
        return {"code": 500, "message": message}

    try:
        if not (target_image := opi.conn.get_image(target_image_name)):
            handler.logger.print(f'{prefix}.error ->', message := f'no image found with name "{target_image_name}"')
            handler.add_log(f'Image "{target_image_name}" not found', level="error")
            return {"code": 404, "message": message}
    except Exception as e:
        handler.logger.print(
            f'{prefix}.error ->', message := f'failed to get image with name "{target_image_name}": {e}')
        handler.add_log(f'Failed to find image "{target_image_name}": {e}', level="error")
        return {"code": 500, "message": message}

    with new_session(AssetServer) as session:
        asset_server = session.query(AssetServer).filter(
            AssetServer.native_id == server_id,
            sqlalchemy.func.lower(AssetServer.platform_type) == CloudPlatform.Type.OPENSTACK,
            AssetServer.asset_type == AssetServer.AssetType.VM,
            AssetServer.platform_name == opi.platform_name,
            AssetServer.public_ips.contains(server_ip),
            AssetServer.biz_status == AssetServer.BizStatus.ACTIVE,
            AssetServer.deleted_at.is_(None)
        ).first()
    if not asset_server:
        handler.logger.print(f'{prefix}.error ->', message := f'no asset server found with uuid "{server_id}"')
        handler.add_log(f'No available VM "{server_id}" found in the asset_server table', level="error")
        return {"code": 404, "message": message}

    return {
        "code": 200,
        "data": {
            "source_server": server, "os_volumes": os_volumes, "data_volumes": data_volumes,
            "ports": ports, "floating_ips": floating_ips, "source_flavor": flavor,
            "target_image": target_image,
            "asset_server": asset_server
        }
    }


def execute_precheck(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    return {"code": 200, "data": None}


def rollback_precheck(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    return {"code": 200, "data": None}


def execute_stop_monitor(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    prefix = "StopMonitor"

    global_contextdata = header_txlog.contextdata or dict()

    source_server = Server(global_contextdata["source_server"])
    server_id = f'{source_server.name}|_|{source_server.id}'
    server_ip = global_contextdata["node_ip"]  # "vip"

    handler.add_log(f'[EXECUTION] Monitoring shutdown started')

    zabbix_api = ZabbixApi(retries=3, interval=5)
    resp = zabbix_api.stop_monitor(server_id, server_ip)

    handler.add_log(f'[EXECUTION] Monitoring shutdown API response: {resp}')
    handler.add_log(f'[EXECUTION] Monitoring shutdown completed')
    return {"code": 200, "data": None}


def rollback_stop_monitor(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    prefix = "StartMonitor"

    global_contextdata = header_txlog.contextdata or dict()
    wsn = header_txlog.wsn
    source_server = Server(global_contextdata["source_server"])
    uuid = source_server.id
    server_id = f'{source_server.name}|_|{source_server.id}'
    server_ip = global_contextdata["node_ip"]  # "vip"

    if global_contextcache.get("orchestration_target") == "db":
        handler.add_log(f'[ROLLBACK] Monitoring shutdown rollback (enable monitoring) started')

        zabbix_api = ZabbixApi(retries=3, interval=5)
        resp = zabbix_api.start_monitor(server_id, server_ip)

        handler.add_log(f'[ROLLBACK] Monitoring shutdown API response: {resp}')
        if resp["code"] >= 400:
            return {"code": 200, "data": None}
        handler.add_log(f'[ROLLBACK] Monitoring shutdown rollback (enable monitoring) completed')

    return {"code": 200, "data": None}


def execute_orchestration(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict
) -> dict:
    prefix = "Orchestration"
    handler.add_log(f'[EXECUTION] Target host orchestration')
    ...
    handler.add_log(f'[EXECUTION] Target host orchestration completed')
    return {"code": 200, "data": None}


def rollback_orchestration(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    prefix = "Orchestration"
    handler.add_log(f'[ROLLBACK] Target host orchestration')

    handler.add_log(f'[ROLLBACK] Target host orchestration completed')
    return {"code": 200, "data": None}
