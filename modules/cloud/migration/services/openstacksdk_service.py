import typing
import time
import threading

from modules.cloud.providers.openstack.provider import OpenStackProvider, OpenStackConverter
from modules.cloud.providers.openstack.resource import Server, Port
from utils.logutils import Logger, Cout


class RespWithServer(typing.TypedDict):
    code: int
    message: str
    data: Server | None


def migrate(
        opi: OpenStackProvider, server: Server, target_hostname: str, force: bool = None, timeout: float = 1800
) -> RespWithServer:
    server_id = server.id
    source_hostname = server.hypervisor_hostname

    if target_hostname and target_hostname == source_hostname:
        return {"code": 201, "message": f'VM is already on target host "{target_hostname}"', "data": server}

    if str(server.status).lower() not in ("active", "running"):
        return {"code": 400, "message": f'VM status is "{server.status}", migration not allowed', "data": server}

    try:
        opi.conn.compute.live_migrate_server(server_id, target_hostname, force=force)
    except Exception as e:
        if str(e).rstrip().endswith("No valid host was found. There are not enough hosts available."):
            return {"code": 507, "message": f'OpenStack API error: no available host found ({e})', "data": server}
        return {"code": 503, "message": f'OpenStack API error: {e}', "data": server}

    if timeout < 0:
        return _wait_for_migration(opi, server, target_hostname)

    result: list[RespWithServer] = []
    done = threading.Event()

    def wait_for_migration():
        try:
            result.append(_wait_for_migration(opi, server, target_hostname))
        except Exception as e_:
            result.append({"code": 500, "message": f'Migration status check failed: {e_}', "data": server})
        finally:
            done.set()

    thread = threading.Thread(target=wait_for_migration, daemon=True)
    thread.start()

    if not done.wait(timeout):
        try:
            server = opi.find_server(server_id)
        except Exception as e:
            return {"code": 504, "message": f'VM lookup failed after migration timeout: {e}', "data": server}
        return {"code": 504, "message": "Migration timed out", "data": server}

    return result[0]


def _wait_for_migration(
        opi: OpenStackProvider, server: Server, target_hostname: str, retries: int = 1800, interval: float = 1
) -> RespWithServer:
    count = 0  # to make sure the while loop must be able to exit once force termination of thread failed
    while count < retries:
        try:
            server = opi.find_server(server.id)
        except Exception as e:
            return {"code": 409, "message": f'VM lookup failed: {e}', "data": server}
        if not server:
            return {"code": 404, "message": "VM not found", "data": server}
        status = str(server.status).lower()

        if status in ("migrating",):
            time.sleep(interval)
            count += 1
            continue

        if server.hypervisor_hostname != target_hostname:
            return {"code": 406, "message": f'Failed to migrate to target host "{target_hostname}"', "data": server}

        if status not in ("rebuild", "active", "running"):
            return {"code": 510, "message": f'VM status after migration changed to "{status}"', "data": server}
        return {"code": 200, "message": "", "data": server}

    return {"code": 504, "message": "Migration timed out", "data": server}


def reset_state(opi: OpenStackProvider, server: Server, state: str) -> dict[str, int | str]:
    if state not in ("active", "error"):
        return {"code": 400, "message": '`state` must be "active" or "error"'}
    try:
        opi.nova.servers.reset_state(server.id, state)
    except Exception as e:
        return {"code": 500, "message": f'failed to reset state of server "{server.id}": {e}'}
    return {"code": 200, "data": None}


def reset_ports(
        opi: OpenStackProvider, server: Server, ports: list[Port], logger: Logger = None
) -> dict[str, int | str | list[Port]]:
    if not logger:
        logger = Cout()

    for port in ports:
        logger.print("Port ->", port.to_dict())
        try:
            opi.nova.servers.interface_detach(server.id, port.id)
        except Exception as e:
            logger.print(f'warning -> failed to detach port "{port.mac_address}" ({e})')
        try:
            opi.conn.network.delete_port(port.id)
        except Exception as e:
            logger.print(f'warning -> failed to delete port "{port.mac_address}" ({e})')

    new_ports: list[Port] = []
    for port in ports:
        try:
            new_port = OpenStackConverter.convert_port(opi.conn.network.create_port(
                network_id=port.network_id, fixed_ips=port.fixed_ips, mac_address=port.mac_address,
                security_group_ids=port.security_group_ids,
                project_id=port.project_id, port_security_enabled=port.is_port_security_enabled))
            new_ports.append(new_port)
            logger.print("created new port ->", new_port.id)
        except Exception as e:
            logger.print(f'warning -> failed to create port "{port.mac_address}" ({e})')

    for new_port in new_ports:
        try:
            opi.nova.servers.interface_attach(server.id, port_id=new_port.id, net_id=None, fixed_ip=None)
        except Exception as e:
            logger.print(f'warning -> failed to attach port "{new_port.mac_address}" ({e})')

    return {"code": 200, "data": new_ports}


class RespWithServer(typing.TypedDict):
    code: int
    message: str
    data: Server | None
