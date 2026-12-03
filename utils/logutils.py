import logging
import logging.handlers

from pathlib import Path


class Logger:
    def __init__(
            self, name: str, level: int = logging.INFO, directory: Path = None, fmt: str = None,
            isolated: bool = True, to_file: bool = True, max_bytes: int = 10 * 1024 * 1024, backup_count: int = 5
    ):
        name = str(name).removesuffix(".log")

        if isolated:
            logger = logging.Logger(name)
        else:
            logger = logging.getLogger(name)

        logger.setLevel(level)
        logger.propagate = False

        if not logger.handlers:
            if not (directory := directory or (Path.cwd() / "logs")).exists():
                try:
                    directory.mkdir(parents=True, exist_ok=True)
                except FileExistsError:
                    ...

            formatter = logging.Formatter(fmt=fmt or "[%(asctime)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")

            sh = logging.StreamHandler()
            sh.setFormatter(formatter)
            logger.addHandler(sh)
            
            if to_file:
                filepath = directory / f"{name}.log"
                fh = logging.handlers.RotatingFileHandler(
                    filepath, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8")
                fh.setFormatter(formatter)
                logger.addHandler(fh)

        self._logger = logger
        self._level = level
        self._name = name
        self._directory = directory

    @property
    def logger(self) -> logging.Logger:
        return self._logger

    @property
    def name(self) -> str:
        return self._name

    @property
    def directory(self) -> Path:
        return self._directory

    def info(self, *args, sep: str = " ", **kwargs):
        self._logger.info(sep.join(map(str, args)), **kwargs)

    def error(self, *args, sep: str = " ", **kwargs):
        self._logger.info(sep.join(map(str, args)), **kwargs)

    def warning(self, *args, sep: str = " ", **kwargs):
        self._logger.warning(sep.join(map(str, args)), **kwargs)

    def debug(self, *args, sep: str = " ", **kwargs):
        self._logger.debug(sep.join(map(str, args)), **kwargs)

    def print(self, *args, sep: str = " ", **kwargs):
        if self._level == logging.INFO:
            return self.info(*args, sep=sep, **kwargs)
        elif self._level == logging.ERROR:
            return self.error(*args, sep=sep, **kwargs)
        elif self._level == logging.WARNING:
            return self.warning(*args, sep=sep, **kwargs)
        elif self._level == logging.DEBUG:
            return self.debug(*args, sep=sep, **kwargs)
        return self.info(*args, sep=sep, **kwargs)


class Cout:
    def __init__(self, *args, **kwargs):
        ...

    @staticmethod
    def info(*args, sep: str = " ", **kwargs):
        print("[INFO]", *args, sep=sep, **kwargs)

    @staticmethod
    def error(*args, sep: str = " ", **kwargs):
        print("[ERROR]", *args, sep=sep, **kwargs)

    @staticmethod
    def warning(*args, sep: str = " ", **kwargs):
        print("[WARNING]", *args, sep=sep, **kwargs)

    @staticmethod
    def debug(*args, sep: str = " ", **kwargs):
        print("[DEBUG]", *args, sep=sep, **kwargs)

    print = info
