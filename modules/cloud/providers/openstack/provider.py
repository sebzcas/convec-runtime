import openstack
import novaclient.client
import cinderclient.client
import time

from modules.cloud.providers.cloud_provider import CloudProvider
from modules.cloud.providers.openstack.converter import OpenStackConverter
from modules.cloud.providers.openstack.resource import Server, Hypervisor, Port, Flavor, Network, Volume, Project


class OpenStackProvider(CloudProvider):
    def __init__(self, platform_name: str, config: dict, credential: dict):
        super().__init__(platform_name, config, credential)

        self._conn: openstack.connection.Connection | None = None
        self._nova: novaclient.client.Client = None
        self._cinder: cinderclient.client.Client = None

    @property
    def conn(self) -> openstack.connection.Connection:
        if not self._conn:
            raise RuntimeError("OpenStack provider is not connected")
        return self._conn

    @property
    def nova(self) -> novaclient.client.Client:
        if self._nova is None:
            raise RuntimeError("OpenStack provider is not connected")
        return self._nova

    @property
    def cinder(self) -> cinderclient.client.Client:
        if self._cinder is None:
            raise RuntimeError("OpenStack provider is not connected")
        return self._cinder

    @staticmethod
    def new_novaclient(session) -> novaclient.client.Client:
        return novaclient.client.Client(
            version=2,
            session=session
        )

    @staticmethod
    def new_cinderclient(session) -> cinderclient.client.Client:
        return cinderclient.client.Client(
            version=3,
            session=session
        )

    @property
    def is_connected(self) -> bool:
        return self._conn is not None

    def connect(self, retries: int = 0, interval: float = 3) -> bool:
        if self.is_connected:
            return True

        endpoint = self._config.get("endpoint") or self._credential.get("auth_url")
        if not endpoint:
            raise ValueError("OpenStack endpoint is required")

        verify_ssl = self._config.get("verify_ssl", True)
        cacert_path = self._config.get("cacert_path")

        verify = cacert_path if cacert_path else verify_ssl

        connection_config = {
            "auth": {
                "auth_url": endpoint,
                "username": self._credential.get("username"),
                "password": self._credential.get("password"),
                "project_id": self._config.get("project_id"),
                "project_name": self._config.get("project_name"),
                "user_domain_name": self._config.get("user_domain_name", "Default"),
                "project_domain_name": self._config.get("project_domain_name", "Default"),
            },
            "region_name": self._config.get("region_name"),
            "identity_interface": self._config.get("identity_interface", "public"),
            "verify": verify,
        }

        if self._config.get("compute_api_version"):
            connection_config["compute_api_version"] = self._config["compute_api_version"]

        last_error = None

        for attempt in range(retries + 1):
            conn = None

            try:
                conn = openstack.connection.Connection(**connection_config)
                conn.authorize()

                nova = self.new_novaclient(conn.session)
                cinder = self.new_cinderclient(conn.session)

                self._conn = conn
                self._nova = nova
                self._cinder = cinder
                return True

            except Exception as e:
                last_error = e

                if conn:
                    conn.close()

                if attempt < retries:
                    time.sleep(interval)

        raise ConnectionError(
            f"Failed to connect to OpenStack platform '{self.platform_name}': {last_error}"
        ) from last_error

    def close(self):
        if self._conn:
            self._conn.close()
            self._conn = None
            self._nova = None
            self._cinder = None

    def get_convec_global_id(self, resource) -> str:
        if not hasattr(resource, "id"):
            raise ValueError(f'Failed to generate global id for {resource}, since it has no attribute "id"')
        if not (resource_type := OpenStackConverter.convert_resource_type(resource)):
            raise ValueError(f'Failed to generate global id for {resource}, since it has no resource type')
        return f"aws:{self.platform_name}:{resource_type}/{resource.id}"

    # ------------------------------------------------------------------
    # Server
    # ------------------------------------------------------------------

    def list_servers(self, **filters) -> list[Server]:
        items = self.conn.compute.servers(**filters)

        result = []

        for item in items:
            server = OpenStackConverter.convert_server(item.toDict(), platform_name=self.platform_name)
            result.append(server)

        return result

    def find_server(self, server_id_or_name: str) -> Server | None:
        item = self.conn.compute.find_server(server_id_or_name)
        if not item:
            return None
        return OpenStackConverter.convert_server(item.toDict(), platform_name=self.platform_name)

    # ------------------------------------------------------------------
    # Hypervisor
    # ------------------------------------------------------------------

    def list_hypervisors(self) -> list[Hypervisor]:
        az_map = dict()
        for aggregate in self._conn.list_aggregates():
            for hypervisor_hostname in aggregate.hosts:
                az_map[hypervisor_hostname] = aggregate.name

        hypervisors = []
        for item in self.conn.compute.hypervisors(details=True):
            hypervisor = OpenStackConverter.convert_hypervisor(item.toDict(), platform_name=self.platform_name)
            hypervisor.az = az_map.get(hypervisor.name)
            hypervisors.append(hypervisor)

        return hypervisors

    def find_hypervisor(self, hostname: str) -> Hypervisor | None:
        item = self.conn.compute.find_hypervisor(hostname)
        if not item:
            return None

        hypervisor = OpenStackConverter.convert_hypervisor(item.toDict())
        for aggregate in self._conn.list_aggregates():
            for hypervisor_hostname in aggregate.hosts:
                if hypervisor_hostname == hostname:
                    hypervisor.az = aggregate.name
                    break

        return hypervisor

    # ------------------------------------------------------------------
    # Network Interface / Port
    # ------------------------------------------------------------------

    def list_network_interfaces(self, **filters) -> list[Port]:
        items = self.conn.network.ports(**filters)
        return [OpenStackConverter.convert_port(item.toDict()) for item in items]

    def get_network_interface(self, port_id: str) -> Port | None:
        item = self.conn.network.get_port(port_id)
        if not item:
            return None
        return OpenStackConverter.convert_port(item.toDict())

    # ------------------------------------------------------------------
    # Server Type / Flavor
    # ------------------------------------------------------------------

    def list_server_types(self, **filters) -> list[Flavor]:
        items = self.conn.compute.flavors(**filters)
        return [OpenStackConverter.convert_flavor(item.toDict()) for item in items]

    def get_server_type(self, flavor_id: str) -> Flavor | None:
        item = self.conn.compute.get_flavor(flavor_id)
        if not item:
            return None
        return OpenStackConverter.convert_flavor(item.toDict())

    # ------------------------------------------------------------------
    # Network
    # ------------------------------------------------------------------

    def list_networks(self, **filters) -> list[Network]:
        items = self.conn.network.networks(**filters)
        return [OpenStackConverter.convert_network(item.toDict()) for item in items]

    def get_network(self, network_id: str) -> Network | None:
        item = self.conn.network.get_network(network_id)
        if not item:
            return None
        return OpenStackConverter.convert_network(item.toDict())

    # ------------------------------------------------------------------
    # Volume
    # ------------------------------------------------------------------

    def list_volumes(self, **filters) -> list[Volume]:
        items = self.conn.block_storage.volumes(**filters)

        result = []

        for item in items:
            volume = OpenStackConverter.convert_volume(item.toDict(), platform_name=self.platform_name)
            result.append(volume)

        return result

    def get_volume(self, volume_id: str) -> Volume | None:
        item = self.conn.block_storage.get_volume(volume_id)
        if not item:
            return None
        return OpenStackConverter.convert_volume(item.toDict(), platform_name=self.platform_name)

    # ------------------------------------------------------------------
    # Project
    # ------------------------------------------------------------------

    def list_projects(self, **filters) -> list[Project]:
        items = self.conn.identity.projects(**filters)
        return [OpenStackConverter.convert_project(item.toDict()) for item in items]

    def find_project(self, project_id_or_name: str) -> Project | None:
        if not (project := self._conn.identity.find_project(project_id_or_name)):
            return None
        return OpenStackConverter.convert_project(project.to_dict())
