from openstack.network.v2.port import Port
from openstack.network.v2.floating_ip import FloatingIP
import typing
import time
import sys
import traceback

from core.handler import SyncHandler
from handlers.os_upgrade.services import openstacksdk_service
from modules.task_transaction.txlog_service import update_contextdata
from modules.cloud.providers import provider_factory
from modules.cloud.providers.openstack.provider import OpenStackProvider
from modules.cloud.providers.openstack.resource import Server, Hypervisor, Volume
from modules.inspection.inspectors.inspection_service import inspect_servers_or_hypervisors
from modules.cloud.migration.services.migration_service import MigrationBlacklistService
from orm.models.task_transaction import TaskTransactionLog
from orm.models.cloud import CloudPlatform
from utils import iputils, printutils


def execute_stop_source_server(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    handler.add_log(f'[EXECUTION] Source VM shutdown started')

    opi: OpenStackProvider = global_contextcache["opi"]

    global_contextdata = header_txlog.contextdata or dict()

    ctx_source_server = dict(global_contextdata["source_server"])

    handler.add_log(f'Starting source VM shutdown')
    if not (source_server := opi.find_server(ctx_source_server["id"])):
        handler.add_log(f'Source VM shutdown failed: source VM {ctx_source_server["id"]} not found', level="error")
        return {"code": 404, "message": f'no server found with id "{ctx_source_server["id"]}"'}

    if str(source_server.status).lower() == "shutoff":
        handler.add_log(f'Source VM is already shut down; skipping operation')
        return {"code": 204, "data": None}

    if (resp := openstacksdk_service.stop_server(opi, source_server.id))["code"] >= 400:
        handler.add_log(f'Source VM shutdown failed: {resp["message"]}', level="error")
        return {"code": resp["code"], "message": resp["message"]}

    handler.add_log(f'[EXECUTION] Source VM shutdown completed')
    return {"code": 200, "data": None}


def rollback_stop_source_server(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    handler.add_log(f'[ROLLBACK] Source VM shutdown rollback (power-on) started')
    opi: OpenStackProvider = global_contextcache["opi"]

    global_contextdata = header_txlog.contextdata or dict()

    ctx_source_server = dict(global_contextdata["source_server"])

    handler.add_log(f'Starting source VM power-on')
    if not (source_server := opi.find_server(ctx_source_server["id"])):
        handler.add_log(f'Source VM power-on failed: source VM {ctx_source_server["id"]} not found', level="error")
        return {"code": 404, "message": f'no server found with id "{ctx_source_server["id"]}"'}

    if str(source_server.status).lower() != "shutoff":
        handler.add_log(f'Source VM is not shut down; skipping operation')
        return {"code": 204, "data": None}

    if (resp := openstacksdk_service.start_server(opi, source_server.id))["code"] >= 400:
        handler.add_log(f'Source VM power-on failed: {resp["message"]}', level="error")
        return {"code": resp["code"], "message": resp["message"]}

    handler.add_log(f'[ROLLBACK] Source VM shutdown rollback (power-on) completed')
    return {"code": 200, "data": None}


def execute_detach_volumes_from_source_server(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    handler.add_log(f'[EXECUTION] Source VM disk detach started')
    opi: OpenStackProvider = global_contextcache["opi"]
    # mode = global_contextcache["volumes_operation_mode"]

    global_contextdata = header_txlog.contextdata or dict()
    mode = global_contextdata["volumes_operation_mode"]

    source_server = Server(global_contextdata["source_server"])
    volumes = [Volume(x) for x in global_contextdata["data_volumes"]]

    if mode == "2":
        new_vols: list[dict] = global_contextdata.get("new_vols") or []
        if (resp := validate_new_vols(handler, new_vols))["code"] >= 400:
            return resp
        volumes = [v for v in volumes if v.id not in {x["volume_id"] for x in new_vols}]

    handler.add_log(f'Starting source disk detach')
    if (resp := _detach_volumes(handler, opi, source_server, volumes))["code"] >= 400:
        handler.add_log(f'Source disk detach failed: {resp["message"]}', level="error")
        return resp
    handler.add_log(f'All source disks have been detached')

    handler.add_log(f'[EXECUTION] Source VM disk detach completed')
    return {"code": 200, "data": None}


def rollback_detach_volumes_from_source_server(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    handler.add_log(f'[ROLLBACK] Source VM disk detach rollback (reattach) started')
    opi: OpenStackProvider = global_contextcache["opi"]
    # mode = global_contextcache["volumes_operation_mode"]

    global_contextdata = header_txlog.contextdata or dict()
    mode = global_contextdata["volumes_operation_mode"]

    source_server = Server(global_contextdata["source_server"])
    volumes = [Volume(x) for x in global_contextdata["data_volumes"]]

    if mode == "2":
        new_vols: list[dict] = global_contextdata.get("new_vols") or []
        if (resp := validate_new_vols(handler, new_vols))["code"] >= 400:
            return resp
        volumes = [v for v in volumes if v.id not in {x["volume_id"] for x in new_vols}]

    handler.add_log(f'Starting source disk attachment')
    if (resp := _attach_volumes(handler, opi, source_server, volumes))["code"] >= 400:
        handler.add_log(f'Source disk attachment failed: {resp["message"]}', level="error")
        return resp
    handler.add_log(f'All source disks have been attached')

    handler.add_log(f'[ROLLBACK] Source VM disk detach rollback (reattach) completed')
    return {"code": 200, "data": None}


def execute_attach_volumes_to_target_server(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    handler.add_log(f'[EXECUTION] Target VM disk attachment started')
    opi: OpenStackProvider = global_contextcache["opi"]
    # mode = global_contextcache["volumes_operation_mode"]

    global_contextdata = header_txlog.contextdata or dict()
    mode = global_contextdata["volumes_operation_mode"]

    ctx_ports: list[dict] = global_contextdata.get("ports", [])

    if not global_contextdata.get("target_server") and ctx_ports:
        handler.add_log(f'Searching for missing target VM ...')
        try:
            this_port = opi.conn.get_port(ctx_ports[0]["id_"])
            if this_port.device_id:
                potential_target_server = opi.find_server(this_port.device_id)
                potential_target_os_volumes: list[Volume] = []
                for this_attached_volume in potential_target_server.attached_volumes:
                    if not (this_volume := opi.get_volume(vol_id := this_attached_volume.get("id"))):
                        return {"code": 404, "message": f'no target volume "{vol_id}" found'}
                    if not this_volume.is_bootable:
                        continue
                    potential_target_os_volumes.append(this_volume)
                ctx_potential_target_server = {**potential_target_server.to_dict(), "deleted_": False}
                ctx_potential_target_os_volumes = [x.to_dict() for x in potential_target_os_volumes]
                # rewrite to contextdata
                u_resp = update_contextdata(header_txlog.id, updating_contextdata={
                    "target_server": ctx_potential_target_server,
                    "new_os_volumes": ctx_potential_target_os_volumes})
                handler.logger.print(
                    f'failed to update potential target server to header txlog: {u_resp}'
                ) if u_resp["code"] >= 400 else ...
                global_contextdata["target_server"] = ctx_potential_target_server
                global_contextdata["new_os_volumes"] = ctx_potential_target_os_volumes
                handler.add_log(f'Found target VM "{potential_target_server.id}"')
        except Exception as e:
            handler.add_log(f'Failed to find missing target VM: {e}\n{traceback.format_exc()}', level="error")
        handler.add_log(f'Target VM search completed')

    target_server = Server(global_contextdata["target_server"])
    data_volumes = [Volume(x) for x in global_contextdata["data_volumes"]]
    new_volumes = [Volume(x) for x in global_contextdata.get("new_volumes", []) if not x["deleted_"]]

    if mode == "1":
        volumes = data_volumes + new_volumes
    elif mode == "2":
        # volumes = new_volumes
        new_vols: list[dict] = global_contextdata.get("new_vols") or []
        if (resp := validate_new_vols(handler, new_vols))["code"] >= 400:
            return resp
        volumes = [v for v in data_volumes if v.id not in {x["volume_id"] for x in new_vols}] + new_volumes
    else:  # mode == "3":
        volumes = data_volumes

    handler.add_log(f'Starting target disk attachment')
    if (resp := _attach_volumes(handler, opi, target_server, volumes))["code"] >= 400:
        handler.add_log(f'Target disk attachment failed: {resp["message"]}', level="error")
        return resp
    handler.add_log(f'All target disks have been attached')

    handler.add_log(f'[EXECUTION] Target VM disk attachment completed')
    return {"code": 200, "data": None}


def rollback_attach_volumes_to_target_server(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    handler.add_log(f'[ROLLBACK] Target VM disk attachment rollback (detach) started')
    opi: OpenStackProvider = global_contextcache["opi"]

    global_contextdata = header_txlog.contextdata or dict()

    target_server = Server(global_contextdata["target_server"])
    data_volumes = [Volume(x) for x in global_contextdata["data_volumes"]]
    new_volumes = [Volume(x) for x in global_contextdata.get("new_volumes", []) if not x["deleted_"]]

    volumes = data_volumes + new_volumes

    handler.add_log(f'Starting target disk detach')
    if (resp := _detach_volumes(handler, opi, target_server, volumes))["code"] >= 400:
        handler.add_log(f'Target disk detach failed: {resp["message"]}', level="error")
        return resp
    handler.add_log(f'All target disks have been detached')

    handler.add_log(f'[ROLLBACK] Target VM disk attachment rollback (detach) completed')
    return {"code": 200, "data": None}


def execute_create_new_volumes(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    handler.add_log(f'[EXECUTION] Target VM disk creation started')
    opi: OpenStackProvider = global_contextcache["opi"]
    # mode = global_contextcache["volumes_operation_mode"]
    target_volume_az = global_contextcache.get("target_volume_az")

    global_contextdata = header_txlog.contextdata or dict()
    mode = global_contextdata["volumes_operation_mode"]

    if mode == "3":
        handler.add_log(f'Ignoring mode {mode}; skipping operation')
        return {"code": 204, "data": None}

    # mode 1: [EXE] src.detach dt-volumes;
    #               create dt-snapshots;
    #               create new-volumes;
    #               tar.attach (dt-volumes + new-volumes);
    #         [RBK] tar.detach (dt-volumes + new-volumes);
    #               delete new-volumes;
    #               revert dt-snapshots;  // delete dt-snapshots;
    #               src.attach dt-volumes;
    # mode 2: [EXE] create new-volumes;
    #               tar.attach new-volumes;
    #         [RBK] tar.detach new-volumes;
    #               delete new-volumes;
    # mode 3: [EXE] src.detach dt-volumes;
    #               create dt-snapshots;
    #               tar.attach dt-volumes;
    #         [RBK] tar.detach dt-volumes;
    #               revert dt-snapshots;  // delete dt-snapshots;
    #               src.attach dt-volumes;

    handler.add_log(f'Starting new disk creation')

    # new_vols <- [{id: str, name: str, mountpoint: str}, ...]
    new_vols: list[dict] = global_contextdata.get("new_vols") or []
    if not new_vols:
        handler.add_log(f'New disk creation information not found; skipping operation')
        return {"code": 204, "data": None}
    if (resp := validate_new_vols(handler, new_vols))["code"] >= 400:
        return resp

    aggregating_mp2vols_map: dict[str, list[dict]] = dict()
    for vol in new_vols:
        if (mp := vol["mountpoint"]) not in aggregating_mp2vols_map:
            aggregating_mp2vols_map[mp] = []
        aggregating_mp2vols_map[mp].append(vol)

    ctx_new_volumes: list[dict] = global_contextdata.get("new_volumes", [])
    mountpoint2created_volume_map: dict[str, dict] = {x["mountpoint"]: x for x in ctx_new_volumes}

    data_volumes = [Volume(x) for x in global_contextdata["data_volumes"]]
    if not (largest_data_volume := sorted(
            data_volumes, key=(lambda x: x.size), reverse=True)[0] if data_volumes else None):
        handler.add_log(f'Maximum disk not found', level="error")
        return {"code": 404, "message": f'no largest data volume found'}

    for mp in aggregating_mp2vols_map:
        if not (this_aggregating_vols := aggregating_mp2vols_map[mp]):
            handler.add_log(f'[{mp}] Ignoring mount point without a disk')
            continue
        if mp in mountpoint2created_volume_map:
            handler.add_log(f'[{mp}] Ignoring mount point with an existing disk')
            continue

        aggregating_volume_az = target_volume_az or largest_data_volume.az
        aggregating_volume_type = largest_data_volume.volume_type
        aggregating_volume_name = None
        aggregating_volume_size = 0
        for this_aggregating_vol in this_aggregating_vols:
            aggregating_volume_name = this_aggregating_vol["new_volume_name"]
            aggregating_volume_size += int(this_aggregating_vol["disk_size"])

        if len(this_aggregating_vols) == 1:
            aggregating_vol = this_aggregating_vols[0]
            aggregating_volume_id = aggregating_vol["volume_id"]
            if (creation_resp := openstacksdk_service.create_volume(
                    opi, name=aggregating_volume_name,  # aggregating_volume.name,
                    az=aggregating_volume_az, volume_type=aggregating_volume_type, size=aggregating_volume_size,
                    description=f'[os-upgrade:{header_txlog.wsn}] created from "{aggregating_volume_id}"'
            ))["code"] >= 400:
                handler.add_log(
                    f'[{mp}] [Source disk {aggregating_volume_id}] '
                    f'Failed to create new disk: {creation_resp["message"]}',
                    level="error")
                handler.logger.print(f"failed to create new volume: {creation_resp}")
                return {"code": creation_resp["code"], "message": creation_resp["message"]}
            new_volume: Volume = creation_resp["data"]
            handler.add_log(f'[{mp}] [Source disk {aggregating_volume_id}] New disk "{new_volume.id}" created')
        else:
            if (creation_resp := openstacksdk_service.create_volume(
                    opi, name=aggregating_volume_name,
                    az=aggregating_volume_az, volume_type=aggregating_volume_type, size=aggregating_volume_size,
                    description=f'[os-upgrade:{header_txlog.wsn}] created from aggregation ' + (
                            ", ".join([f'"{x["volume_id"]}"' for x in this_aggregating_vols]))))["code"] >= 400:
                handler.add_log(
                    f'[{mp}] [Source disks {", ".join([x["volume_id"] for x in this_aggregating_vols])}] '
                    f'Failed to create new disk: {creation_resp["message"]}', level="error")
                handler.logger.print(f"failed to create new aggregated volume: {creation_resp}")
                return creation_resp
            new_volume: Volume = creation_resp["data"]
            handler.add_log(
                f'[{mp}] [Source disks {", ".join([x["volume_id"] for x in this_aggregating_vols])}] '
                f'New disk "{new_volume.id}" created')

        ctx_new_volumes.append({
            **new_volume.to_dict(),
            "mountpoint": mp, "volume_ids": [x["volume_id"] for x in this_aggregating_vols], "deleted_": False})

        # rewrite to contextdata
        u_resp = update_contextdata(header_txlog.id, updating_contextdata={"new_volumes": ctx_new_volumes})
        # u_resp = CRUDFactory.update(TaskTransactionLog, dict(
        #     id=header_txlog.id,
        #     contextdata={**global_contextdata, "new_volumes": ctx_new_volumes}), mode="core")
        handler.logger.print(
            f'failed to update new volumes to header txlog: {u_resp}') if u_resp["code"] >= 400 else ...
    handler.add_log(f'All new disks have been created')

    handler.add_log(f'[EXECUTION] Target VM disk creation completed')
    return {"code": 200, "data": None}


def rollback_create_new_volumes(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    handler.add_log(f'[ROLLBACK] Target VM disk creation rollback (deletion) started')
    opi: OpenStackProvider = global_contextcache["opi"]
    # mode = global_contextcache["volumes_operation_mode"]

    global_contextdata = header_txlog.contextdata or dict()
    mode = global_contextdata["volumes_operation_mode"]

    if mode == "3":
        handler.add_log(f'Ignoring mode {mode}, skipping operation')
        return {"code": 204, "data": None}

    delete_new_volumes = global_contextcache.get("delete_new_volumes_when_rollback", False)
    if not delete_new_volumes:
        handler.add_log(f'Option to keep the new disk enabled, skipping operation')
        return {"code": 200, "data": None}

    ctx_new_volumes: list[dict] = [x for x in global_contextdata.get("new_volumes", []) if not x["deleted_"]]

    handler.add_log(f'Starting deletion of new disks')

    for ctx_volume in ctx_new_volumes:
        if (resp := openstacksdk_service.delete_volume(opi, ctx_volume["id"], force=True))["code"] >= 400:
            handler.add_log(f'[{ctx_volume["id"]}] Failed to delete new disk', level="error")
            handler.logger.print(f'failed to delete new volume: {resp}')
            continue
        ctx_volume["deleted_"] = True
        handler.add_log(f'[{ctx_volume["id"]}] New disk deleted')

    # rewrite to contextdata
    u_resp = update_contextdata(header_txlog.id, updating_contextdata={"new_volumes": ctx_new_volumes})
    # u_resp = CRUDFactory.update(TaskTransactionLog, dict(
    #     id=header_txlog.id,
    #     contextdata={**global_contextdata, "new_volumes": ctx_new_volumes}), mode="core")
    handler.logger.print(f'failed to update new volumes to header txlog: {u_resp}') if u_resp["code"] >= 400 else ...
    handler.add_log(f'All new disks deleted')
    handler.add_log(f'[ROLLBACK] Target VM disk creation rollback (deletion) completed')
    return {"code": 200, "data": None}


def execute_create_volume_snapshots(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    handler.add_log(f'[EXECUTION] Source VM volume snapshot creation started')

    opi: OpenStackProvider = global_contextcache["opi"]
    # mode = global_contextcache["volumes_operation_mode"]

    global_contextdata = header_txlog.contextdata or dict()
    mode = global_contextdata["volumes_operation_mode"]
    ctx_source_server = dict(global_contextdata["source_server"])

    volumes = [Volume(x) for x in global_contextdata["data_volumes"]]

    if mode == "2":
        new_vols: list[dict] = global_contextdata.get("new_vols") or []
        if (resp := validate_new_vols(handler, new_vols))["code"] >= 400:
            return resp
        volumes = [v for v in volumes if v.id not in {x["volume_id"] for x in new_vols}]

    handler.add_log(f'Starting creation of source volume snapshots')

    ctx_snapshots: list[dict] = global_contextdata.get("snapshots", [])
    snapshot_records: list[dict] = []

    for volume in volumes:
        snapshot_name = f'{header_txlog.wsn}:{volume.id}'

        if opi.conn.block_storage.find_snapshot(snapshot_name):
            handler.add_log(f'[{snapshot_name}] Ignoring already-created volume snapshot')
            continue

        if (resp := openstacksdk_service.create_volume_snapshot(opi, volume.id, name=snapshot_name))["code"] >= 400:
            handler.add_log(f'[{snapshot_name}] Failed to create volume snapshot: {resp["message"]}', level="error")
            handler.logger.print(f"failed to create volume snapshot: {resp}")
            return resp
        snapshot = resp["data"]
        handler.add_log(f'[{snapshot_name}] volume snapshot created')

        ctx_snapshots.append(snapshot.to_dict())
        snapshot_records.append({
            "server": ctx_source_server, "snapshot": snapshot.to_dict(), "volume": volume.to_dict(),
            "project": dict(id=snapshot.location.project.id, name=snapshot.location.project.name),
            "source": "os_upgrade"})

        # rewrite to contextdata
        u_resp = update_contextdata(header_txlog.id, updating_contextdata={"snapshots": ctx_snapshots})
        # u_resp = CRUDFactory.update(TaskTransactionLog, dict(
        #     id=header_txlog.id, contextdata={**global_contextdata, "snapshots": ctx_snapshots}), mode="core")
        handler.logger.print(f'failed to update snapshots to header txlog: {u_resp}') if u_resp["code"] >= 400 else ...
    handler.add_log(f'All source volume snapshots created')

    handler.add_log(f'[EXECUTION] Source VM volume snapshot creation completed')
    return {"code": 200, "data": None}


def rollback_create_volume_snapshots(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    handler.add_log(f'[ROLLBACK] Source VM volume snapshot creation rollback (revert) started')
    opi: OpenStackProvider = global_contextcache["opi"]
    # mode = global_contextcache["volumes_operation_mode"]
    delete_volume_snapshots = global_contextcache.get("delete_volume_snapshots_when_rollback", False)

    global_contextdata = header_txlog.contextdata or dict()
    # mode = global_contextdata["volumes_operation_mode"]
    ctx_source_server = dict(global_contextdata["source_server"])

    handler.add_log(f'Starting restoration of source volume snapshots')
    ctx_snapshots: list[dict] = global_contextdata.get("snapshots", [])
    snapshot_records: list[dict] = []

    for ctx_snapshot in ctx_snapshots:
        if not (native_volume := opi.conn.get_volume(volume_id := ctx_snapshot["volume_id"])):
            handler.add_log(f'[{ctx_snapshot["name"]}] Disk not found', level="error")
            return {"code": 404, "message": f'no volume found with id "{volume_id}"'}
        if not opi.conn.get_volume_snapshot(snapshot_id := ctx_snapshot["id"]):
            handler.add_log(f'[{ctx_snapshot["name"]}] volume snapshot "{snapshot_id}" not found', level="error")
            return {"code": 404, "message": f'no volume snapshot found with id "{snapshot_id}"'}

        if native_volume.status != "available":
            handler.add_log(f'[{ctx_snapshot["name"]}] Ignoring unavailable disk (status: {native_volume.status})')
            handler.logger.print(f'skipped volume "{native_volume.id}" since it is in status "{native_volume.status}"')
            continue

        if (resp := openstacksdk_service.revert_volume_to_snapshot(opi, volume_id, snapshot_id))["code"] >= 400:
            handler.add_log(
                f'[{ctx_snapshot["name"]}] Failed to revert volume snapshot "{snapshot_id}": {resp["message"]}',
                level="error")
            return resp
        handler.add_log(f'[{ctx_snapshot["name"]}] volume snapshot reverted')

        if delete_volume_snapshots:
            try:
                opi.conn.delete_volume_snapshot(snapshot_id)
                handler.add_log(f'[{ctx_snapshot["name"]}] volume snapshot deleted')
                snapshot_records.append({"server": ctx_source_server, "snapshot_id": snapshot_id})
            except Exception as e:
                handler.add_log(
                    f'[{ctx_snapshot["name"]}] Failed to delete volume snapshot "{snapshot_id}": {e}')

    handler.add_log(f'All source volume snapshots reverted')

    handler.add_log(f'[ROLLBACK] Source VM volume snapshot creation rollback (revert) completed')
    return {"code": 200, "data": None}


def execute_detach_ports_from_source_server(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    handler.add_log(f'[EXECUTION] Source VM network port detachment started')
    opi: OpenStackProvider = global_contextcache["opi"]

    global_contextdata = header_txlog.contextdata or dict()

    source_server = Server(global_contextdata["source_server"])
    floating_ips = [FloatingIP(**x) for x in global_contextdata["floating_ips"]]
    node_ip = global_contextdata.get("node_ip")
    vip = global_contextdata.get("vip")

    ctx_ports: list[dict] = global_contextdata.get("ports", [])

    handler.add_log(f'Starting search for source network ports')
    detaching_ports = []
    for ctx_port in ctx_ports:
        if not (this_port := openstacksdk_service.find_port(opi, mac_address=ctx_port["mac_address"])):
            handler.add_log(f'[{ctx_port["id_"]}] Network port not found, creating it')
            if (resp := openstacksdk_service.create_port(
                    opi, name=ctx_port["name"], network_id=ctx_port["network_id"], fixed_ips=ctx_port["fixed_ips"],
                    mac_address=ctx_port["mac_address"], security_group_ids=ctx_port["security_group_ids"],
                    is_port_security_enabled=ctx_port["is_port_security_enabled"]))["code"] >= 400:
                handler.add_log(f'[{ctx_port["id_"]}] Failed to create network port: {resp["message"]}', level="error")
                handler.logger.print(f"failed to create new port: {resp}")
                return resp
            this_port: Port = resp["data"]
            handler.add_log(f'[{this_port.id}] Network port ({this_port.mac_address}) created')

            # rewrite to contextdata
            ctx_port["id_"] = this_port.id
            u_resp = update_contextdata(header_txlog.id, updating_contextdata={"ports": ctx_ports})
            # u_resp = CRUDFactory.update(TaskTransactionLog, dict(
            #     id=header_txlog.id, contextdata={**global_contextdata, "ports": ctx_ports}), mode="core")
            handler.logger.print(f'failed to update ports to header txlog: {u_resp}') if u_resp["code"] >= 400 else ...

        if this_port.device_id != source_server.id:
            handler.add_log(f'[{this_port.id}] Ignoring already-detached network port')
            continue
        detaching_ports.append(this_port)
    handler.add_log(f'All source network ports are ready')

    _update_vip(handler, opi, node_ip=node_ip, vip=vip, attach=False)

    handler.add_log(f'Starting detachment of source network ports')
    for port in detaching_ports:
        try:
            opi.nova.servers.interface_detach(source_server.id, port.id)
        except Exception as e:
            handler.add_log(f'[{port.id}] Failed to detach network port: {e}', level="error")
            handler.logger.print(f"failed to detach port: {e}")
            return {"code": 500, "message": str(e)}
        count = 0
        while count < (max_detaching_verify_times := 600):
            if not (this_port := opi.conn.network.find_port(port.id)) or this_port.device_id != source_server.id:
                break
            time.sleep(1)
            count += 1
        if count >= max_detaching_verify_times:
            handler.add_log(f'[{port.id}] Network port detachment timed out', level="error")
            return {"code": 504, "message": f'timeout to wait for detaching port "{port.id}"'}

        if opi.conn.network.find_port(port.id):
            handler.add_log(f'[{port.id}] Network port ({port.mac_address}) detached')
            continue

        handler.add_log(
            f'[{port.id}] Network port automatically removed after detachment,'
            f' creating a new network port ({port.mac_address})')
        if (resp := openstacksdk_service.create_port(
                opi, name=port.name, network_id=port.network_id, fixed_ips=port.fixed_ips,
                mac_address=port.mac_address, security_group_ids=port.security_group_ids,
                is_port_security_enabled=port.is_port_security_enabled))["code"] >= 400:
            handler.logger.print(f"failed to create new port: {resp}")
            handler.add_log(
                f'[{port.id}] Failed to create network port ({port.mac_address}): {resp["message"]}', level="error")
            return resp
        new_port: Port = resp["data"]
        handler.add_log(f'[{new_port.id}] Network port ({new_port.mac_address}) detached and recreated')

        # rewrite to contextdata
        if ctx_port := ([x for x in ctx_ports if x["id_"] == port.id] or [None])[0]:
            ctx_port["id_"] = new_port.id
            u_resp = update_contextdata(header_txlog.id, updating_contextdata={"ports": ctx_ports})
            # u_resp = CRUDFactory.update(TaskTransactionLog, dict(
            #     id=header_txlog.id, contextdata={**global_contextdata, "ports": ctx_ports}), mode="core")
            handler.logger.print(f'failed to update ports to header txlog: {u_resp}') if u_resp["code"] >= 400 else ...

    for fip in floating_ips:
        try:
            opi.conn.network.update_ip(fip.id, port_id=fip.port_id)
        except Exception as e:
            handler.add_log(f'[{fip.id}] Floating IP reattach confirmation warning: {e}', level="error")
            handler.logger.print(f'warning -> failed to attach floating ip "{fip.id}": {e}')
            # return {"code": 500, "message": str(e)}

    handler.add_log(f'All source network ports detached')

    handler.add_log(f'[EXECUTION] Source VM network port detachment completed')
    return {"code": 200, "data": None}


def rollback_detach_ports_from_source_server(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    handler.add_log(f'[ROLLBACK] Source VM network port detachment rollback (attachment) started')
    opi: OpenStackProvider = global_contextcache["opi"]

    global_contextdata = header_txlog.contextdata or dict()

    source_server = Server(global_contextdata["source_server"])
    floating_ips = [FloatingIP(**x) for x in global_contextdata["floating_ips"]]
    node_ip = global_contextdata.get("node_ip")
    vip = global_contextdata.get("vip")

    ctx_ports: list[dict] = global_contextdata.get("ports", [])

    handler.add_log(f'Starting attachment of source network ports')
    if (resp := _attach_ports(
            handler, opi, source_server,
            [Port(**({**x, "id": x["id_"]})) for x in ctx_ports], floating_ips))["code"] >= 400:
        handler.add_log(f'Failed to attach source network port: {resp["message"]}', level="error")
        return resp
    handler.add_log(f'All source network ports attached')

    _update_vip(handler, opi, node_ip=node_ip, vip=vip, attach=True)

    handler.add_log(f'Restarting source VM')
    if (reboot_resp := openstacksdk_service.reboot_server(opi, source_server.id))["code"] >= 400:
        handler.add_log(f'Failed to restart source VM: {reboot_resp["message"]}', level="error")
        return {"code": reboot_resp["code"], "message": reboot_resp["message"]}
    handler.add_log(f'Source VM restarted')

    _ping_and_reboot(handler, header_txlog, global_contextcache, opi, source_server, node_ip)

    handler.add_log(f'[ROLLBACK] Source VM network port detachment rollback (attachment) completed')
    return {"code": 200, "data": None}


def execute_attach_ports_to_target_server(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    handler.add_log(f'[EXECUTION] Target VM network port attachment started')
    opi: OpenStackProvider = global_contextcache["opi"]

    global_contextdata = header_txlog.contextdata or dict()

    floating_ips = [FloatingIP(**x) for x in global_contextdata["floating_ips"]]
    node_ip = global_contextdata.get("node_ip")
    vip = global_contextdata.get("vip")

    ctx_ports: list[dict] = global_contextdata.get("ports", [])

    if not global_contextdata.get("target_server") and ctx_ports:
        handler.add_log(f'Searching for missing target VM ...')
        try:
            this_port = opi.conn.get_port(ctx_ports[0]["id_"])
            if this_port.device_id:
                potential_target_server = opi.find_server(this_port.device_id)
                potential_target_os_volumes: list[Volume] = []
                for this_attached_volume in potential_target_server.attached_volumes:
                    if not (this_volume := opi.get_volume(vol_id := this_attached_volume.get("id"))):
                        handler.add_log(f'Target disk "{vol_id}" not found', level="error")
                        return {"code": 404, "message": f'no target volume "{vol_id}" found'}
                    if not this_volume.is_bootable:
                        continue
                    potential_target_os_volumes.append(this_volume)
                ctx_potential_target_server = {**potential_target_server.to_dict(), "deleted_": False}
                ctx_potential_target_os_volumes = [x.to_dict() for x in potential_target_os_volumes]
                # rewrite to contextdata
                u_resp = update_contextdata(header_txlog.id, updating_contextdata={
                    "target_server": ctx_potential_target_server,
                    "new_os_volumes": ctx_potential_target_os_volumes})
                handler.logger.print(
                    f'failed to update potential target server to header txlog: {u_resp}'
                ) if u_resp["code"] >= 400 else ...
                global_contextdata["target_server"] = ctx_potential_target_server
                global_contextdata["new_os_volumes"] = ctx_potential_target_os_volumes
                handler.add_log(f'Found target VM "{potential_target_server.id}"')
        except Exception as e:
            handler.add_log(f'Failed to find missing target VM: {e}\n{traceback.format_exc()}', level="error")
        handler.add_log(f'Target VM search completed')

    target_server = Server(global_contextdata["target_server"])

    handler.add_log(f'Starting attachment of target network ports')
    if (resp := _attach_ports(
            handler, opi, target_server,
            [Port(**({**x, "id": x["id_"]})) for x in ctx_ports], floating_ips))["code"] >= 400:
        handler.add_log(f'Failed to attach target network port: {resp["message"]}', level="error")
        return resp
    handler.add_log(f'All target network ports attached')

    _update_vip(handler, opi, node_ip=node_ip, vip=vip, attach=True)

    handler.add_log(f'[EXECUTION] Target VM network port attachment completed')
    return {"code": 200, "data": None}


def rollback_attach_ports_to_target_server(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    handler.add_log(f'[ROLLBACK] Target VM network port attachment rollback (detachment) started')
    opi: OpenStackProvider = global_contextcache["opi"]

    global_contextdata = header_txlog.contextdata or dict()

    target_server = Server(global_contextdata["target_server"])
    floating_ips = [FloatingIP(**x) for x in global_contextdata["floating_ips"]]
    node_ip = global_contextdata.get("node_ip")
    vip = global_contextdata.get("vip")

    ctx_ports: list[dict] = global_contextdata.get("ports", [])

    _update_vip(handler, opi, node_ip=node_ip, vip=vip, attach=False)

    handler.add_log(f'Starting detachment of target network ports')
    if (resp := _detach_ports(
            handler, opi, target_server,
            [Port(**({**x, "id": x["id_"]})) for x in ctx_ports], floating_ips))["code"] >= 400:
        handler.add_log(f'Failed to detach target network port: {resp["message"]}', level="error")
        return resp
    handler.add_log(f'All target network ports detached')

    handler.add_log(f'[ROLLBACK] Target VM network port attachment rollback (detachment) completed')
    return {"code": 200, "data": None}


def execute_create_target_server(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    handler.add_log(f'[EXECUTION] Target VM creation started')
    opi: OpenStackProvider = global_contextcache["opi"]
    target_hostnames: list[str] = global_contextcache.get("target_hostnames") or []
    target_server_az = global_contextcache.get("target_server_az")
    target_volume_az = global_contextcache.get("target_volume_az")
    target_max_usage: float = global_contextcache.get("target_max_usage", .9)
    target_os_volume_size = global_contextcache.get("target_os_volume_size", 100) or 100
    target_os_volume_type = global_contextcache.get("target_os_volume_type")
    create_target_server_from_volume = global_contextcache.get("create_target_server_from_volume", True)
    delete_failed_target_server = global_contextcache.get("delete_failed_target_server", False)
    delete_failed_target_os_volume = global_contextcache.get("delete_failed_target_os_volume", False)
    try_to_use_existed_target_os_volume = global_contextcache.get("try_to_use_existed_target_os_volume", False)

    global_contextdata = header_txlog.contextdata or dict()

    if "target_server" in global_contextdata and opi.find_server(dict(global_contextdata["target_server"])["id"]):
        handler.add_log(f'Target VM already exists, skipping operation')
        return {"code": 204, "data": None}

    source_server = Server(global_contextdata["source_server"])
    source_os_volume: Volume | None = (
        sorted([Volume(x) for x in global_contextdata["os_volumes"]], key=(lambda x: x.size)) or [None])[-1]
    ctx_image = global_contextdata["target_image"]
    ctx_ports: list[dict] = global_contextdata.get("ports", [])
    ctx_flavor = global_contextdata["source_flavor"]

    target_server_az = target_server_az or source_server.az

    target_os_volume: Volume | None = None
    if create_target_server_from_volume:
        if not source_os_volume:
            handler.add_log(f'System disk for source VM "{source_server.id}" not found', level="error")
            return {"code": 404, "message": f'no os-volume found in server "{source_server.id}"'}

        if try_to_use_existed_target_os_volume and (
                target_os_volume_id := global_contextdata.get("target_os_volume", dict()).get("id")):
            target_os_volume = opi.get_volume(target_os_volume_id)

        if not target_os_volume:
            target_os_volume_type = target_os_volume_type or source_os_volume.volume_type
            target_os_volume_az = target_volume_az or source_os_volume.az
            if (osv_creation_resp := _create_target_os_volume(
                    handler, header_txlog, global_contextcache,
                    opi=opi, source_os_volume=source_os_volume,
                    target_os_volume_size=target_os_volume_size,
                    target_os_volume_type=target_os_volume_type,
                    target_os_volume_az=target_os_volume_az,
                    image_id=str(ctx_image["id"]),
                    delete_failed_target_os_volume=delete_failed_target_os_volume, retries=2))["code"] >= 400:
                return {"code": osv_creation_resp["code"], "message": osv_creation_resp["message"]}
            target_os_volume: Volume = osv_creation_resp["data"]

    if not target_hostnames:
        if (resp := _allocate(
                handler, header_txlog, opi, source_server,
                target_max_usage=target_max_usage, target_az=target_server_az))["code"] >= 400:
            return {"code": resp["code"], "message": str(resp["message"])}
        target_hypervisors: list[Hypervisor] = resp["data"]
    else:
        target_hypervisors = [h for h in opi.list_hypervisors() if h.name in target_hostnames]

    if not target_hypervisors:
        handler.add_log(f'No available target host found, exiting', level="error")
        return {"code": 404, "message": "no target hypervisor found or no target hostname input"}

    target_hypervisors: list[Hypervisor] = list({h.name: h for h in target_hypervisors[:3]}.values())

    creation_resp: openstacksdk_service.RespWithServer = {
        "code": 520, "message": "No available target host found", "data": None}
    for i in range(len(target_hypervisors)):
        target_hostname = target_hypervisors[i].name
        handler.add_log(f'Creating target VM on host {target_hostname} (AZ: {target_server_az})')

        if create_target_server_from_volume and target_os_volume:
            creation_resp = openstacksdk_service.create_server(
                opi,
                name=source_server.name or global_contextdata.get("asset_server_name", "") or "", az=target_server_az,
                flavor_id=str(ctx_flavor["id"]),
                networks=[{"port": ctx_port["id_"]} for ctx_port in ctx_ports],
                block_device_mapping_v2=[{
                    "source_type": "volume", "uuid": target_os_volume.id,
                    "boot_index": "0", "destination_type": "volume", "delete_on_termination": True}],
                scheduler_hints={"hypervisor_hostname": target_hostname})
        else:
            creation_resp = openstacksdk_service.create_server(
                opi,
                name=source_server.name or global_contextdata.get("asset_server_name", "") or "", az=target_server_az,
                flavor_id=str(ctx_flavor["id"]),
                networks=[{"port": ctx_port["id_"]} for ctx_port in ctx_ports],
                block_device_mapping_v2=[{
                    "source_type": "image", "uuid": ctx_image["id"],
                    "volume_size": target_os_volume_size,
                    "boot_index": "0", "destination_type": "volume", "delete_on_termination": True}],
                scheduler_hints={"hypervisor_hostname": target_hostname})

        if creation_resp["code"] < 400:
            break
        handler.add_log(f'Failed to create target VM: {creation_resp["message"]}', level="error")
        if failed_target_server := creation_resp["data"]:
            handler.add_log(f'Detailed failure reason: {failed_target_server.rawdata.get("fault") or "null"}')
            if i < len(target_hypervisors) - 1 or delete_failed_target_server:
                if (deletion_resp := openstacksdk_service.delete_server(
                        opi, failed_target_server.id, force=True))["code"] >= 400:
                    handler.add_log(f'Failed to delete target VM "{failed_target_server.id}"', level="error")
                    handler.logger.print(
                        f'* failed to delete new server "{failed_target_server.id}": {deletion_resp["message"]}')
                    # return {"code": creation_resp["code"], "message": creation_resp["message"]}
                else:
                    handler.add_log(f'Failed target VM "{failed_target_server.id}" deleted')
                    handler.logger.print(f'* deleted new server "{failed_target_server.id}" successfully')
            # if not fault.startswith("No valid host was found."):
            #     break

    if creation_resp["code"] >= 400 or not (target_server := creation_resp["data"]):
        handler.add_log(f'Target VM creation failed, exiting', level="error")
        return {"code": creation_resp["code"], "message": creation_resp["message"]}
    handler.add_log(f'Target VM "{target_server.id}" created')

    target_os_volumes: list[Volume] = []
    for attached_volume in target_server.attached_volumes:
        if not (volume := opi.get_volume(vol_id := attached_volume.get("id"))):
            handler.add_log(f'Target disk "{vol_id}" not found', level="error")
            return {"code": 404, "message": f'no target volume "{vol_id}" found'}
        if not volume.is_bootable:
            continue
        target_os_volumes.append(volume)

    # rewrite to contextdata
    u_resp = update_contextdata(header_txlog.id, updating_contextdata={
        "target_server": {**target_server.to_dict(), "deleted_": False},
        "new_os_volumes": [x.to_dict() for x in target_os_volumes]})
    # u_resp = CRUDFactory.update(TaskTransactionLog, dict(
    #     id=header_txlog.id,
    #     contextdata={**global_contextdata, "target_server": target_server.to_dict()}), mode="core")
    handler.logger.print(f'failed to update target server to header txlog: {u_resp}') if u_resp["code"] >= 400 else ...

    handler.add_log(f'[EXECUTION] Target VM creation completed')
    return {"code": 200, "data": None}


def rollback_create_target_server(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict) -> dict:
    handler.add_log(f'[ROLLBACK] Target VM creation rollback (deletion) started')
    opi: OpenStackProvider = global_contextcache["opi"]
    delete_target_server = global_contextcache.get("delete_target_server_when_rollback", False)

    global_contextdata = header_txlog.contextdata or dict()

    if "target_server" not in global_contextdata:
        handler.add_log(f'Target VM creation information not found, skipping operation')
        _delete_target_os_volume(handler, header_txlog, global_contextcache)
        return {"code": 204, "data": None}
    if global_contextdata["target_server"].get("deleted_", False):
        handler.add_log(f'Target VM already deleted, skipping operation')
        _delete_target_os_volume(handler, header_txlog, global_contextcache)
        return {"code": 204, "data": None}

    target_server = Server(global_contextdata["target_server"])

    if not opi.find_server(target_server.id):  # target server must be hard deleted
        handler.add_log(f'Target VM "{target_server.id}" not found, skipping operation')
        # rewrite to contextdata
        u_resp = update_contextdata(header_txlog.id, updating_contextdata={
            "target_server": {**target_server.to_dict(), "deleted_": True}})
        handler.logger.print(
            f'failed to update target server to header txlog: {u_resp}') if u_resp["code"] >= 400 else ...
        _delete_target_os_volume(handler, header_txlog, global_contextcache)
        return {"code": 204, "data": None}

    handler.add_log(f'Shutting down target VM')
    if (resp := openstacksdk_service.stop_server(opi, target_server.id))["code"] >= 400:
        handler.add_log(f'Failed to shut down target VM: {resp["message"]}', level="error")
        return {"code": resp["code"], "message": resp["message"]}
    handler.add_log(f'Target VM shut down')
    target_server: Server = resp["data"]

    if delete_target_server:
        if (deletion_resp := openstacksdk_service.delete_server(opi, target_server.id, force=True))["code"] >= 400:
            handler.add_log(f'Failed to delete target VM: {deletion_resp["message"]}')
            handler.logger.print(
                f'failed to delete target server: [{deletion_resp["code"]}] {deletion_resp["message"]}')
        else:
            handler.add_log(f'Target VM deleted')

        _delete_target_os_volume(handler, header_txlog, global_contextcache)

    # rewrite to contextdata
    u_resp = update_contextdata(header_txlog.id, updating_contextdata={
        "target_server": {**target_server.to_dict(), "deleted_": True}})
    handler.logger.print(f'failed to update target server to header txlog: {u_resp}') if u_resp["code"] >= 400 else ...

    handler.add_log(f'[ROLLBACK] Target VM creation rollback (deletion) completed')
    return {"code": 200, "data": None}


def _attach_volumes(handler: SyncHandler, opi: OpenStackProvider, server: Server, volumes: list[Volume]):
    for volume in volumes:
        if not (this_volume := opi.conn.block_storage.get_volume(volume.id)):
            handler.add_log(f'[{volume.id}] Disk not found', level="error")
            return {"code": 404, "message": f'no volume found with id "{volume.id}"'}
        this_volume = Volume(this_volume.to_dict())

        if any([attachment.volume_id == this_volume.id and attachment.server_id == server.id
                for attachment in (this_volume.attachments or [])]):
            handler.add_log(f'[{volume.id}] Ignoring already-attached disk', level="error")
            continue

        device = ([x.device for x in volume.attachments if x.server_id == server.id] or [None])[0]
        if (resp := openstacksdk_service.attach_volume(
                opi, server.id, volume.id, device=device, max_verify_times=600))["code"] >= 400:
            handler.add_log(f'[{volume.id}] Failed to attach disk: {resp["message"]}', level="error")
            handler.logger.print(f"failed to attach volume: {resp}")
            return resp
        handler.add_log(f'[{volume.id}] Disk attached')

    return {"code": 200, "data": None}


def _detach_volumes(handler: SyncHandler, opi: OpenStackProvider, server: Server, volumes: list[Volume]):
    for volume in volumes:
        if not (this_volume := opi.get_volume(volume.id)):
            handler.add_log(f'[{volume.id}] Disk not found', level="error")
            return {"code": 404, "message": f'no volume found with id "{volume.id}"'}

        if not any([attachment.volume_id == this_volume.id and attachment.server_id == server.id
                    for attachment in (this_volume.attachments or [])]):
            handler.add_log(f'[{volume.id}] Ignoring already-detached disk')
            continue

        if (resp := openstacksdk_service.detach_volume(opi, server.id, volume.id))["code"] >= 400:
            handler.add_log(f'[{volume.id}] Failed to detach disk: {resp["message"]}', level="error")
            handler.logger.print(f"failed to detach volume: {resp}")
            return resp
        handler.add_log(f'[{volume.id}] Disk detached')

    return {"code": 200, "data": None}


def _detach_ports(
        handler: SyncHandler, opi: OpenStackProvider, server: Server,
        ports: list[Port], floating_ips: list[FloatingIP]):
    detaching_ports = []
    for port in ports:
        if not (this_port := openstacksdk_service.find_port(opi, mac_address=port.mac_address)):
            handler.add_log(f'[{this_port.id}] Network port not found')
            continue
        if this_port.device_id != server.id:
            handler.add_log(f'[{this_port.id}] Ignoring already-detached network port')
            continue
        detaching_ports.append(this_port)

    for port in detaching_ports:
        if (resp := openstacksdk_service.detach_port(opi, server.id, port.id))["code"] >= 400:
            handler.add_log(f'[{port.id}] Failed to detach network port: {resp["message"]}', level="error")
            return resp
        handler.add_log(f'[{port.id}] Network port detached')

    for fip in floating_ips:
        try:
            opi.conn.network.update_ip(fip.id, port_id=fip.port_id)
        except Exception as e:
            handler.add_log(f'[{fip.id}] Floating IP reattach confirmation warning: {e}', level="error")
            handler.logger.print(f'warning -> failed to attach floating ip "{fip.id}": {e}')
            # return {"code": 500, "message": str(e)}

    return {"code": 200, "data": None}


def _attach_ports(
        handler: SyncHandler, opi: OpenStackProvider, server: Server,
        ports: list[Port], floating_ips: list[FloatingIP]):
    for fip in floating_ips:
        try:
            opi.conn.network.update_ip(fip.id, port_id=fip.port_id)
        except Exception as e:
            handler.add_log(f'[{fip.id}] Floating IP reattach confirmation warning: {e}', level="error")
            handler.logger.print(f'warning -> failed to attach floating ip "{fip.id}": {e}')

    for port in ports:
        if not (this_port := opi.conn.get_port(port.id)):
            handler.add_log(f'[{port.id}] Network port not found', level="error")
            return {"code": 404, "message": f'no port found with id "{port.id}"'}

        if this_port.device_id == server.id:
            handler.add_log(f'[{this_port.id}] Ignoring already-attached network port')
            continue

        if (resp := openstacksdk_service.attach_port(opi, server.id, this_port.id))["code"] >= 400:
            handler.add_log(f'[{port.id}] Failed to attach network port: {resp["message"]}', level="error")
            return resp
        handler.add_log(f'[{port.id}] Network port attached')

    return {"code": 200, "data": None}


def _update_vip(
        handler: SyncHandler, opi: OpenStackProvider, node_ip: str, vip: str | None, attach: bool = True):
    if not node_ip:
        return {"code": 400, "message": "no available `node_ip` found"}
    if not vip:
        return {"code": 204, "message": "no vip and return", "data": None}

    target_port = openstacksdk_service.find_port(opi, fixed_ip_addresses=node_ip)
    if not target_port:
        handler.add_log(f'Network port for fixed IP "{node_ip}" not found')
        return {"code": 404, "message": f'no port found with fixed ip "{node_ip}"'}

    try:
        opi.conn.network.update_port(
            target_port.id, allowed_address_pairs=[{"ip_address": vip}] if attach else [])
    except Exception as e:
        handler.add_log(f'[{vip}] Floating IP update confirmation warning: {e}', level="error")
        handler.logger.print(f'error -> failed to {"attach" if attach else "detach"} vip "{vip}": {e}')
        return {"code": 500, "message": str(e)}

    return {"code": 200, "data": None}


def validate_new_vols(handler: SyncHandler, new_vols: list[dict]) -> dict:
    if not isinstance(new_vols, list):
        handler.add_log(
            f'New disk creation information is invalid: `new_vols` must be a list of dictionaries', level="error")
        return {"code": 400, "message": f'`new_vols` must be a list of dictionary'}

    for i in range(len(new_vols)):
        if not isinstance(vol := new_vols[i], dict):
            handler.add_log(
                f'New disk creation information is invalid: `new_vols[{i}]` must be a dictionary', level="error")
            return {"code": 400, "message": f'element of `new_vols[{i}]` must be dictionary'}

        if not vol.get("volume_id"):
            handler.add_log(
                f'Warning in new disk creation information: `new_vols[{i}]` has an empty "volume_id" field; '
                f'the disk may not be attached to the target VM successfully',
                level="error")
            return {"code": 302, "message": f'volume_id of `new_vols[{i}]` is empty or null', "data": None}

        if not vol.get("new_volume_name"):
            handler.add_log(
                f'New disk creation information is invalid: `new_vols[{i}]` has an empty "new_volume_name" field',
                level="error")
            return {"code": 400, "message": f'new_volume_name of `new_vols[{i}]` is empty or null'}

        if not vol.get("mountpoint"):
            handler.add_log(
                f'New disk creation information is invalid: `new_vols[{i}]` has an empty "mountpoint" field',
                level="error")
            return {"code": 400, "message": f'mountpoint of `new_vols[{i}]` is empty or null'}

        disk_size = vol.get("disk_size")
        try:
            disk_size = int(disk_size)
        except Exception as e:
            handler.add_log(
                f'New disk creation information is invalid: cannot convert "disk_size" {disk_size} to an integer: {e}',
                level="error")
            return {"code": 400, "message": f'disk_size of `new_vols[{i}]` is empty or not an integer'}
        if disk_size <= 0:
            handler.add_log(
                f'New disk creation information is invalid: "disk_size" value {disk_size} must be a positive integer',
                level="error")
            return {"code": 400, "message": f'disk_size of `new_vols[{i}]` is not a positive integer'}

    return {"code": 200, "data": None}


def _allocate(
        handler: SyncHandler, header_txlog: TaskTransactionLog,
        opi: OpenStackProvider, source_server: Server, target_max_usage: float = .9, target_az: str = None,
) -> dict[str, int | str | list[Hypervisor]]:
    handler.logger.print("LoadHypervisorsWithUsages -> ST")
    target_az = target_az or source_server.az
    handler.add_log(
        f'Looking for a target host on platform {source_server.platform_name} (AZ: {target_az}) ...')

    try:
        hypervisors = opi.list_hypervisors()
    except Exception as e:
        handler.logger.print(f'warning -> failed to list hypervisors with opi ({e}), turn to use admin opi')
        opi = typing.cast(OpenStackProvider, provider_factory.create_connected(
            opi.platform_name, provider_type=CloudPlatform.Type.OPENSTACK
        ))
        hypervisors = opi.list_hypervisors()

    hypervisors_with_usages = inspect_servers_or_hypervisors(opi, hypervisors, targets=("usage",))
    handler.logger.print(f'LoadHypervisorsWithUsages -> ND: {len(hypervisors_with_usages)} total')

    hypervisors = [
        h for h in hypervisors_with_usages
        if (h.platform_name, h.az) == (source_server.platform_name, target_az)]
    htable = {x.name: {
        "name": x.name, "ip": x.ip, "az": x.az, "mem": x.usage_info.mem_usage, "cpu": x.usage_info.cpu_usage,
        "status": x.status, "state": x.state
    } for x in hypervisors}

    hypervisors = [h for h in hypervisors if h.state == "up" and h.status == "enabled"]
    htable = printutils.add_tag(htable, [x.name for x in hypervisors], "_up&enabled")

    if all([h.usage_info.mem_total >= sys.maxsize for h in hypervisors]):
        target_hypervisors = sorted(hypervisors, key=(lambda h: h.running_vms or 0))
    else:
        # // Exclude hosts with unreachable Salt minions
        # hypervisors = [h for h in hypervisors if h.usage_info.mem_total < sys.maxsize]
        htable = printutils.add_tag(htable, [x.name for x in hypervisors], "_salt")

        target_hypervisors = sorted(hypervisors, key=(lambda h: h.usage_info.mem_usage))
        # // Target host memory utilization must not exceed 90%
        target_hypervisors = [h for h in target_hypervisors if h.usage_info.mem_usage < target_max_usage]

    htable = printutils.add_tag(htable, [x.name for x in target_hypervisors], "_tar")

    blacklist = {x.host_ip for x in MigrationBlacklistService.get_migration_blacklist(source_server.platform_name)}
    target_hypervisors = [h for h in target_hypervisors if h.ip not in blacklist]
    htable = printutils.add_tag(htable, [x.name for x in target_hypervisors], "_ftr")

    handler.logger.print(
        f"Hypervisors (Up:{len(hypervisors)} / Targets:{len(target_hypervisors)}):")
    handler.logger.print("\n" + printutils.tabulate(
        sorted(list(htable.values()), key=(lambda x: x["mem"]), reverse=True)))
    return {"code": 200, "data": target_hypervisors}


def _ping_and_reboot(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict,
        opi: OpenStackProvider, server: Server, node_ip: str,
        ping_interval: int = 60, ping_retries: int = 2
):
    # 18min = ping_retries:3 * ((ping:300s = max_retries:30 * (timeout:9s + interval:1s)) + ping_interval:60s);
    # 22min = ping_retries:2 * ((ping:600s = max_retries:60 * (timeout:9s + interval:1s)) + ping_interval:60s);
    try:
        count = 0
        while count < ping_retries:
            ping_resp = iputils.ping(node_ip, max_retries=60)
            handler.logger.print(f'Ping -> {ping_resp}')

            if ping_resp["code"] < 400:
                return {"code": 200, "data": None}

            if (this_reboot_resp := openstacksdk_service.reboot_server(opi, server.id))["code"] >= 400:
                handler.add_log(f'[{count + 1}] Failed to reboot VM: {this_reboot_resp["message"]}', level="error")
                handler.logger.print(f'failed to reboot server when pinging {node_ip}: {this_reboot_resp}')
                return {"code": this_reboot_resp["code"], "message": this_reboot_resp["message"]}

            time.sleep(ping_interval)
            count += 1
        handler.add_log(f'Address {node_ip} is still unreachable via ping after 3 reboot attempts', level="error")
        handler.logger.print(f'out of max retries to ping {node_ip} with rebooting')
        return {"code": 504, "message": f'out of max retries to ping {node_ip} with rebooting'}

    except Exception as e:
        handler.logger.print(f'failed to ping {node_ip} with rebooting: {e}')
        return {"code": 500, "message": f'failed to ping {node_ip} with rebooting: {e}'}


def _create_target_os_volume(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict,
        opi: OpenStackProvider, source_os_volume: Volume,
        target_os_volume_size: int, target_os_volume_type: str, target_os_volume_az: str, image_id: str,
        delete_failed_target_os_volume: bool = False, retries: int = 2
) -> dict[str, int | str | Volume | None]:
    creation_resp: dict[str, int | str | Volume | None] = {
        "code": 520, "message": f'no target os-volume was tried to be created', "data": None}
    ctx_failed_target_os_volumes: list[dict] = []
    for i in range(retries + 1):
        handler.add_log(
            f'[{i + 1}] Creating target system disk '
            f'({source_os_volume.volume_type} => {target_os_volume_type}, AZ: {target_os_volume_az}) ...')

        if (creation_resp := openstacksdk_service.create_volume(
                opi, name=source_os_volume.name, az=target_os_volume_az, volume_type=target_os_volume_type,
                description=f'[os-upgrade:{header_txlog.wsn}] created from os-volume "{source_os_volume.id}"',
                size=target_os_volume_size, image_id=image_id,
                return_when_error=True, max_verify_times=3600
        ))["code"] < 400:
            break

        if failed_os_volume := creation_resp.get("data"):
            handler.add_log(
                f'Failed to create target system disk "{failed_os_volume.id}" '
                f'(Disk status: {failed_os_volume.status}, disk type: {failed_os_volume.volume_type})', level="error")
            deleted = False
            if i < retries or delete_failed_target_os_volume:
                if (deletion_resp := openstacksdk_service.delete_volume(
                        opi, failed_os_volume.id, force=True))["code"] >= 400:
                    handler.add_log(f'Failed to delete target system disk "{failed_os_volume.id}"', level="error")
                    handler.logger.print(f'* failed to delete new os-volume "{failed_os_volume.id}": {deletion_resp}')
                else:
                    handler.add_log(f'Failed target system disk "{failed_os_volume.id}" deleted')
                    handler.logger.print(f'* deleted new os-volume "{failed_os_volume.id}" successfully')
                    deleted = True
            ctx_failed_target_os_volumes.append({**failed_os_volume.to_dict(), "deleted_": deleted})
        else:
            handler.add_log(f'Failed to create target system disk ({creation_resp["message"]})', level="error")
    try:
        # rewrite to contextdata
        u_resp = update_contextdata(header_txlog.id, updating_contextdata={
            "failed_target_os_volumes": ctx_failed_target_os_volumes})
        handler.logger.print(
            f'failed to update failed target os volumes to header txlog: {u_resp}') if u_resp["code"] >= 400 else ...
    except Exception as e:
        handler.logger.print(f'failed to update failed target os volumes to header txlog: {e}')

    if creation_resp["code"] >= 400 or not (target_os_volume := creation_resp.get("data")):
        handler.add_log(f'Failed to create target system disk ({creation_resp["message"]}), exiting', level="error")
        return {"code": creation_resp["code"], "message": str(creation_resp["message"])}
    handler.add_log(f'Target system disk "{target_os_volume.id}" (disk type: {target_os_volume.volume_type}) created')

    # rewrite to contextdata
    u_resp = update_contextdata(header_txlog.id, updating_contextdata={
        "target_os_volume": {**target_os_volume.to_dict(), "deleted_": False}})
    handler.logger.print(
        f'failed to update target os volume to header txlog: {u_resp}') if u_resp["code"] >= 400 else ...

    if not (set_bootable := target_os_volume.is_bootable):
        try:
            opi.conn.block_storage.set_volume_bootable_status(target_os_volume.id, True)
        except Exception as e:
            handler.add_log(f'Failed to configure target system disk (tenant): {e}', level="error")
            handler.logger.print(f'failed to reset volume "{target_os_volume.id}" to bootable (U):\n'
                                 f'{traceback.format_exc()}')
        set_bootable = (target_os_volume := opi.get_volume(target_os_volume.id)) and target_os_volume.is_bootable
        handler.logger.print(f"set-bootable (U): {target_os_volume.is_bootable}")
    if not set_bootable:
        try:
            admin_opi = typing.cast(OpenStackProvider, provider_factory.create_connected(
                opi.platform_name, provider_type=CloudPlatform.Type.OPENSTACK
            ))
            admin_opi.conn.block_storage.set_volume_bootable_status(target_os_volume.id, True)
        except Exception as e:
            handler.add_log(f'Failed to configure target system disk (admin): {e}', level="error")
            handler.logger.print(
                f'failed to reset volume "{target_os_volume.id}" to bootable (A):\n{traceback.format_exc()}')
        handler.logger.print(f"set-bootable (A): {target_os_volume.is_bootable}")
    handler.logger.print(f"bootable: {target_os_volume.is_bootable}")
    return {"code": 200, "data": target_os_volume}


def _delete_target_os_volume(
        handler: SyncHandler, header_txlog: TaskTransactionLog, global_contextcache: dict):
    opi: OpenStackProvider = global_contextcache["opi"]

    global_contextdata = header_txlog.contextdata or dict()

    if "target_os_volume" not in global_contextdata or not (
            target_os_volume_id := (global_contextdata["target_os_volume"] or dict()).get("id")):
        handler.add_log(f'Target system disk creation information not found, skipping operation')
        return {"code": 204, "data": None}

    if not (target_os_volume := opi.get_volume(target_os_volume_id)):
        handler.add_log(f'Target system disk already deleted, skipping operation')
        return {"code": 204, "data": None}
    if target_os_volume.status == "in-use":
        handler.add_log(f'Target system disk is in use, skipping operation')
        return {"code": 204, "data": None}

    if (deletion_resp := openstacksdk_service.delete_volume(
            opi, target_os_volume_id, force=True))["code"] >= 400:
        handler.add_log(f'Target system disk deletion warning: {deletion_resp["message"]}')
        handler.logger.print(f'failed to delete target server: [{deletion_resp["code"]}] {deletion_resp["message"]}')
    else:
        handler.add_log(f'Target system disk deleted')
    # rewrite to contextdata
    u_resp = update_contextdata(header_txlog.id, updating_contextdata={
        "target_os_volume": {**global_contextdata["target_os_volume"], "deleted_": True}})
    handler.logger.print(
        f'failed to update target os volume to header txlog: {u_resp}') if u_resp["code"] >= 400 else ...

    return {"code": 200, "data": None}
