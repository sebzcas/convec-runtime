from modules.cloud.providers.openstack.resource import Server, Hypervisor, Port, Flavor, Network, Volume, Project


class OpenStackConverter:
    @staticmethod
    def convert_server(d: dict, platform_name: str = None) -> Server:
        flavor_data = d.get("flavor") or dict()
        addresses = d.get("addresses") or dict()

        server = Server({
            "id": d.get("id"),
            "name": d.get("hostname") or d.get("name"),
            "ips": [
                address["addr"] for address_list in addresses.values()
                for address in address_list if address.get("addr") and address.get("version") == 4
            ],
            "instance_name": d.get("instance_name"),
            "hypervisor_hostname": d.get("hypervisor_hostname"),
            "az": d.get("availability_zone"),
            "platform_name": platform_name,
            "status": d.get("status"),
            "flavor": OpenStackConverter.convert_flavor(flavor_data).to_dict(),
            "vcpus": flavor_data.get("vcpus"),
            "ram": flavor_data.get("ram"),
            "disk": flavor_data.get("disk"),
            "vm_state": d.get("vm_state"),
            "power_state": d.get("power_state"),
            "task_state": d.get("task_state"),
            "project_id": d.get("project_id"),
            "addresses": addresses,
            "attached_volumes": d.get("attached_volumes") or [],
            "security_groups": d.get("security_groups") or [],
            "rawdata": dict(d),
        })
        return server

    @staticmethod
    def convert_hypervisor(d: dict, platform_name: str = None, az: str = None) -> Hypervisor:
        return Hypervisor({
            "ip": d.get("host_ip"),
            "name": d.get("name"),
            "az": az,
            "platform_name": platform_name,
            "state": d.get("state"),
            "status": d.get("status"),
            "running_vms": d.get("running_vms"),
            "vcpus_used": d.get("vcpus_used"),
            "vcpus": d.get("vcpus"),
            "memory_used": d.get("memory_used"),
            "memory_size": d.get("memory_size"),
            "memory_free": d.get("memory_free"),
            "disk_available": d.get("disk_available"),
            "local_disk_used": d.get("local_disk_used"),
            "local_disk_size": d.get("local_disk_size"),
            "local_disk_free": d.get("local_disk_free"),
            "disabled_reason": (d.get("service_details") or dict()).get("disabled_reason"),
            "rawdata": dict(d),
        })

    @staticmethod
    def convert_port(d: dict) -> Port:
        return Port({
            "id": d.get("id"),
            "network_id": d.get("network_id"),
            "fixed_ips": d.get("fixed_ips") or [],
            "mac_address": d.get("mac_address"),
            "security_group_ids": d.get("security_group_ids") or [],
            "project_id": d.get("project_id"),
            "is_port_security_enabled": d.get("is_port_security_enabled"),
            "device_id": d.get("device_id"),
            "rawdata": dict(d),
        })

    @staticmethod
    def convert_flavor(d: dict) -> Flavor:
        return Flavor({
            "id": d.get("id"),
            "name": d.get("name"),
            "original_name": d.get("original_name"),
            "description": d.get("description"),
            "vcpus": d.get("vcpus"),
            "ram": d.get("ram"),
            "disk": d.get("disk"),
            "swap": d.get("swap"),
            "ephemeral": d.get("ephemeral"),
            "is_public": d.get("is_public"),
            "is_disabled": d.get("is_disabled"),
            "rxtx_factor": d.get("rxtx_factor"),
            "extra_specs": d.get("extra_specs") or dict(),
            "rawdata": dict(d),
        })

    @staticmethod
    def convert_network(d: dict) -> Network:
        return Network({
            "id": d.get("id"),
            "name": d.get("name"),
            "description": d.get("description"),
            "project_id": d.get("project_id"),
            "azs": d.get("availability_zones") or [],
            "status": d.get("status"),
            "is_port_security_enabled": d.get("is_port_security_enabled"),
            "rawdata": dict(d),
        })

    @staticmethod
    def convert_volume(d: dict, platform_name: str = None) -> Volume:
        attachments = []
        for item in d.get("attachments") or []:
            attachments.append({
                "id": item.get("id"),
                "server_id": item.get("server_id"),
                "volume_id": item.get("volume_id") or d.get("id"),
                "attachment_id": item.get("attachment_id"),
                "host_name": item.get("host_name"),
                "device": item.get("device"),
                "attached_at": item.get("attached_at"),
            })

        return Volume({
            "id": d.get("id"),
            "name": d.get("name"),
            "description": d.get("description"),
            "volume_type": d.get("volume_type"),
            "size": d.get("size"),
            "attachments": attachments,
            "volume_image_metadata": d.get("volume_image_metadata") or dict(),
            "project_id": d.get("project_id"),
            "az": d.get("availability_zone"),
            "platform_name": platform_name,
            "host": d.get("host"),
            "status": d.get("status"),
            "source_volume_id": d.get("source_volume_id"),
            "is_bootable": d.get("is_bootable"),
            "rawdata": dict(d),
        })

    @staticmethod
    def convert_project(d: dict) -> Project:
        return Project({
            "id": d.get("id"),
            "name": d.get("name"),
            "description": d.get("description"),
            "domain_id": d.get("domain_id"),
            "is_domain": d.get("is_domain", False),
            "is_enabled": d.get("is_enabled"),
            "parent_id": d.get("parent_id"),
            "options": d.get("options"),
            "rawdata": dict(d),
        })

    @staticmethod
    def convert_resource_type(resource) -> str | None:
        if isinstance(resource, Server):
            return "server"

        if isinstance(resource, Hypervisor):
            return "hypervisor"

        if isinstance(resource, Port):
            return "port"

        if isinstance(resource, Network):
            return "network"

        if isinstance(resource, Volume):
            return "volume"

        return None
