import dataclasses
import sys

from modules.cloud.providers.openstack.resource import Server as OpenStackServer, Hypervisor as OpenStackHypervisor
from modules.cloud.providers.aws.resource import Instance as AWSInstance
from orm.models.cloud import AssetServer


@dataclasses.dataclass
class UsageInfo:
    cpu_usage: float = 1
    mem_usage: float = 1
    mem_used: int = 0
    mem_total: int = sys.maxsize


@dataclasses.dataclass
class OSInfo:
    os_type: str = None
    os_version: str = None
    kernel_version: str = None


@dataclasses.dataclass
class BizInfo:
    priority: AssetServer.Priority = None
    landscape: AssetServer.Landscape = None
    name: str = None
    owner: str = None
    type: str = None
    status: str = None


ServerType = OpenStackServer | AWSInstance | OpenStackHypervisor


@dataclasses.dataclass
class EnrichedServer:
    resource: ServerType = None
    usage_info: UsageInfo = None
    os_info: OSInfo = None
    biz_info: BizInfo = None
