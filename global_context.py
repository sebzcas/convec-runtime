from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker, Session
from pathlib import Path
import tomllib
import redis


class GlobalContext:
    def __init__(self, env: str, worker_name: str, consumer_name: str, groups: list[str]):
        self.env = env
        self.worker_name = worker_name
        self.consumer_name = consumer_name
        self.groups = groups

        self.rootdir = Path(__file__).resolve().parent
        self.logdir = self.rootdir.parent / "control-runtime.logs"
        self.tmpdir = self.rootdir.parent / "control-runtime.tmp"

        self.config = self.load_config(env)

        self.db_engines: dict[str, Engine] = dict()
        self.db_sessions: dict[str, sessionmaker[Session]] = dict()

        self.redis_client = None

        self._init_database()
        self._init_redis()

    def load_config(self, env: str):
        config_path = self.rootdir / "conf" / f'{env}.toml'
        if not config_path.is_file():
            raise FileNotFoundError(f"Configuration file does not exist: {config_path}")

        with config_path.open("rb") as f:
            return tomllib.load(f)

    def _init_database(self):
        db_config = self.config["database"]
        host = db_config["host"]
        port = db_config["port"]
        user = db_config["user"]
        password = db_config["password"]

        db_names = ("convec_control", "convec_cloud")

        self.db_engines: dict[str, Engine] = {
            db_name: create_engine(
                url=f'postgresql+psycopg2://{user}:{password}@{host}:{port}/{db_name}',
                pool_size=db_config.get("pool_size", 50),
                max_overflow=db_config.get("max_overflow", 5),
                pool_timeout=db_config.get("pool_timeout", 30),
                pool_recycle=db_config.get("pool_recycle", 1800),
                pool_pre_ping=db_config.get("pool_pre_ping", True),
                connect_args={"connect_timeout": db_config.get("connect_timeout", 5)},
            ) for db_name in db_names
        }
        self.db_sessions: dict[str, sessionmaker[Session]] = {
            db_name: sessionmaker(
                bind=self.db_engines[db_name],
                expire_on_commit=False,
            ) for db_name in db_names
        }

    def _init_redis(self):
        redis_config = self.config["redis"]
        host = redis_config["host"]
        port = redis_config["port"]
        password = redis_config["password"]
        db = redis_config["db"]

        self.redis_client = redis.Redis(
            host=host, port=port, password=password, db=db,
            socket_timeout=redis_config.get("socket_timeout", 5),
            socket_connect_timeout=redis_config.get("socket_connect_timeout", 5),
            health_check_interval=redis_config.get("health_check_interval", 30),
            max_connections=redis_config.get("max_connections", 20),
            decode_responses=redis_config.get("decode_responses", False),
        )

    def close(self):
        for engine in self.db_engines.values():
            engine.dispose()

        if self.redis_client is not None:
            self.redis_client.close()


_global_context: GlobalContext | None = None


def init_global_context(env: str, worker_name: str, consumer_name: str, groups: list[str]) -> GlobalContext:
    global _global_context

    if _global_context is not None:
        raise RuntimeError("GlobalContext already initialized")

    _global_context = GlobalContext(env=env, worker_name=worker_name, consumer_name=consumer_name, groups=groups)
    return _global_context


def get_global_context() -> GlobalContext:
    if _global_context is None:
        raise RuntimeError("GlobalContext has not been initialized")
    return _global_context
