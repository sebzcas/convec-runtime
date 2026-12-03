class _AWSResource:
    def __init__(self, d: dict = None):
        d = d or dict()

        self.platform_name = d.get("platform_name")
        self.account_id = d.get("account_id")
        self.region_name = d.get("region_name")
        self.partition = d.get("partition")
        self.arn = d.get("arn")

    def to_dict(self) -> dict:
        return {
            "platform_name": self.platform_name,
            "account_id": self.account_id,
            "region": self.region_name,
            "partition": self.partition,
            "arn": self.arn
        }


class Instance(_AWSResource):
    def __init__(self, d: dict = None):
        super().__init__(d)

        self.id = d.get("id")
        self.name = d.get("name")
        self.image_id = d.get("image_id")
        self.instance_type = d.get("instance_type")

        self.state = d.get("state", dict())
        self.state_code = d.get("state_code")
        self.state_name = d.get("state_name")

        self.architecture = d.get("architecture")
        self.platform = d.get("platform")
        self.platform_details = d.get("platform_details")
        self.virtualization_type = d.get("virtualization_type")
        self.hypervisor = d.get("hypervisor")

        self.launch_time = d.get("launch_time")
        self.placement = d.get("placement", dict())

        self.private_ip_address = d.get("private_ip_address")
        self.public_ip_address = d.get("public_ip_address")
        self.private_dns_name = d.get("private_dns_name")
        self.public_dns_name = d.get("public_dns_name")

        self.vpc_id = d.get("vpc_id")
        self.subnet_id = d.get("subnet_id")

        self.network_interfaces: list[NetworkInterface] = [NetworkInterface(x) for x in d.get("network_interfaces", [])]

        self.security_groups = d.get("security_groups", [])
        self.block_device_mappings = d.get("block_device_mappings", [])

        self.iam_instance_profile = d.get("iam_instance_profile")
        self.key_name = d.get("key_name")
        self.monitoring = d.get("monitoring", dict())
        self.ebs_optimized = d.get("ebs_optimized")
        self.source_dest_check = d.get("source_dest_check")

        self.cpu_options = d.get("cpu_options", dict())
        self.metadata_options = d.get("metadata_options", dict())
        self.hibernation_options = d.get("hibernation_options", dict())

        self.instance_lifecycle = d.get("instance_lifecycle")
        self.spot_instance_request_id = d.get("spot_instance_request_id")

        self.owner_id = d.get("owner_id")
        self.tags = d.get("tags", dict())

        self.rawdata = d.get("rawdata", dict())

    def to_dict(self) -> dict:
        return {
            **super().to_dict(),
            "id": self.id,
            "name": self.name,
            "image_id": self.image_id,
            "instance_type": self.instance_type,
            "state": self.state,
            "state_code": self.state_code,
            "state_name": self.state_name,
            "architecture": self.architecture,
            "platform": self.platform,
            "platform_details": self.platform_details,
            "virtualization_type": self.virtualization_type,
            "hypervisor": self.hypervisor,
            "launch_time": self.launch_time,
            "placement": self.placement,
            "private_ip_address": self.private_ip_address,
            "public_ip_address": self.public_ip_address,
            "private_dns_name": self.private_dns_name,
            "public_dns_name": self.public_dns_name,
            "vpc_id": self.vpc_id,
            "subnet_id": self.subnet_id,
            "network_interfaces": [x.to_dict() for x in self.network_interfaces],
            "security_groups": self.security_groups,
            "block_device_mappings": self.block_device_mappings,
            "iam_instance_profile": self.iam_instance_profile,
            "key_name": self.key_name,
            "monitoring": self.monitoring,
            "ebs_optimized": self.ebs_optimized,
            "source_dest_check": self.source_dest_check,
            "cpu_options": self.cpu_options,
            "metadata_options": self.metadata_options,
            "hibernation_options": self.hibernation_options,
            "instance_lifecycle": self.instance_lifecycle,
            "spot_instance_request_id": self.spot_instance_request_id,
            "owner_id": self.owner_id,
            "tags": self.tags,
        }


class InstanceType(_AWSResource):
    def __init__(self, d: dict = None):
        super().__init__(d)

        self.name = d.get("name")
        self.current_generation = d.get("current_generation")
        self.free_tier_eligible = d.get("free_tier_eligible")

        self.supported_usage_classes = d.get("supported_usage_classes", [])
        self.supported_root_device_types = d.get("supported_root_device_types", [])
        self.supported_virtualization_types = d.get("supported_virtualization_types", [])

        self.bare_metal = d.get("bare_metal")
        self.hypervisor = d.get("hypervisor")

        self.processor_info = d.get("processor_info", dict())
        self.vcpu_info = d.get("vcpu_info", dict())
        self.memory_info = d.get("memory_info", dict())
        self.instance_storage_supported = d.get("instance_storage_supported")
        self.instance_storage_info = d.get("instance_storage_info", dict())

        self.ebs_info = d.get("ebs_info", dict())
        self.network_info = d.get("network_info", dict())
        self.gpu_info = d.get("gpu_info", dict())
        self.inference_accelerator_info = d.get("inference_accelerator_info", dict())

        self.hibernation_supported = d.get("hibernation_supported")
        self.burstable_performance_supported = d.get("burstable_performance_supported")
        self.dedicated_hosts_supported = d.get("dedicated_hosts_supported")
        self.auto_recovery_supported = d.get("auto_recovery_supported")

        self.supported_boot_modes = d.get("supported_boot_modes", [])
        self.nitro_enclaves_support = d.get("nitro_enclaves_support")
        self.nitro_tpm_support = d.get("nitro_tpm_support")

        self.rawdata = d.get("rawdata", dict())

    def to_dict(self) -> dict:
        return {
            **super().to_dict(),
            "name": self.name,
            "current_generation": self.current_generation,
            "free_tier_eligible": self.free_tier_eligible,
            "supported_usage_classes": self.supported_usage_classes,
            "supported_root_device_types": self.supported_root_device_types,
            "supported_virtualization_types": self.supported_virtualization_types,
            "bare_metal": self.bare_metal,
            "hypervisor": self.hypervisor,
            "processor_info": self.processor_info,
            "vcpu_info": self.vcpu_info,
            "memory_info": self.memory_info,
            "instance_storage_supported": self.instance_storage_supported,
            "instance_storage_info": self.instance_storage_info,
            "ebs_info": self.ebs_info,
            "network_info": self.network_info,
            "gpu_info": self.gpu_info,
            "inference_accelerator_info": self.inference_accelerator_info,
            "hibernation_supported": self.hibernation_supported,
            "burstable_performance_supported": self.burstable_performance_supported,
            "dedicated_hosts_supported": self.dedicated_hosts_supported,
            "auto_recovery_supported": self.auto_recovery_supported,
            "supported_boot_modes": self.supported_boot_modes,
            "nitro_enclaves_support": self.nitro_enclaves_support,
            "nitro_tpm_support": self.nitro_tpm_support,
        }


class NetworkInterface(_AWSResource):
    def __init__(self, d: dict = None):
        super().__init__(d)

        self.id = d.get("id")
        self.interface_type = d.get("interface_type")
        self.status = d.get("status")

        self.mac_address = d.get("mac_address")
        self.private_dns_name = d.get("private_dns_name")
        self.private_ip_address = d.get("private_ip_address")
        self.private_ips = d.get("private_ips", [])

        self.public_dns_name = d.get("public_dns_name")
        self.public_ip = d.get("public_ip")

        self.vpc_id = d.get("vpc_id")
        self.subnet_id = d.get("subnet_id")
        self.owner_id = d.get("owner_id")

        self.groups = d.get("groups", [])
        self.attachment = d.get("attachment", dict())

        self.source_dest_check = d.get("source_dest_check")
        self.requester_managed = d.get("requester_managed")
        self.operator = d.get("operator")

        self.description = d.get("description")
        self.tags = d.get("tags", dict())

        self.rawdata = d.get("rawdata", dict())

    def to_dict(self) -> dict:
        return {
            **super().to_dict(),
            "id": self.id,
            "interface_type": self.interface_type,
            "status": self.status,
            "mac_address": self.mac_address,
            "private_dns_name": self.private_dns_name,
            "private_ip_address": self.private_ip_address,
            "private_ips": self.private_ips,
            "public_dns_name": self.public_dns_name,
            "public_ip": self.public_ip,
            "vpc_id": self.vpc_id,
            "subnet_id": self.subnet_id,
            "owner_id": self.owner_id,
            "groups": self.groups,
            "attachment": self.attachment,
            "source_dest_check": self.source_dest_check,
            "requester_managed": self.requester_managed,
            "operator": self.operator,
            "description": self.description,
            "tags": self.tags,
        }


class VPC(_AWSResource):
    def __init__(self, d: dict = None):
        super().__init__(d)

        self.id = d.get("id")
        self.owner_id = d.get("owner_id")

        self.state = d.get("state")
        self.cidr_block = d.get("cidr_block")
        self.cidr_block_association_set = d.get("cidr_block_association_set", [])

        self.ipv6_cidr_block_association_set = d.get("ipv6_cidr_block_association_set", [])

        self.is_default = d.get("is_default")
        self.instance_tenancy = d.get("instance_tenancy")

        self.dhcp_options_id = d.get("dhcp_options_id")
        self.tags = d.get("tags", dict())

        self.rawdata = d.get("rawdata", dict())

    def to_dict(self) -> dict:
        return {
            **super().to_dict(),
            "id": self.id,
            "owner_id": self.owner_id,
            "state": self.state,
            "cidr_block": self.cidr_block,
            "cidr_block_association_set": self.cidr_block_association_set,
            "ipv6_cidr_block_association_set": self.ipv6_cidr_block_association_set,
            "is_default": self.is_default,
            "instance_tenancy": self.instance_tenancy,
            "dhcp_options_id": self.dhcp_options_id,
            "tags": self.tags,
        }


class Volume(_AWSResource):
    class Attachment(_AWSResource):
        def __init__(self, d: dict = None):
            super().__init__(d)

            self.volume_id = d.get("volume_id")
            self.instance_id = d.get("instance_id")
            self.device = d.get("device")
            self.state = d.get("state")
            self.attach_time = d.get("attach_time")
            self.delete_on_termination = d.get("delete_on_termination")

        def to_dict(self) -> dict:
            return {
                **super().to_dict(),
                "volume_id": self.volume_id,
                "instance_id": self.instance_id,
                "device": self.device,
                "state": self.state,
                "attach_time": self.attach_time,
                "delete_on_termination": self.delete_on_termination,
            }

    def __init__(self, d: dict = None):
        super().__init__(d)

        self.id = d.get("id")
        self.size = d.get("size")
        self.volume_type = d.get("volume_type")
        self.state = d.get("state")

        self.availability_zone = d.get("availability_zone")
        self.snapshot_id = d.get("snapshot_id")

        self.iops = d.get("iops")
        self.throughput = d.get("throughput")

        self.encrypted = d.get("encrypted")
        self.kms_key_id = d.get("kms_key_id")
        self.multi_attach_enabled = d.get("multi_attach_enabled")
        self.fast_restored = d.get("fast_restored")

        self.attachments: list[Volume.Attachment] = [Volume.Attachment(x) for x in d.get("attachments", [])]

        self.owner_id = d.get("owner_id")
        self.create_time = d.get("create_time")
        self.tags = d.get("tags", dict())

        self.rawdata = d.get("rawdata", dict())

    def to_dict(self) -> dict:
        return {
            **super().to_dict(),
            "id": self.id,
            "size": self.size,
            "volume_type": self.volume_type,
            "state": self.state,
            "availability_zone": self.availability_zone,
            "snapshot_id": self.snapshot_id,
            "iops": self.iops,
            "throughput": self.throughput,
            "encrypted": self.encrypted,
            "kms_key_id": self.kms_key_id,
            "multi_attach_enabled": self.multi_attach_enabled,
            "fast_restored": self.fast_restored,
            "attachments": [x.to_dict() for x in self.attachments],
            "owner_id": self.owner_id,
            "create_time": self.create_time,
            "tags": self.tags,
        }


class Account(_AWSResource):
    def __init__(self, d: dict = None):
        super().__init__(d)

        self.id = d.get("id")
        self.user_id = d.get("user_id")
        self.arn = d.get("arn")

        self.rawdata = d.get("rawdata", dict())

    def to_dict(self) -> dict:
        return {
            **super().to_dict(),
            "id": self.id,
            "user_id": self.user_id,
            "arn": self.arn,
        }
