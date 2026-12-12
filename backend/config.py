"""Central runtime configuration for the backend.

Every setting has a development default, so the backend runs with no
configuration at all. A setting can be overridden with an environment
variable (prefix SMART_HOME_). Values are validated when they are
loaded: an invalid value stops the backend at startup with a clear
ConfigError instead of failing later.

No .env file is read. The only secrets are the optional telemetry
device keys (SMART_HOME_DEVICE_API_KEY, SMART_HOME_SIMULATOR_API_KEY):
they have no default, are never logged and are hidden from repr().

Model file locations and model thresholds are deliberately NOT
configurable: they belong to the trained artifacts and stay in the
service modules (backend/services/*.py).
"""

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

# Project root (the folder that contains backend/)
PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Version reported by FastAPI and by GET /. Part of the API contract,
# so it is a constant, not an environment setting.
APP_VERSION = "1.0.0"

ENV_PREFIX = "SMART_HOME_"

VALID_ENVIRONMENTS = ("development", "production")
VALID_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

DEFAULTS = {
    "APP_NAME": "Adaptive Learning Green Smart Home API",
    "ENV": "development",
    "HOST": "127.0.0.1",
    "PORT": "8000",
    # Comma-separated. The dashboard is served from this origin.
    "CORS_ORIGINS": "http://127.0.0.1:5500",
    "LOG_LEVEL": "INFO",
    # Relative paths are resolved against the project root.
    "LOG_DIR": "logs",
    "LOG_FILE": "backend.log",
    "LOG_TO_FILE": "true",
    # SQLite database file. Relative paths are resolved against the
    # project root. The file is created at application startup, never
    # by importing a module.
    "DB_PATH": "data/smart_home.db",
    # Telemetry keys (secrets). No default: if neither is set, the
    # telemetry endpoint refuses every request (fails closed).
    # The key a request authenticates with decides its source:
    # DEVICE_API_KEY -> "esp32", SIMULATOR_API_KEY -> "simulated".
    "DEVICE_API_KEY": "",
    "SIMULATOR_API_KEY": "",
}

# Telemetry keys: long enough not to be guessed, and limited to
# characters that are safe in an HTTP header.
MIN_API_KEY_LENGTH = 16
MAX_API_KEY_LENGTH = 256

_TRUE = ("1", "true", "yes", "on")
_FALSE = ("0", "false", "no", "off")


class ConfigError(ValueError):
    """Raised when a configuration value is invalid."""


@dataclass(frozen=True)
class Settings:
    app_name: str
    environment: str
    host: str
    port: int
    cors_origins: tuple
    log_level: str
    log_dir: Path
    log_file: str
    log_to_file: bool
    db_path: Path
    # Secrets: excluded from repr() so they cannot leak into logs or
    # tracebacks that print the settings.
    device_api_key: str = field(default=None, repr=False)
    simulator_api_key: str = field(default=None, repr=False)

    @property
    def log_path(self):
        return self.log_dir / self.log_file


def _raw(env, name):
    value = env.get(ENV_PREFIX + name)
    if value is None or value.strip() == "":
        return DEFAULTS[name]
    return value.strip()


def _parse_port(value):
    try:
        port = int(value)
    except ValueError:
        raise ConfigError(
            f"{ENV_PREFIX}PORT must be a whole number, got {value!r}."
        ) from None
    if not 1 <= port <= 65535:
        raise ConfigError(
            f"{ENV_PREFIX}PORT must be between 1 and 65535, got {port}."
        )
    return port


def _parse_origin(origin):
    parts = urlsplit(origin)
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or parts.username
        or parts.password
    ):
        raise ConfigError(
            f"Invalid CORS origin {origin!r}: use scheme://host[:port], "
            "for example http://127.0.0.1:5500."
        )
    try:
        parts.port
    except ValueError:
        raise ConfigError(f"Invalid port in CORS origin {origin!r}.") from None
    # Browsers send the Origin header without a trailing slash
    return origin.rstrip("/")


def _parse_origins(value):
    items = [item.strip() for item in value.split(",") if item.strip()]
    if not items:
        raise ConfigError(f"{ENV_PREFIX}CORS_ORIGINS must not be empty.")
    if "*" in items:
        raise ConfigError(
            f"{ENV_PREFIX}CORS_ORIGINS must list exact origins; "
            "the wildcard '*' is not allowed."
        )
    origins = []
    for item in items:
        origin = _parse_origin(item)
        if origin not in origins:
            origins.append(origin)
    return tuple(origins)


def _parse_choice(name, value, choices, normalize):
    value = normalize(value)
    if value not in choices:
        raise ConfigError(
            f"{ENV_PREFIX}{name} must be one of {', '.join(choices)}; "
            f"got {value!r}."
        )
    return value


def _parse_bool(name, value):
    lowered = value.lower()
    if lowered in _TRUE:
        return True
    if lowered in _FALSE:
        return False
    raise ConfigError(
        f"{ENV_PREFIX}{name} must be true or false, got {value!r}."
    )


def _parse_log_file(value):
    if (
        Path(value).name != value
        or "/" in value
        or "\\" in value
        or value in (".", "..")
    ):
        raise ConfigError(
            f"{ENV_PREFIX}LOG_FILE must be a file name without a folder, "
            f"got {value!r}. Set the folder with {ENV_PREFIX}LOG_DIR."
        )
    return value


def _project_path(value):
    # Relative paths are resolved from the project root, not from the
    # current working directory.
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


def _parse_log_dir(value):
    return _project_path(value)


def _parse_db_path(value):
    name = f"{ENV_PREFIX}DB_PATH"
    if value.lower().startswith(":memory:") or value.lower().startswith(
        "file:"
    ):
        raise ConfigError(
            f"{name} must be a database file path; in-memory databases "
            "and URIs are not supported."
        )
    if value.endswith(("/", "\\")) or Path(value).name in ("", ".", ".."):
        raise ConfigError(
            f"{name} must end with a file name, got {value!r}."
        )
    path = _project_path(value)
    if path.is_dir():
        raise ConfigError(
            f"{name} points to an existing folder, not a file: {path}."
        )
    return path


def _parse_api_key(name, value):
    # Error messages never include the key itself.
    if value == "":
        return None
    if not MIN_API_KEY_LENGTH <= len(value) <= MAX_API_KEY_LENGTH:
        raise ConfigError(
            f"{ENV_PREFIX}{name} must be {MIN_API_KEY_LENGTH} to "
            f"{MAX_API_KEY_LENGTH} characters long."
        )
    if any(not 33 <= ord(char) <= 126 for char in value):
        raise ConfigError(
            f"{ENV_PREFIX}{name} may contain only printable ASCII "
            "characters without spaces."
        )
    return value


def _parse_api_keys(env):
    device_key = _parse_api_key("DEVICE_API_KEY", _raw(env, "DEVICE_API_KEY"))
    simulator_key = _parse_api_key(
        "SIMULATOR_API_KEY", _raw(env, "SIMULATOR_API_KEY")
    )
    if device_key is not None and device_key == simulator_key:
        raise ConfigError(
            f"{ENV_PREFIX}DEVICE_API_KEY and {ENV_PREFIX}SIMULATOR_API_KEY "
            "must be different, so the source of a submission is known."
        )
    return device_key, simulator_key


def load_settings(env=None):
    """Build validated Settings from environment variables.

    env defaults to os.environ; tests pass a plain dict.
    """
    if env is None:
        env = os.environ

    app_name = _raw(env, "APP_NAME")
    device_api_key, simulator_api_key = _parse_api_keys(env)

    return Settings(
        app_name=app_name,
        environment=_parse_choice(
            "ENV", _raw(env, "ENV"), VALID_ENVIRONMENTS, str.lower
        ),
        host=_raw(env, "HOST"),
        port=_parse_port(_raw(env, "PORT")),
        cors_origins=_parse_origins(_raw(env, "CORS_ORIGINS")),
        log_level=_parse_choice(
            "LOG_LEVEL", _raw(env, "LOG_LEVEL"), VALID_LOG_LEVELS, str.upper
        ),
        log_dir=_parse_log_dir(_raw(env, "LOG_DIR")),
        log_file=_parse_log_file(_raw(env, "LOG_FILE")),
        log_to_file=_parse_bool("LOG_TO_FILE", _raw(env, "LOG_TO_FILE")),
        db_path=_parse_db_path(_raw(env, "DB_PATH")),
        device_api_key=device_api_key,
        simulator_api_key=simulator_api_key,
    )
