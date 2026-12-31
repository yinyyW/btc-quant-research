import sys
from pathlib import Path

from loguru import logger


def setup_logger(level: str = "INFO", log_dir: str | Path = "logs") -> None:
    """Configure console and rotating-file application logging."""
    logger.remove()

    logger.add(
        sys.stderr,
        level=level,
        format=(
            "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
            "<level>{level: <8}</level> | "
            "{name}:{function}:{line} - {message}"
        ),
    )

    logger.add(
        Path(log_dir) / "app_{time:YYYY-MM-DD}.log",
        rotation="00:00",
        retention="14 days",
        level=level,
        encoding="utf-8",
    )
