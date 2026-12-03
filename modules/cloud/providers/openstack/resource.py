
# <OpenStackSDK Documentation Release 3.1.1.dev8> (https://docs.openstack.org/openstacksdk/latest/doc-openstacksdk.pdf)


class Server:
    def __init__(self, d: dict = None):
        d = d or dict()

        self.id = d.get("id")  # *
        self.name = d.get("name")  # hostname | name
        self.ips = d.get("ips", [])  # addresses[k][i].addr
        self.instance_name = d.get("instance_name")
        self.hypervisor_hostname = d.get("hypervisor_hostname")
        self.az = d.get("az")  # availability_zone
        self.platform_name = d.get("platform_name")
        self.status = d.get("status")  # ACTIVE | BUILDING | ERROR | RESIZED | STOPPED | ...

        self.flavor: Flavor = Flavor(d.get("flavor", dict()))  # opi.conn.get_flavor(server.flavor.id)
        self.vcpus = d.get("vcpus")  # flavor.vcpus (cpu_mem_expansion)
        self.ram = d.get("ram")  # flavor.ram   (cpu_mem_expansion, migration)
        self.disk = d.get("disk")  # flavor.disk

        self.vm_state = d.get("vm_state")  # active | building | error | resized | stopped | ...
        self.power_state = d.get("power_state")  # 0 | 1 | 4 | ...
        self.task_state = d.get("task_state")  # rebooting | scheduling | ...
        # self.host_id = d.get("host_id")
        # self.compute_host = d.get("compute_host")  # = hypervisor_hostname
        # self.host_status = d.get("host_status")    # UP | DOWN
        self.project_id = d.get("project_id")

        self.addresses = d.get("addresses", dict())
        self.attached_volumes = d.get("attached_volumes", [])  # (create_os, evacuation)
        self.security_groups = d.get("security_groups", [])
        # self.root_device_name = d.get("root_device_name")
        # self.image = d.get("image", dict())
        # ...  # other attributes

        self.rawdata = d.get("rawdata", dict())

    def to_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "ips": self.ips, "instance_name": self.instance_name,
            "hypervisor_hostname": self.hypervisor_hostname, "az": self.az, "platform_name": self.platform_name,
            "status": self.status, "vm_state": self.vm_state,
            "power_state": self.power_state, "task_state": self.task_state,
            "flavor": self.flavor.to_dict(), "vcpus": self.vcpus, "ram": self.ram, "disk": self.disk,
            "attached_volumes": self.attached_volumes, "security_groups": self.security_groups,
            "project_id": self.project_id, "addresses": self.addresses
        }


class Hypervisor:
    def __init__(self, d: dict = None):
        d = d or dict()

        self.ip = d.get("ip")  # * host_ip
        self.name = d.get("name")  # ! platform_name + name
        self.az = d.get("az")  # conn.list_aggregates()
        self.platform_name = d.get("platform_name")
        self.state = d.get("state")  # up | down
        self.status = d.get("status")  # enabled | disabled

        self.running_vms = d.get("running_vms")
        self.vcpus_used = d.get("vcpus_used")
        self.vcpus = d.get("vcpus")
        self.memory_used = d.get("memory_used")
        self.memory_size = d.get("memory_size")
        self.memory_free = d.get("memory_free")
        self.disk_available = d.get("disk_available")
        self.local_disk_used = d.get("local_disk_used")
        self.local_disk_size = d.get("local_disk_size")
        self.local_disk_free = d.get("local_disk_free")

        self.disabled_reason = d.get("disabled_reason")  # service_details.disabled_reason

        # self.type = d.get("type")     # hypervisor_type: QEMU | ...
        # self.version = d.get("version")  # hypervisor_version
        # ...  # other attributes

        self.rawdata = d.get("rawdata", dict())

    def to_dict(self) -> dict:
        return {
            "ip": self.ip, "name": self.name, "az": self.az, "platform_name": self.platform_name,
            "state": self.state, "status": self.status,
            "running_vms": self.running_vms, "vcpus_used": self.vcpus_used, "vcpus": self.vcpus,
            "memory_used": self.memory_used, "memory_size": self.memory_size, "memory_free": self.memory_free,
            "disk_available": self.disk_available, "local_disk_used": self.local_disk_used,
            "local_disk_size": self.local_disk_size, "local_disk_free": self.local_disk_free,
            "disabled_reason": self.disabled_reason
        }


class Port:
    def __init__(self, d: dict = None):
        d = d or dict()

        self.id = d.get("id")
        self.network_id = d.get("network_id")
        self.fixed_ips = d.get("fixed_ips", [])
        self.mac_address = d.get("mac_address")
        self.security_group_ids = d.get("security_group_ids", [])
        self.project_id = d.get("project_id")
        self.is_port_security_enabled = d.get("is_port_security_enabled")
        self.device_id = d.get("device_id")

        # self.binding_host_id = d.get("binding_host_id")
        # self.device_owner = d.get("device_owner")
        # self.name = d.get("name")
        # self.status = d.get("status")
        # ...  # other attributes

        self.rawdata = d.get("rawdata", dict())

    def to_dict(self) -> dict:
        return {
            "id": self.id, "network_id": self.network_id, "device_id": self.device_id, "fixed_ips": self.fixed_ips,
            "mac_address": self.mac_address, "security_group_ids": self.security_group_ids,
            "project_id": self.project_id, "is_port_security_enabled": self.is_port_security_enabled
        }


class Flavor:
    def __init__(self, d: dict = None):
        d = d or dict()

        self.id = d.get("id")
        self.name = d.get("name")
        self.original_name = d.get("original_name")
        self.description = d.get("description")

        self.vcpus = d.get("vcpus")
        self.ram = d.get("ram")  # MB
        self.disk = d.get("disk")
        self.swap = d.get("swap")
        self.ephemeral = d.get("ephemeral")

        self.is_public = d.get("is_public")
        self.is_disabled = d.get("is_disabled")
        self.rxtx_factor = d.get("rxtx_factor")
        self.extra_specs = d.get("extra_specs", dict())
        # ...  # other attributes

        self.rawdata = d.get("rawdata", dict())

    def to_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "original_name": self.original_name, "description": self.description,
            "vcpus": self.vcpus, "ram": self.ram, "disk": self.disk, "swap": self.swap, "ephemeral": self.ephemeral,
            "is_public": self.is_public, "is_disabled": self.is_disabled,
            "rxtx_factor": self.rxtx_factor, "extra_specs": self.extra_specs
        }


class Network:
    def __init__(self, d: dict = None):
        d = d or dict()

        self.id = d.get("id")
        self.name = d.get("name")
        self.description = d.get("description")

        self.project_id = d.get("project_id")
        self.azs: list[str] = d.get("azs", [])  # openstack.network.v2.network.Network.availability_zones
        self.status = d.get("status")  # ACTIVE | ...
        self.is_port_security_enabled = d.get("is_port_security_enabled")

        # self.mtu = d.get("mtu")
        # self.provider_network_type = d.get("provider_network_type")
        # self.provider_physical_network = d.get("provider_physical_network")
        # self.provider_segmentation_id = d.get("provider_segmentation_id")
        #
        # self.subnet_ids: list[str] = d.get("subnet_ids", [])
        # self.ipv4_address_scope_id = d.get("ipv4_address_scope_id")
        # self.ipv6_address_scope_id = d.get("ipv6_address_scope_id")
        # self.is_router_external = d.get("is_router_external", False)
        # ...  # other attributes

        self.rawdata = d.get("rawdata", dict())

    def to_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "description": self.description,
            "project_id": self.project_id, "azs": self.azs, "status": self.status,
            "is_port_security_enabled": self.is_port_security_enabled
        }


class Volume:
    class Attachment:
        def __init__(self, d: dict = None):
            d = d or dict()

            self.id = d.get("id")
            self.server_id = d.get("server_id")
            self.volume_id = d.get("volume_id")
            self.attachment_id = d.get("attachment_id")
            self.host_name = d.get("host_name")
            self.device = d.get("device")
            self.attached_at = d.get("attached_at")

        def to_dict(self) -> dict:
            return {
                "id": self.id, "server_id": self.server_id, "volume_id": self.volume_id, "device": self.device,
                "attachment_id": self.attachment_id, "host_name": self.host_name, "attached_at": self.attached_at
            }

    def __init__(self, d: dict = None):
        d = d or dict()

        self.id = d.get("id")
        self.name = d.get("name")
        self.description = d.get("description")
        self.volume_type = d.get("volume_type")
        self.size = d.get("size")

        self.attachments: list["Volume.Attachment"] = [Volume.Attachment(x) for x in d.get("attachments", [])]

        self.volume_image_metadata = d.get("volume_image_metadata", dict())
        self.project_id = d.get("project_id")
        self.az = d.get("az")  # openstack.block_storage.`v2|v3`.Volume.availability_zones
        self.platform_name = d.get("platform_name")
        self.host = d.get("host")
        self.status = d.get("status")  # in-use | ...

        self.source_volume_id = d.get("source_volume_id")
        # self.image_id = d.get("image_id")
        # self.snapshot_id = d.get("snapshot_id")
        self.is_bootable = d.get("is_bootable")
        # self.is_encrypted = d.get("is_encrypted")
        # ...  # other attributes

        self.rawdata = d.get("rawdata", dict())

    def to_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "description": self.description,
            "volume_type": self.volume_type, "size": self.size, "source_volume_id": self.source_volume_id,
            "project_id": self.project_id, "az": self.az, "platform_name": self.platform_name,
            "host": self.host, "status": self.status, "is_bootable": self.is_bootable,
            "attachments": [attachment.to_dict() for attachment in self.attachments] if self.attachments else [],
            "volume_image_metadata": self.volume_image_metadata if self.volume_image_metadata else dict()
        }


class Project:
    def __init__(self, d: dict = None):
        d = d or dict()

        self.id = d.get("id")
        self.name = d.get("name")
        self.description = d.get("description")

        self.domain_id = d.get("domain_id")
        self.is_domain = d.get("is_domain", False)
        self.is_enabled = d.get("is_enabled")
        self.parent_id = d.get("parent_id")
        self.options = d.get("options")
        # ...  # other attributes

        self.rawdata = d.get("rawdata", dict())

    def to_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "description": self.description,
            "domain_id": self.domain_id, "parent_id": self.parent_id,
            "is_domain": self.is_domain, "is_enabled": self.is_enabled, "options": self.options
        }
