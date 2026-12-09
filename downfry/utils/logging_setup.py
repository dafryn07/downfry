import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


def get_logs_dir() -> Path:
    """Retorna el directorio de logs dentro de %APPDATA%/Downfry/logs."""
    return Path(os.getenv("APPDATA", Path.home())) / "Downfry" / "logs"


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    """Configura el logger raíz 'downfry' con rotación en archivo y consola en desarrollo."""
    logger = logging.getLogger("downfry")
    logger.setLevel(level)

    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    try:
        logs_dir = get_logs_dir()
        logs_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            logs_dir / "downfry.log",
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setLevel(level)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except Exception:
        pass

    if not getattr(sys, "frozen", False) and sys.stderr is not None:
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setLevel(level)
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)

    logger.propagate = False
    return logger


def get_logger(name: str = "downfry") -> logging.Logger:
    """Obtiene un sub-logger bajo la jerarquía 'downfry'."""
    if name == "downfry" or name.startswith("downfry."):
        return logging.getLogger(name)
    return logging.getLogger(f"downfry.{name}")
