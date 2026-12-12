"""Centralized configuration and logging setup."""

from __future__ import annotations

import logging
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(env_path: Path) -> None:
    """Load simple KEY=VALUE pairs from .env without overriding existing env vars."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv(BASE_DIR / ".env")


def _resolve_dir(env_key: str, default_rel: str) -> Path:
    raw = os.getenv(env_key, default_rel)
    p = Path(raw)
    return p if p.is_absolute() else (BASE_DIR / p)


INPUT_DIR = _resolve_dir("JOB_AUTOMATION_INPUT_DIR", "Input")
OUTPUT_DIR = _resolve_dir("JOB_AUTOMATION_OUTPUT_DIR", "output")
DB_PATH = _resolve_dir("JOB_AUTOMATION_DB_PATH", "output/job_automation.db")
LOG_DIR = OUTPUT_DIR / "logs"

HTTP_TIMEOUT = int(os.getenv("JOB_AUTOMATION_HTTP_TIMEOUT", "15"))
RATE_LIMIT_SECONDS = float(os.getenv("JOB_AUTOMATION_RATE_LIMIT_SECONDS", "1.0"))
USER_AGENT = os.getenv(
    "JOB_AUTOMATION_USER_AGENT",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
)


def setup_logging(name: str = "job_automation") -> logging.Logger:
    """Configure console + file logging with consistent formatting."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    level_name = os.getenv("JOB_AUTOMATION_LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)

    logger = logging.getLogger(name)
    if logger.handlers:
        return logger

    logger.setLevel(level)
    fmt = logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(fmt)
    logger.addHandler(stream_handler)

    file_handler = logging.FileHandler(LOG_DIR / "platform.log", encoding="utf-8")
    file_handler.setFormatter(fmt)
    logger.addHandler(file_handler)

    return logger
