from modules.cloud.providers.aws.resource import Instance, InstanceType, NetworkInterface, VPC, Volume, Account


class AWSConverter:
    @staticmethod
    def convert_tags(tags: list[dict]) -> dict:
        return {item["Key"]: item.get("Value") for item in (tags or []) if item.get("Key")}

    @staticmethod
    def convert_instance(d: dict) -> Instance:
        state = d.get("State") or dict()
        network_interfaces = [AWSConverter.convert_network_interface(x) for x in d.get("NetworkInterfaces", [])]

        return Instance({
            "id": d.get("InstanceId"),
            "name": AWSConverter.convert_tags(d.get("Tags")).get("Name"),
            "image_id": d.get("ImageId"),
            "instance_type": d.get("InstanceType"),

            "state": state,
            "state_code": state.get("Code"),
            "state_name": state.get("Name"),

            "architecture": d.get("Architecture"),
            "platform": d.get("Platform"),
            "platform_details": d.get("PlatformDetails"),
            "virtualization_type": d.get("VirtualizationType"),
            "hypervisor": d.get("Hypervisor"),

            "launch_time": d.get("LaunchTime"),
            "placement": d.get("Placement") or dict(),

            "private_ip_address": d.get("PrivateIpAddress"),
            "public_ip_address": d.get("PublicIpAddress"),
            "private_dns_name": d.get("PrivateDnsName"),
            "public_dns_name": d.get("PublicDnsName"),

            "vpc_id": d.get("VpcId"),
            "subnet_id": d.get("SubnetId"),

            "network_interfaces": [x.to_dict() for x in network_interfaces],

            "security_groups": d.get("SecurityGroups", []),
            "block_device_mappings": d.get("BlockDeviceMappings", []),

            "iam_instance_profile": d.get("IamInstanceProfile"),
            "key_name": d.get("KeyName"),
            "monitoring": d.get("Monitoring") or dict(),
            "ebs_optimized": d.get("EbsOptimized"),
            "source_dest_check": d.get("SourceDestCheck"),

            "cpu_options": d.get("CpuOptions") or dict(),
            "metadata_options": d.get("MetadataOptions") or dict(),
            "hibernation_options": d.get("HibernationOptions") or dict(),

            "instance_lifecycle": d.get("InstanceLifecycle"),
            "spot_instance_request_id": d.get("SpotInstanceRequestId"),

            "owner_id": d.get("OwnerId"),
            "tags": AWSConverter.convert_tags(d.get("Tags")),

            "rawdata": dict(d),
        })

    @staticmethod
    def convert_instances(response: dict) -> list[Instance]:
        """
        convert the completed response of describe_instances
        describe_instances: {"Reservations": [{"Instances": [...]}]}
        """
        instances = []
        for reservation in response.get("Reservations", []):
            for item in reservation.get("Instances", []):
                instances.append(AWSConverter.convert_instance(item))
        return instances

    @staticmethod
    def convert_instance_type(d: dict) -> InstanceType:
        return InstanceType({
            "name": d.get("InstanceType"),
            "current_generation": d.get("CurrentGeneration"),
            "free_tier_eligible": d.get("FreeTierEligible"),

            "supported_usage_classes": d.get("SupportedUsageClasses") or [],
            "supported_root_device_types": d.get("SupportedRootDeviceTypes") or [],
            "supported_virtualization_types": d.get("SupportedVirtualizationTypes") or [],

            "bare_metal": d.get("BareMetal"),
            "hypervisor": d.get("Hypervisor"),

            "processor_info": d.get("ProcessorInfo") or dict(),
            "vcpu_info": d.get("VCpuInfo") or dict(),
            "memory_info": d.get("MemoryInfo") or dict(),
            "instance_storage_supported": d.get("InstanceStorageSupported"),
            "instance_storage_info": d.get("InstanceStorageInfo") or dict(),

            "ebs_info": d.get("EbsInfo") or dict(),
            "network_info": d.get("NetworkInfo") or dict(),
            "gpu_info": d.get("GpuInfo") or dict(),
            "inference_accelerator_info": d.get("InferenceAcceleratorInfo") or dict(),

            "hibernation_supported": d.get("HibernationSupported"),
            "burstable_performance_supported": d.get("BurstablePerformanceSupported"),
            "dedicated_hosts_supported": d.get("DedicatedHostsSupported"),
            "auto_recovery_supported": d.get("AutoRecoverySupported"),

            "supported_boot_modes": d.get("SupportedBootModes") or [],
            "nitro_enclaves_support": d.get("NitroEnclavesSupport"),
            "nitro_tpm_support": d.get("NitroTpmSupport"),

            "rawdata": dict(d),
        })

    @staticmethod
    def convert_instance_types(response: dict) -> list[InstanceType]:
        return [AWSConverter.convert_instance_type(item) for item in response.get("InstanceTypes", [])]

    @staticmethod
    def convert_network_interface(d: dict) -> NetworkInterface:
        private_ips = []
        for item in d.get("PrivateIpAddresses", []):
            private_ips.append({
                "private_ip_address": item.get("PrivateIpAddress"),
                "private_dns_name": item.get("PrivateDnsName"),
                "primary": item.get("Primary"),
                "association": item.get("Association") or dict(),
            })

        association = d.get("Association") or dict()

        return NetworkInterface({
            "id": d.get("NetworkInterfaceId"),
            "interface_type": d.get("InterfaceType"),
            "status": d.get("Status"),

            "mac_address": d.get("MacAddress"),
            "private_dns_name": d.get("PrivateDnsName"),
            "private_ip_address": d.get("PrivateIpAddress"),
            "private_ips": private_ips,

            "public_dns_name": association.get("PublicDnsName"),
            "public_ip": association.get("PublicIp"),

            "vpc_id": d.get("VpcId"),
            "subnet_id": d.get("SubnetId"),
            "owner_id": d.get("OwnerId"),

            "groups": d.get("Groups", []),
            "attachment": d.get("Attachment") or dict(),

            "source_dest_check": d.get("SourceDestCheck"),
            "requester_managed": d.get("RequesterManaged"),
            "operator": d.get("Operator") or dict(),

            "description": d.get("Description"),
            "tags": AWSConverter.convert_tags(d.get("TagSet")),

            "rawdata": dict(d),
        })

    @staticmethod
    def convert_network_interfaces(response: dict) -> list[NetworkInterface]:
        return [AWSConverter.convert_network_interface(item) for item in response.get("NetworkInterfaces", [])]

    @staticmethod
    def convert_vpc(d: dict) -> VPC:
        return VPC({
            "id": d.get("VpcId"),
            "owner_id": d.get("OwnerId"),

            "state": d.get("State"),
            "cidr_block": d.get("CidrBlock"),
            "cidr_block_association_set": d.get("CidrBlockAssociationSet") or [],
            "ipv6_cidr_block_association_set": (d.get("Ipv6CidrBlockAssociationSet") or []),

            "is_default": d.get("IsDefault"),
            "instance_tenancy": d.get("InstanceTenancy"),

            "dhcp_options_id": d.get("DhcpOptionsId"),
            "tags": AWSConverter.convert_tags(d.get("Tags")),

            "rawdata": dict(d),
        })

    @staticmethod
    def convert_vpcs(response: dict) -> list[VPC]:
        return [AWSConverter.convert_vpc(item) for item in response.get("Vpcs", [])]

    @staticmethod
    def convert_volume(d: dict) -> Volume:
        attachments = []
        for item in d.get("Attachments", []):
            attachments.append({
                "volume_id": item.get("VolumeId"),
                "instance_id": item.get("InstanceId"),
                "device": item.get("Device"),
                "state": item.get("State"),
                "attach_time": item.get("AttachTime"),
                "delete_on_termination": item.get("DeleteOnTermination"),
            })

        return Volume({
            "id": d.get("VolumeId"),
            "size": d.get("Size"),
            "volume_type": d.get("VolumeType"),
            "state": d.get("State"),

            "availability_zone": d.get("AvailabilityZone"),
            "snapshot_id": d.get("SnapshotId"),

            "iops": d.get("Iops"),
            "throughput": d.get("Throughput"),

            "encrypted": d.get("Encrypted"),
            "kms_key_id": d.get("KmsKeyId"),
            "multi_attach_enabled": d.get("MultiAttachEnabled"),
            "fast_restored": d.get("FastRestored"),

            "attachments": attachments,

            "owner_id": d.get("OwnerId"),
            "create_time": d.get("CreateTime"),
            "tags": AWSConverter.convert_tags(d.get("Tags")),

            "rawdata": dict(d),
        })

    @staticmethod
    def convert_volumes(response: dict) -> list[Volume]:
        return [AWSConverter.convert_volume(item) for item in response.get("Volumes", [])]

    @staticmethod
    def convert_account(d: dict) -> Account:
        """
        convert the returned value from STS get_caller_identity()
        """
        return Account({
            "id": d.get("Account"),
            "user_id": d.get("UserId"),
            "arn": d.get("Arn"),
            "rawdata": dict(d),
        })

    @staticmethod
    def convert_resource_type(resource) -> str | None:
        # Resource           Service  Resource Type
        # EC2 Instance       ec2      instance
        # AMI                ec2      image
        # VPC                ec2      vpc
        # Subnet             ec2      subnet
        # Network Interface  ec2      network-interface
        # Security Group     ec2      security-group
        # EBS Volume         ec2      volume

        if isinstance(resource, Instance):
            return "instance"

        if isinstance(resource, VPC):
            return "vpc"

        if isinstance(resource, NetworkInterface):
            return "network-interface"

        if isinstance(resource, Volume):
            return "volume"

        return None

    @staticmethod
    def convert_service_type(resource) -> str | None:
        if isinstance(resource, (Instance, VPC, NetworkInterface, Volume)):
            return "ec2"
        return None
