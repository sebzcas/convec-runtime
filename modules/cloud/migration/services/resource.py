import enum

from modules.cloud.providers.openstack.resource import Server


class MigrationMode(enum.StrEnum):
    Series = "S"
    Parallel = "P"
    Allocation = "A"


class FailedServer(Server):
    def __init__(self, d: Server | dict):
        if isinstance(d, Server):
            Server.__init__(self, d.to_dict())
            d = d.to_dict()
        else:
            Server.__init__(self, d)
        self.failed_code: int = d.get("failed_code")
        self.failed_reason: str = d.get("failed_reason")

    def to_dict(self) -> dict:
        return {**super().to_dict(), "failed_code": self.failed_code, "failed_reason": self.failed_reason}
