import abc


class CloudProvider(abc.ABC):
    def __init__(self, platform_name: str, config: dict, credential: dict):
        self._platform_name = platform_name
        self._config = config or dict()
        self._credential = credential or dict()

    @abc.abstractmethod
    def connect(self, retries: int = 0, interval: float = 3) -> bool:
        raise NotImplementedError

    @abc.abstractmethod
    def close(self):
        raise NotImplementedError

    @abc.abstractmethod
    def get_convec_global_id(self, resource) -> str:
        raise NotImplementedError

    @property
    def platform_name(self) -> str:
        return self._platform_name

    def __hash__(self):
        return hash(self._platform_name)

    def __eq__(self, other):
        if not isinstance(other, CloudProvider):
            return NotImplemented
        return self._platform_name == other._platform_name
