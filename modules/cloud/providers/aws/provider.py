import boto3
import botocore.client
import botocore.config
import time

from modules.cloud.providers.cloud_provider import CloudProvider
from modules.cloud.providers.aws.converter import AWSConverter
from modules.cloud.providers.aws.resource import Instance, InstanceType, NetworkInterface, VPC, Volume, Account


class AWSProvider(CloudProvider):
    def __init__(self, platform_name: str, config: dict, credential: dict):
        super().__init__(platform_name, config, credential)

        self._session: boto3.Session | None = None
        self._ec2: botocore.client.BaseClient | None = None
        self._sts: botocore.client.BaseClient | None = None

        self._account: Account | None = None
        self._region_name: str | None = None
        self._partition: str | None = None

    @property
    def session(self) -> boto3.Session:
        if not self._session:
            raise RuntimeError("AWS provider is not connected")
        return self._session

    @property
    def ec2(self):
        if not self._ec2:
            raise RuntimeError("AWS provider is not connected")
        return self._ec2

    @property
    def sts(self):
        if not self._sts:
            raise RuntimeError("AWS provider is not connected")
        return self._sts

    @property
    def account(self) -> Account | None:
        return self._account

    @property
    def region_name(self) -> str | None:
        return self._region_name

    @property
    def partition(self) -> str | None:
        return self._partition

    @property
    def is_connected(self) -> bool:
        return self._session is not None

    def _build_session(self) -> boto3.Session:
        credential = self._credential

        auth_type = credential.get("auth_type", "access_key")

        if auth_type == "access_key":
            return boto3.Session(
                aws_access_key_id=credential["access_key_id"],
                aws_secret_access_key=credential["secret_access_key"],
                aws_session_token=credential.get("session_token"),
                region_name=self._config.get("region_name"),
            )

        if auth_type == "profile":
            return boto3.Session(
                profile_name=credential["profile_name"],
                region_name=self._config.get("region_name"),
            )

        if auth_type == "default":
            return boto3.Session(
                region_name=self._config.get("region_name"),
            )

        raise ValueError(f"Unsupported AWS auth_type: {auth_type}")

    def _build_client_config(self) -> botocore.config.Config:
        config = dict()

        if self._config.get("connect_timeout") is not None:
            config["connect_timeout"] = self._config["connect_timeout"]

        if self._config.get("read_timeout") is not None:
            config["read_timeout"] = self._config["read_timeout"]

        if self._config.get("max_pool_connections") is not None:
            config["max_pool_connections"] = self._config["max_pool_connections"]

        if self._config.get("retries") is not None:
            config["retries"] = self._config["retries"]

        return botocore.config.Config(**config)

    def connect(self, retries: int = 0, interval: float = 3) -> bool:
        if self.is_connected:
            return True

        if retries < 0:
            raise ValueError("retries must be greater than or equal to 0")

        if interval < 0:
            raise ValueError("interval must be greater than or equal to 0")

        last_error = None
        client_config = self._build_client_config()

        for attempt in range(retries + 1):
            ec2 = None
            sts = None

            try:
                session = self._build_session()

                ec2 = session.client("ec2", config=client_config)
                sts = session.client("sts", config=client_config)

                identity = sts.get_caller_identity()

                account = AWSConverter.convert_account(identity)
                region_name = session.region_name
                partition = account.arn.split(":")[1]

                account.account_id = account.id
                account.region_name = region_name
                account.partition = partition

                self._session = session
                self._ec2 = ec2
                self._sts = sts
                self._account = account
                self._region_name = region_name
                self._partition = partition

                return True

            except Exception as e:
                last_error = e

                if ec2:
                    ec2.close()

                if sts:
                    sts.close()

                if attempt < retries:
                    time.sleep(interval)

        raise ConnectionError(
            f"Failed to connect to AWS platform '{self.platform_name}': {last_error}"
        ) from last_error

    def close(self):
        if self._ec2:
            self._ec2.close()

        if self._sts:
            self._sts.close()

        self._session = None
        self._ec2 = None
        self._sts = None
        self._account = None

    def get_convec_global_id(self, resource) -> str:
        if not hasattr(resource, "id"):
            raise ValueError(f'Failed to generate global id for {resource}, since it has no attribute "id"')
        if not (resource_type := AWSConverter.convert_resource_type(resource)):
            raise ValueError(f'Failed to generate global id for {resource}, since it has no resource type')
        return f"aws:{self.platform_name}:{self.region_name}:{resource_type}/{resource.id}"

    def _paginate(self, operation: str, result_key: str, **filters) -> list[dict]:
        """
        EC2 Describe API pagination

        operation: Boto3 paginator operation name
        result_key: Key of resource list in API Response
        """
        paginator = self.ec2.get_paginator(operation)

        result = []

        for page in paginator.paginate(**filters):
            result.extend(page.get(result_key, []))

        return result

    def _add_aws_resource_fields(self, resource):
        resource.platform_name = self._platform_name
        resource.account_id = self._account.id
        resource.region_name = self._region_name
        resource.partition = self._partition

        # ARN: "arn:{partition}:ec2:{region_name}:{account.id}:instance/{resource_id}"
        # AWS Partition: aws
        # Service Type: ec2
        # Region: ap-southeast-1
        # AWS Account ID: 123456789012
        # Resource Type and ID: instance/...
        service_type = AWSConverter.convert_service_type(resource)
        resource_type = AWSConverter.convert_resource_type(resource)
        if service_type and resource_type:
            resource.arn = (
                f"arn"
                f":{self.partition}"
                f":{service_type}"
                f":{self.region_name}"
                f":{self.account.id}"
                f":{resource_type}"
                f"/{resource.id}"
            )

        return resource

    # ------------------------------------------------------------------
    # Instance
    # ------------------------------------------------------------------

    def list_instances(self, **filters) -> list[Instance]:
        items = self._paginate("describe_instances", "Reservations", **filters)

        instances = []

        for reservation in items:
            for item in reservation.get("Instances", []):
                instance = AWSConverter.convert_instance(item)
                instance = self._add_aws_resource_fields(instance)
                instances.append(instance)

        return instances

    def find_instance(self, instance_id: str) -> Instance | None:
        response = self.ec2.describe_instances(InstanceIds=[instance_id],)
        instances = AWSConverter.convert_instances(response)
        instances = [self._add_aws_resource_fields(x) for x in instances]
        return instances[0] if instances else None

    # ------------------------------------------------------------------
    # Instance Type
    # ------------------------------------------------------------------

    def list_instance_types(self, **filters) -> list[InstanceType]:
        items = self._paginate("describe_instance_types", "InstanceTypes", **filters)
        instance_types = [AWSConverter.convert_instance_type(item) for item in items]
        instance_types = [self._add_aws_resource_fields(x) for x in instance_types]
        return instance_types

    def find_instance_type(self, instance_type: str) -> InstanceType | None:
        response = self.ec2.describe_instance_types(InstanceTypes=[instance_type])
        items = response.get("InstanceTypes", [])
        if not items:
            return None
        instance_type = AWSConverter.convert_instance_type(items[0])
        instance_type = self._add_aws_resource_fields(instance_type)
        return instance_type

    # ------------------------------------------------------------------
    # Network Interface
    # ------------------------------------------------------------------

    def list_network_interfaces(self, **filters) -> list[NetworkInterface]:
        items = self._paginate("describe_network_interfaces", "NetworkInterfaces", **filters,)
        network_interfaces = [AWSConverter.convert_network_interface(item) for item in items]
        network_interfaces = [self._add_aws_resource_fields(x) for x in network_interfaces]
        return network_interfaces

    def find_network_interface(self, network_interface_id: str) -> NetworkInterface | None:
        response = self.ec2.describe_network_interfaces(NetworkInterfaceIds=[network_interface_id])
        items = response.get("NetworkInterfaces", [])
        if not items:
            return None
        network_interface = AWSConverter.convert_network_interface(items[0])
        network_interface = self._add_aws_resource_fields(network_interface)
        return network_interface

    # ------------------------------------------------------------------
    # VPC
    # ------------------------------------------------------------------

    def list_vpcs(self, **filters) -> list[VPC]:
        items = self._paginate("describe_vpcs", "Vpcs", **filters)
        vpcs = [AWSConverter.convert_vpc(item) for item in items]
        vpcs = [self._add_aws_resource_fields(x) for x in vpcs]
        return vpcs

    def find_vpc(self, vpc_id: str) -> VPC | None:
        response = self.ec2.describe_vpcs(VpcIds=[vpc_id],)
        items = response.get("Vpcs", [])
        if not items:
            return None
        vpc = AWSConverter.convert_vpc(items[0])
        vpc = self._add_aws_resource_fields(vpc)
        return vpc

    # ------------------------------------------------------------------
    # Volume
    # ------------------------------------------------------------------

    def list_volumes(self, **filters) -> list[Volume]:
        items = self._paginate("describe_volumes", "Volumes", **filters)
        volumes = [AWSConverter.convert_volume(item) for item in items]
        volumes = [self._add_aws_resource_fields(x) for x in volumes]
        return volumes

    def find_volume(self, volume_id: str) -> Volume | None:
        response = self.ec2.describe_volumes(VolumeIds=[volume_id])
        items = response.get("Volumes", [])
        if not items:
            return None
        volume = AWSConverter.convert_volume(items[0])
        volume = self._add_aws_resource_fields(volume)
        return volume
