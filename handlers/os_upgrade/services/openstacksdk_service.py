from openstack.network.v2.port import Port
import openstack.exceptions
import typing
import time
import re

from modules.cloud.providers import provider_factory
from modules.cloud.providers.openstack.provider import OpenStackProvider
from modules.cloud.providers.openstack.converter import OpenStackConverter
from modules.cloud.providers.openstack.resource import Server, Volume
from orm.models.cloud import CloudPlatform


class RespWithServer(typing.TypedDict):
    code: int
    message: str
    data: Server | None


def create_server(
        opi: OpenStackProvider, name: str, az: str,
        flavor_id: str, networks: list[dict],
        block_device_mapping_v2: list[dict],
        config_drive: bool = True,
        scheduler_hints: dict = None,
        max_verify_timeout: int = 1800) -> RespWithServer:

    def _get_server_from_errmsg(_msg: str) -> Server | None:
        if not (matched := re.match(
                r".*Server:(?P<server_id>[a-z\d]{8}-[a-z\d]{4}-[a-z\d]{4}-[a-z\d]{4}-[a-z\d]{12}).*", str(_msg))):
            return None
        return opi.find_server(matched.groupdict()["server_id"])

    # create_server <= {
    #     name : server.name,
    #     flavor_id : server.flavor.id,
    #     availability_zone : server.availability_zone,
    #     config_drive : true,
    #
    #     block_device_mapping_v2 : [{
    #       source_type : "volume" | "image",
    #       uuid        : volume.id | image.id,
    #       destination_type : "volume",
    #       boot_index  : "0",
    #       volume_size : volume_size,
    #       delete_on_termination : delete_on_termination
    #     }],
    #
    #     networks : [{  // fixed_ip && ~mac_address
    #       uuid : network.id, fixed_ip : server.addresses[k][i].addr,
    #     } | {          // ~fixed_ip && ~mac_address
    #       uuid : network.id,
    #     } | {          // fixed_ip && mac_address
    #       port: port.id
    #     }],
    #
    #     scheduler_hints : {hypervisor_hostname : target_hostname}
    # }
    try:
        native_server = opi.conn.compute.create_server(
            name=name, flavor_id=flavor_id, config_drive=config_drive,
            availability_zone=az,
            block_device_mapping_v2=block_device_mapping_v2,
            networks=networks,
            scheduler_hints=scheduler_hints or dict())
    except Exception as e:
        return {"code": 500, "message": f'failed to create server: {e}', "data": _get_server_from_errmsg(str(e))}
    if not native_server:
        return {"code": 503, "message": f'no server returned after creating it', "data": None}

    try:
        native_server = opi.conn.compute.wait_for_server(native_server, wait=max_verify_timeout)
    except openstack.exceptions.ResourceTimeout as e:
        return {"code": 504, "message": f'timeout to wait for server', "data": _get_server_from_errmsg(str(e))}
    except Exception as e:
        return {"code": 500, "message": f'failed to wait for server: {e}', "data": _get_server_from_errmsg(str(e))}
    if not native_server:
        return {"code": 503, "message": f'no server returned after waiting', "data": None}

    if not (new_server := opi.find_server(native_server.id)):
        return {"code": 404, "message": f'no new server found with id "{native_server.id}"', "data": None}

    if str(new_server.status).lower() != "active":
        return {"code": 500, "message": f'waiting result is not in active status', "data": new_server}
    return {"code": 200, "message": "", "data": new_server}


def start_server(
        opi: OpenStackProvider, server_id: str,
        max_verify_times: int = 300, interval: float = 1) -> RespWithServer:
    try:
        opi.conn.compute.start_server(server=server_id)
    except Exception as e:
        return {"code": 500, "message": f'failed to start server": {e}', "data": None}

    if not (server := opi.find_server(server_id)):
        return {"code": 404, "message": f'no server "{server_id}" found after starting', "data": None}

    if max_verify_times <= 0:
        return {"code": 200, "message": "", "data": server}

    count = 0
    while count < max_verify_times:
        if (server := opi.find_server(server_id)) and str(server.status).lower() != "shutoff":
            print(server.status)
            return {"code": 200, "message": "", "data": server}
        print(server.status)
        time.sleep(interval)
        count += 1
    return {"code": 504, "message": "out of max verify times", "data": None}


def stop_server(
        opi: OpenStackProvider, server_id: str,
        max_verify_times: int = 300, interval: float = 1) -> RespWithServer:
    try:
        opi.conn.compute.stop_server(server=server_id)
    except Exception as e:
        return {"code": 500, "message": f'failed to stop server": {e}', "data": None}

    if not (server := opi.find_server(server_id)):
        return {"code": 404, "message": f'no server "{server_id}" found after stopping', "data": None}

    if max_verify_times <= 0:
        return {"code": 200, "message": "", "data": server}

    count = 0
    while count < max_verify_times:
        if (server := opi.find_server(server_id)) and str(server.status).lower() == "shutoff":
            print(server.status)
            return {"code": 200, "message": "", "data": server}
        print(server.status)
        time.sleep(interval)
        count += 1
    return {"code": 504, "message": "out of max verify times", "data": None}


def reboot_server(
        opi: OpenStackProvider, server_id: str, hard_reboot: bool = True,
        max_verify_times: int = 300, interval: float = 1) -> RespWithServer:
    reboot_type = "HARD" if hard_reboot else "SOFT"
    try:
        opi.conn.compute.reboot_server(server=server_id, reboot_type=reboot_type)
    except Exception as e:
        return {"code": 500, "message": f'failed to reboot server in type "{reboot_type}": {e}', "data": None}

    if not (server := opi.find_server(server_id)):
        return {"code": 404, "message": f'no server "{server_id}" found after rebooting', "data": None}

    if max_verify_times <= 0:
        return {"code": 200, "message": "", "data": server}

    count = 0
    while count < max_verify_times:
        if (server := opi.find_server(server_id)) and str(server.status).lower() == "active":
            print(server.status)
            return {"code": 200, "message": "", "data": server}
        print(server.status)
        time.sleep(interval)
        count += 1
    return {"code": 504, "message": "out of max verify times", "data": None}


def delete_server(
        opi: OpenStackProvider, server_id: str, force: bool = False,
        max_verify_times: int = 300, interval: float = 1) -> RespWithServer:
    try:
        opi.conn.compute.delete_server(server=server_id, force=force)
    except Exception as e:
        return {"code": 500, "message": f'failed to delete server": {e}', "data": None}

    if max_verify_times <= 0 and not opi.find_server(server_id):
        return {"code": 200, "message": "", "data": None}

    count = 0
    while count < max_verify_times:
        if not opi.find_server(server_id):
            return {"code": 200, "message": "", "data": None}
        time.sleep(interval)
        count += 1
    return {"code": 504, "message": "out of max verify times", "data": opi.find_server(server_id)}


def reset_server_state(
        opi: OpenStackProvider, server_id: str, state: str = "active",
        max_verify_times: int = 300, interval: float = 1) -> RespWithServer:
    state = str(state).lower()
    try:
        opi.nova.servers.reset_state(server_id, state)
    except Exception as e:
        return {"code": 500, "message": f'failed to reset server to state "{state}": {e}', "data": None}

    if not (server := opi.find_server(server_id)):
        return {"code": 404, "message": f'no server "{server_id}" found after resetting', "data": None}

    if max_verify_times <= 0:
        return {"code": 200, "message": "", "data": server}

    count = 0
    while count < max_verify_times:
        if (server := opi.find_server(server_id)) and (
                str(server.status).lower() == state or str(server.vm_state).lower() == state):
            print(server.status, server.vm_state)
            return {"code": 200, "message": "", "data": server}
        print(server.status, server.vm_state)
        time.sleep(interval)
        count += 1
    return {"code": 504, "message": "out of max verify times", "data": None}


def create_volume(
        opi: OpenStackProvider, name: str, az: str, volume_type: str, size: int,
        description: str = None, image_id: str = None, return_when_error: bool = False,
        max_verify_times: int = 300, interval: float = 1) -> dict[str, int | str | Volume]:
    kwargs = {
        "name": name, "description": description, "availability_zone": az, "volume_type": volume_type, "size": size}
    if image_id:
        kwargs["image_id"] = image_id

    try:
        native_volume = opi.conn.block_storage.create_volume(**kwargs)
    except Exception as e:
        return {"code": 500, "message": f"failed to create volume with parameters {kwargs}: {e}", "data": None}
    if not native_volume:
        return {"code": 503, "message": f'no volume returned after creating it', "data": None}

    if max_verify_times <= 0:
        return {"code": 200, "data": OpenStackConverter.convert_volume(native_volume)}

    count = 0
    while count < max_verify_times:
        if volume := opi.get_volume(native_volume.id):
            if str(volume.status).lower() == "available":
                return {"code": 200, "data": volume}
            if return_when_error and str(volume.status).lower() == "error":
                return {
                    "code": 509,
                    "message": f'volume "{volume.id}" (volume-type: {volume.volume_type}) '
                               f'has been created but in status "error"',
                    "data": volume}
        time.sleep(interval)
        count += 1

    return {"code": 504, "message": "out of max verify times", "data": None}


def attach_volume(
        opi: OpenStackProvider, server_id: str, volume_id: str, device: str = None,
        max_verify_times: int = 300, interval: float = 1) -> dict[str, int | str | Volume]:
    kwargs = {"device": device} if device else dict()

    try:
        opi.conn.compute.create_volume_attachment(server_id, volume_id, **kwargs)
    except Exception as e:
        return {"code": 500, "message": f'failed to attach volume "{volume_id}" to server "{server_id}"' +
                                        (f" with {kwargs}" if kwargs else "") + f": {e}"}

    if not (volume := opi.get_volume(volume_id)):
        return {"code": 404, "message": f'no volume "{volume_id}" found after attaching'}

    if max_verify_times <= 0:
        if str(volume.status).lower() != "in-use":
            return {"code": 503, "message": f'volume is not in "in-use" status after attaching'}
        return {"code": 200, "data": volume}

    count = 0
    while count < max_verify_times:
        if (volume := opi.get_volume(volume_id)) and str(volume.status).lower() == "in-use":
            return {"code": 200, "data": volume}
        time.sleep(interval)
        count += 1
    return {"code": 504, "message": "out of max verify times"}


# def detach_volume(
#         opi: OpenStackProvider, server_id: str, volume_id: str,
#         max_verify_times: int = 300, interval: float = 1) -> dict[str, int | str | Volume]:
#     try:
#         opi.conn.compute.delete_volume_attachment(server_id, volume_id)
#     except Exception as e:
#         return {"code": 500, "message": f'failed to detach volume "{volume_id}" from server "{server_id}": {e}'}
#
#     if not (volume := opi.get_volume(volume_id)):
#         return {"code": 404, "message": f'no volume "{volume_id}" found after detaching'}
#
#     if max_verify_times <= 0:
#         if str(volume.status).lower() != "available":
#             return {"code": 503, "message": f'volume is not in "available" status after detaching'}
#         return {"code": 200, "data": volume}
#
#     count = 0
#     while count < max_verify_times:
#         if (volume := opi.get_volume(volume_id)) and str(volume.status).lower() == "available":
#             return {"code": 200, "data": volume}
#         time.sleep(interval)
#         count += 1
#     return {"code": 504, "message": "out of max verify times"}


def detach_volume(
        opi: OpenStackProvider, server_id: str, volume_id: str,
        max_verify_times: int = 300, interval: float = 1) -> dict[str, int | str | Volume]:
    try:
        opi.conn.compute.delete_volume_attachment(server_id, volume_id)
    except Exception as e:
        # try:
        #     cloud_platform = Platform.filter(platform_name=opi.platform_name)
        #     admin_opi = OpenStackProvider(opi.platform_name, cloud_platform.credential)
        #     admin_opi.cinder.volumes.reset_state(volume_id, state="available", attach_status="detached")
        #     if not (volume := opi.get_volume(volume_id)):
        #         return {"code": 404, "message": f'no volume "{volume_id}" found after detaching'}
        #     if str(volume.status).lower() != "available":
        #         return {"code": 503, "message": f'volume is not in "available" status after detaching'}
        #     return {"code": 200, "data": volume}
        # except Exception as e_:
        #     return {"code": 505, "message": f'failed to detach volume "{volume_id}" from server "{server_id}": {e}\n'
        #                                     f'failed to reset volume "{volume_id}" to "detached": {e_}'}
        return {"code": 500, "message": f'failed to detach volume "{volume_id}" from server "{server_id}": {e}'}

    if not (volume := opi.get_volume(volume_id)):
        return {"code": 404, "message": f'no volume "{volume_id}" found after detaching'}

    if max_verify_times <= 0:
        if str(volume.status).lower() != "available":
            return {"code": 503, "message": f'volume is not in "available" status after detaching'}
        return {"code": 200, "data": volume}

    count = 0
    while count < max_verify_times:
        if (volume := opi.get_volume(volume_id)) and str(volume.status).lower() == "available":
            return {"code": 200, "data": volume}
        time.sleep(interval)
        count += 1

    try:
        admin_opi = typing.cast(OpenStackProvider, provider_factory.create_connected(
            opi.platform_name, provider_type=CloudPlatform.Type.OPENSTACK
        ))
        admin_opi.cinder.volumes.reset_state(volume_id, state="available", attach_status="detached")
        if not (volume := opi.get_volume(volume_id)):
            return {"code": 404, "message": f'no volume "{volume_id}" found after detaching'}
        if str(volume.status).lower() != "available":
            return {"code": 503, "message": f'volume is not in "available" status after detaching'}
        return {"code": 200, "data": volume}
    except Exception as e:
        return {"code": 505, "message": f'failed to reset volume "{volume_id}" to "detached": {e}'}


def delete_volume(
        opi: OpenStackProvider, volume_id: str, force: bool = False,
        max_verify_times: int = 300, interval: float = 1) -> dict:
    try:
        opi.conn.block_storage.delete_volume(volume=volume_id, force=force)
    except Exception as e:
        try:
            opi.cinder.volumes.delete(volume_id)
        except Exception as e_:
            return {
                "code": 505,
                "message": f'failed to delete volume "{volume_id}": {e}\nand failed with cinder: {e_}',
                "data": None
            }

    if max_verify_times <= 0 and not opi.get_volume(volume_id):
        return {"code": 200, "message": "", "data": None}

    count = 0
    while count < max_verify_times:
        if not opi.get_volume(volume_id):
            return {"code": 200, "message": "", "data": None}
        time.sleep(interval)
        count += 1
    return {"code": 504, "message": "out of max verify times", "data": opi.get_volume(volume_id)}


def create_volume_snapshot(
        opi: OpenStackProvider, volume_id: str, name: str,  # force: bool = False, timeout: int = None,
        max_verify_times: int = 300, interval: float = 1):
    try:
        snapshot = opi.conn.block_storage.create_snapshot(volume_id=volume_id, name=name)
        # snapshot = opi.conn.create_volume_snapshot(volume_id, force=force, wait=True, timeout=timeout)
    except Exception as e:
        return {"code": 500, "message": f'failed to create snapshot for volume "{volume_id}": {e}'}

    if max_verify_times <= 0:
        if str(snapshot.status).lower() != "available":
            return {"code": 503, "message": f'volume snapshot is not in "available" status after creating'}
        return {"code": 200, "data": snapshot}

    count = 0
    while count < max_verify_times:
        if (snapshot := opi.conn.get_volume_snapshot(snapshot.id)) and str(snapshot.status).lower() == "available":
            return {"code": 200, "data": snapshot}
        time.sleep(interval)
        count += 1
    return {"code": 504, "message": "out of max verify times"}


def revert_volume_to_snapshot(
        opi: OpenStackProvider, volume_id: str, snapshot_id: str,
        max_verify_times: int = 300, interval: float = 1) -> dict[str, int | str | Volume]:
    try:
        opi.conn.block_storage.revert_volume_to_snapshot(volume_id, snapshot_id)
    except Exception as e:
        if not re.match(r".*Version [\d.]+ is not supported by the API.*", errmsg := str(e)) or not (
                matched := re.match(r".*maximum is (?P<max_version>[\d.]+)\..*", errmsg)):
            return {"code": 500, "message": f'failed to revert volume "{volume_id}" to snapshot\' "{snapshot_id}": {e}'}

        max_version = matched.groupdict()["max_version"]
        try:
            opi.conn.block_storage.post(
                f"/volumes/{volume_id}/action", json={"revert": {"snapshot_id": snapshot_id}}, microversion=max_version)
        except Exception as e_:
            return {"code": 505, "message": f'failed to revert volume "{volume_id}" to snapshot "{snapshot_id}" '
                                            f'with version {max_version}: {e_}'}

    if max_verify_times <= 0:
        if (volume := opi.get_volume(volume_id)) and str(volume.status).lower() in ("available", "in-use"):
            return {"code": 200, "data": volume}
        return {"code": 503, "message": f'volume is not in "available" or "in-use" status after reverting'}

    count = 0
    while count < max_verify_times:
        if (volume := opi.get_volume(volume_id)) and str(volume.status).lower() in ("available", "in-use"):
            return {"code": 200, "data": volume}
        time.sleep(interval)
        count += 1
    return {"code": 504, "message": "out of max verify times"}


def delete_volume_snapshot(
        opi: OpenStackProvider, snapshot_id: str, force: bool = False,
        max_verify_times: int = 300, interval: float = 1) -> dict:
    try:
        opi.conn.block_storage.delete_snapshot(snapshot=snapshot_id, force=force)
    except Exception as e:
        if not re.match(r".*Version [\d.]+ is not supported by the API.*", errmsg := str(e)) or not (
                matched := re.match(r".*maximum is (?P<max_version>[\d.]+)\..*", errmsg)):
            return {"code": 500, "message": f'failed to delete volume snapshot "{snapshot_id}": {e}'}

        max_version = matched.groupdict()["max_version"]
        try:
            opi.conn.block_storage.delete(f"/snapshots/{snapshot_id}", microversion=max_version)
        except Exception as e_:
            return {"code": 505, "message": f'failed to delete volume snapshot "{snapshot_id}" '
                                            f'with version {max_version}: {e_}'}

    if max_verify_times <= 0 and not opi.conn.get_volume_snapshot(snapshot_id):
        return {"code": 200, "message": "", "data": None}

    count = 0
    while count < max_verify_times:
        if not opi.conn.get_volume_snapshot(snapshot_id):
            return {"code": 200, "message": "", "data": None}
        time.sleep(interval)
        count += 1
    return {"code": 504, "message": "out of max verify times", "data": opi.conn.get_volume_snapshot(snapshot_id)}


def find_port(
        opi: OpenStackProvider, port_id: str = None, name: str = None, network_id: str = None, mac_address: str = None,
        fixed_ip_addresses: list[str] | str = None
) -> Port | None:
    kwargs = dict()
    if port_id:
        kwargs["id"] = port_id
    if name:
        kwargs["name"] = name
    if network_id:
        kwargs["network_id"] = network_id
    if mac_address:
        kwargs["mac_address"] = mac_address

    if isinstance(fixed_ip_addresses, str):
        fixed_ip_addresses = [fixed_ip_addresses]

    for port in opi.conn.network.ports(**kwargs):
        if fixed_ip_addresses is None:
            return port
        if {fixed["ip_address"] for fixed in port.fixed_ips}.intersection(fixed_ip_addresses):
            return port
    return None


def create_port(
        opi: OpenStackProvider, name: str, network_id: str, fixed_ips: list[dict],
        mac_address: str, security_group_ids: list[str], is_port_security_enabled: bool,
        max_verify_times: int = 300, interval: float = 1, **kwargs) -> dict[str, int | str | Port]:
    try:
        port: Port = opi.conn.network.create_port(
            name=name, network_id=network_id, fixed_ips=fixed_ips,
            mac_address=mac_address, security_group_ids=security_group_ids,
            is_port_security_enabled=is_port_security_enabled, **kwargs)
    except Exception as e:
        return {"code": 500, "message": f'failed to create port "{name}" ({mac_address}): {e}'}

    if max_verify_times <= 0:
        return {"code": 200, "data": port}

    count = 0
    while count < max_verify_times:
        if port := opi.conn.network.find_port(port.id):
            return {"code": 200, "data": port}
        time.sleep(interval)
        count += 1
    return {"code": 504, "message": "out of max verify times"}


def attach_port(
        opi: OpenStackProvider, server_id: str, port_id: str,
        max_verify_times: int = 300, interval: float = 1) -> dict[str, int | str | Port]:
    try:
        opi.conn.compute.create_server_interface(server_id, port_id=port_id)
    except Exception as e:
        return {"code": 500, "message": f'failed to attach port "{port_id}" to server "{server_id}": {e}'}

    if not (port := opi.conn.network.find_port(port_id)):
        return {"code": 404, "message": f'no port "{port_id}" found after attaching'}

    if max_verify_times <= 0:
        if port.device_id == server_id and str(port.status).lower() == "active":
            return {"code": 200, "data": port}
        return {"code": 503, "message": f'port is not in "active" status or device_id not matched after attaching'}

    count = 0
    while count < max_verify_times:
        if (port := opi.conn.network.find_port(port_id)) and (
                port.device_id == server_id and str(port.status).lower() == "active"):
            return {"code": 200, "data": port}
        time.sleep(interval)
        count += 1
    return {"code": 504, "message": "out of max verify times"}


def detach_port(
        opi: OpenStackProvider, server_id: str, port_id: str,
        max_verify_times: int = 300, interval: float = 1) -> dict[str, int | str | Port]:
    try:
        opi.nova.servers.interface_detach(server_id, port_id)
    except Exception as e:
        return {"code": 500, "message": f'failed to detach port "{port_id}" from server "{server_id}": {e}'}

    if not (port := opi.conn.network.find_port(port_id)):
        return {"code": 404, "message": f'no port "{port_id}" found after detaching'}

    if max_verify_times <= 0:
        if port.device_id != server_id and str(port.status).lower() == "down":
            return {"code": 200, "data": port}
        return {"code": 503, "message": f'port is still in "active" status or device_id still matched after detaching'}

    count = 0
    while count < max_verify_times:
        if (port := opi.conn.network.find_port(port_id)) and (
                port.device_id != server_id and str(port.status).lower() == "down"):
            return {"code": 200, "data": port}
        time.sleep(interval)
        count += 1
    return {"code": 504, "message": "out of max verify times"}


def delete_port(
        opi: OpenStackProvider, port_id: str, force: bool = False) -> dict[str, int | str]:
    """
    Delete a network port
    
    Args:
        opi: OpenStackProvider instance
        port_id: port ID
        force: Whether to force deletion (currently unused, reserved for future extension)

    Returns:
        {"code": int, "message": str}
    """
    try:
        opi.conn.network.delete_port(port_id)
        return {"code": 200, "message": "success"}
    except Exception as e:
        return {"code": 500, "message": f'failed to delete port "{port_id}": {e}'}


def migrate(
        opi: OpenStackProvider, server: Server, target_hostname: str, force: bool = None, timeout: int = 1800
) -> RespWithServer:
    server_id = server.id
    source_hostname = server.hypervisor_hostname

    if target_hostname and target_hostname == source_hostname:
        return {"code": 201, "message": f'server is already on target host "{target_hostname}"', "data": server}

    if str(server.status).lower() not in ("active", "running"):
        return {"code": 400, "message": f'server status is "{server.status}", migration not allowed', "data": server}

    try:
        opi.conn.compute.live_migrate_server(server_id, target_hostname, force=force)
    except Exception as e:
        if str(e).rstrip().endswith("No valid host was found. There are not enough hosts available."):
            return {"code": 507, "message": f'OpenStack API error: no available host found ({e})', "data": server}
        return {"code": 503, "message": f'Openstack API error: {e}', "data": server}

    return _wait_for_migration(opi, server, target_hostname, retries=timeout)


def _wait_for_migration(
        opi: OpenStackProvider, server: Server, target_hostname: str, retries: int = 1800, interval: float = 1
) -> RespWithServer:
    count = 0  # to make sure the while loop must be able to exit once force termination of thread failed
    while count < retries:
        try:
            server = opi.find_server(server.id)
        except Exception as e:
            return {"code": 409, "message": f'failed to find server: {e}', "data": server}
        if not server:
            return {"code": 404, "message": "no server found", "data": server}
        status = str(server.status).lower()

        if status in ("migrating",):
            time.sleep(interval)
            count += 1
            continue

        if server.hypervisor_hostname != target_hostname:
            return {"code": 500, "message": f'failed to migrate server to target "{target_hostname}"', "data": server}

        if status not in ("rebuild", "active", "running"):
            return {"code": 302, "message": f'server is in status "{status}" after migration', "data": server}
        return {"code": 200, "message": "", "data": server}

    return {"code": 504, "message": "Migration timed out", "data": server}


def show_server_resources(opi: OpenStackProvider, server_id: str, cout: typing.Callable = print):
    if not (server := opi.find_server(server_id)):
        cout(f"S -> null")
        return

    cout(f"S -> {server.id} [{server.hypervisor_hostname}:{server.az}] "
         f"(flavor:{server.flavor.name}) -- {server.status}")

    for x in server.attached_volumes:
        cout("S.AttVs ->", x["id"])

    volumes = [opi.conn.get_volume(x["id"]) for x in server.attached_volumes]
    for x in volumes:
        cout(f'V -> {x.id} ({"os" if x.is_bootable else "dt"}, {x.size}) -- {x.status}',
             "(" + ", ".join([f'{att["device"]} -> S:{att["server_id"]}' for att in x.attachments]) + ")")

    for k in server.addresses:
        for x in server.addresses[k]:
            cout(f'S.Addrs -> [{k}] {x["addr"]} ({x["OS-EXT-IPS-MAC:mac_addr"]}, {x["OS-EXT-IPS:type"]})')

    ports = [x for x in opi.conn.network.ports(device_id=server_id)]
    for x in ports:
        cout(f'P -> {x.id}', "(" + ", ".join([ip["ip_address"] for ip in x.fixed_ips]) + ")" +
             f' -> S:{x.device_id} -- {x.status}')
    fips = sum([[x for x in opi.conn.network.ips(port_id=x.id)] for x in ports], [])
    for x in fips:
        cout(f'F -> {x.id} (float:{x.floating_ip_address} fixed:{x.fixed_ip_address}) '
             f'-> P:{x.port_id} -- {x.status}')
