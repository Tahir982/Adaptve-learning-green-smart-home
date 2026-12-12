"""Simulator settings from environment variables (no .env file).

| Variable                          | Default                  |
|-----------------------------------|--------------------------|
| SMART_HOME_SIMULATOR_API_KEY      | none (required to send)  |
| SMART_HOME_SIMULATOR_DEVICE_ID    | sim-room-01              |
| SMART_HOME_API_URL                | http://127.0.0.1:8000    |
| SMART_HOME_SIMULATOR_INTERVAL     | 2 (seconds)              |
| SMART_HOME_SIMULATOR_SEED         | 42                       |
| SMART_HOME_DB_PATH                | data/smart_home.db       |

SMART_HOME_SIMULATOR_API_KEY is the same variable the backend reads, so
one PowerShell window can configure both. SMART_HOME_DB_PATH is the
backend's database setting; the simulator only reads the file, to find
the device's last stored sequence number.

The key is never printed: it is excluded from repr() and error messages.
"""

import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_PREFIX = "SMART_HOME_"

DEFAULTS = {
    "SIMULATOR_DEVICE_ID": "sim-room-01",
    "API_URL": "http://127.0.0.1:8000",
    "SIMULATOR_INTERVAL": "2",
    "SIMULATOR_SEED": "42",
    "DB_PATH": "data/smart_home.db",
}

# Same rule as the backend's device_id field
DEVICE_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"

CONNECT_TIMEOUT_SECONDS = 3.0
READ_TIMEOUT_SECONDS = 10.0
MAX_ATTEMPTS = 3          # first try + 2 retries of the same payload
RETRY_DELAY_SECONDS = 1.0
MAX_INTERVAL_SECONDS = 3600.0


class SimulatorConfigError(ValueError):
    """An invalid or missing simulator setting."""


@dataclass(frozen=True)
class SimulatorConfig:
    api_url: str
    device_id: str
    interval: float
    seed: int
    db_path: Path
    connect_timeout: float = CONNECT_TIMEOUT_SECONDS
    read_timeout: float = READ_TIMEOUT_SECONDS
    max_attempts: int = MAX_ATTEMPTS
    api_key: str = field(default=None, repr=False)


def _raw(env, name):
    value = env.get(ENV_PREFIX + name)
    if value is None or value.strip() == "":
        return DEFAULTS.get(name)
    return value.strip()


def parse_device_id(value):
    if not isinstance(value, str) or not re.match(DEVICE_ID_PATTERN, value):
        raise SimulatorConfigError(
            "Device ID must be 1 to 64 characters: letters, digits, '-', "
            "'_' or '.', starting with a letter or digit."
        )
    return value


def parse_api_url(value):
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SimulatorConfigError(
            f"{ENV_PREFIX}API_URL must be an http:// or https:// address, "
            "for example http://127.0.0.1:8000."
        )
    if parts.username or parts.password or parts.query or parts.fragment:
        raise SimulatorConfigError(
            f"{ENV_PREFIX}API_URL must not contain a user name, query or "
            "fragment."
        )
    return value.rstrip("/")


def parse_interval(value):
    try:
        interval = float(value)
    except (TypeError, ValueError):
        interval = math.nan
    if not math.isfinite(interval) or not 0 <= interval <= MAX_INTERVAL_SECONDS:
        raise SimulatorConfigError(
            f"Interval must be a number of seconds from 0 to "
            f"{MAX_INTERVAL_SECONDS:g}."
        )
    return interval


def parse_seed(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        raise SimulatorConfigError("Seed must be a whole number.")


def parse_db_path(value):
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


def load_config(env=None, require_key=True):
    """Build validated settings. With require_key, a missing simulator
    key is an error (sending telemetry needs it)."""
    env = os.environ if env is None else env
    api_key = env.get(ENV_PREFIX + "SIMULATOR_API_KEY") or None
    if require_key and api_key is None:
        raise SimulatorConfigError(
            f"{ENV_PREFIX}SIMULATOR_API_KEY is not set. Set it to the same "
            "value as the backend's simulator key (see README, Simulator)."
        )
    return SimulatorConfig(
        api_url=parse_api_url(_raw(env, "API_URL")),
        device_id=parse_device_id(_raw(env, "SIMULATOR_DEVICE_ID")),
        interval=parse_interval(_raw(env, "SIMULATOR_INTERVAL")),
        seed=parse_seed(_raw(env, "SIMULATOR_SEED")),
        db_path=parse_db_path(_raw(env, "DB_PATH")),
        api_key=api_key,
    )
