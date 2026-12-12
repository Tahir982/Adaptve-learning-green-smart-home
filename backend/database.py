"""SQLite persistence foundation (Python's built-in sqlite3 only).

Provides connections, transactions and the database schema. Nothing
here writes application data yet: telemetry ingestion, history and
alert endpoints are future work.

Design
------
* One database file (default data/smart_home.db, setting
  SMART_HOME_DB_PATH). Importing this module never creates it; it is
  created by initialize_database(), which the backend calls once at
  startup.
* A new connection per unit of work (connect()). No connection is
  shared between requests or threads; sqlite3's same-thread check stays
  on.
* Every connection enforces foreign keys, waits up to
  CONNECT_TIMEOUT_SECONDS for a lock instead of failing at once, and
  returns rows that can be read by column name.
* Connections run in autocommit mode; transaction() opens an explicit
  BEGIN IMMEDIATE ... COMMIT block and rolls back if anything fails.
* WAL journal mode (set by initialize_database, stored in the file):
  readers do not block the writer and the writer does not block
  readers, which suits one backend process with a few threads. WAL
  needs the database on a local disk (not a network share) and creates
  two companion files, <name>-wal and <name>-shm, while connections are
  open. It does not make several backend processes safe writers to the
  same file beyond SQLite's normal locking.
* Values are always passed as SQL parameters (?). The only SQL built
  from Python strings is the schema below, made from constants in this
  file, never from user input.

Timestamps are TEXT in UTC, format YYYY-MM-DDTHH:MM:SS[.fff]Z (see
utc_timestamp()). The schema rejects any other format and impossible
dates.

Deletion policy: every foreign key is ON DELETE RESTRICT and
ON UPDATE RESTRICT. A device, reading or appliance reading that history
refers to cannot be deleted or renamed; history is never removed as a
side effect. Removing history must be an explicit, deliberate delete of
the dependent rows first.

Known SQLite limitation: SQLite stores the float NaN as NULL. In
required columns this is rejected (NOT NULL), but in optional sensor
columns a NaN would be stored as "missing". Callers must therefore
validate readings before inserting them (the existing service
validators already reject NaN). Infinity is rejected by the schema.
"""

import logging
import math
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

# Seconds a connection waits for a locked database before failing.
# Also applied as SQLite's busy_timeout.
CONNECT_TIMEOUT_SECONDS = 5.0

SOURCES = ("esp32", "simulated", "dataset")
APPLIANCES = ("Fan", "LED")
DEVICE_TYPES = ("esp32", "simulator")
DEVICE_STATUSES = ("unknown", "online", "offline")
OCCUPANCY_STATUSES = ("Occupied", "Unoccupied")
SEVERITIES = ("info", "warning", "error", "critical")

TABLES = (
    "devices",
    "sensor_readings",
    "occupancy_predictions",
    "appliance_readings",
    "anomaly_events",
    "energy_readings",
    "energy_forecasts",
    "system_events",
    "schema_version",
)


class DatabaseError(RuntimeError):
    """Raised when the database cannot be used safely."""


# ------------------------------------------------------------------
# Timestamps
# ------------------------------------------------------------------

def utc_timestamp(moment=None):
    """Return a timestamp in the database format, e.g.
    2026-12-12T10:15:00.000Z. moment must be timezone-aware; the
    default is the current time."""
    if moment is None:
        moment = datetime.now(timezone.utc)
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("Timestamps must be timezone-aware.")
    moment = moment.astimezone(timezone.utc)
    return (
        moment.strftime("%Y-%m-%dT%H:%M:%S")
        + f".{moment.microsecond // 1000:03d}Z"
    )


# ------------------------------------------------------------------
# Schema (built only from the constants in this file)
# ------------------------------------------------------------------

_MAX_REAL = "1.7976931348623157e308"   # largest finite double
_NOW = "(strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))"
_DIGITS = "[0-9][0-9]"
_UTC_SECONDS = (
    f"{_DIGITS}{_DIGITS}-{_DIGITS}-{_DIGITS}T"
    f"{_DIGITS}:{_DIGITS}:{_DIGITS}"
)


def _one_of(column, values):
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def _finite(column, low=f"-{_MAX_REAL}"):
    # BETWEEN fails for +/-Infinity. NULL (and NaN, stored as NULL) is
    # handled by NOT NULL or by the caller.
    return f"{column} BETWEEN {low} AND {_MAX_REAL}"


def _utc(column):
    # Exact format, and a real calendar date: SQLite would turn
    # 2026-02-30 into 2026-03-02, so the normalized value must match.
    # "IS" (not "="): strftime() returns NULL for dates such as month 13,
    # and a CHECK whose result is NULL would pass. SQLite also accepts
    # hour 24 and returns it unchanged, so hours are checked separately.
    return (
        f"(({column} GLOB '{_UTC_SECONDS}Z' "
        f"OR {column} GLOB '{_UTC_SECONDS}.[0-9][0-9][0-9]Z') "
        f"AND substr({column}, 12, 2) < '24' "
        f"AND strftime('%Y-%m-%dT%H:%M:%S', {column}) "
        f"IS substr({column}, 1, 19))"
    )


def _nullable(check, column):
    return f"({column} IS NULL OR {check})"


def _not_blank(column):
    return f"length(trim({column})) > 0"


def _timestamp_column(column, required=True, default_now=False):
    parts = [column, "TEXT"]
    if required:
        parts.append("NOT NULL")
    if default_now:
        parts.append(f"DEFAULT {_NOW}")
    check = _utc(column) if required else _nullable(_utc(column), column)
    parts.append(f"CHECK {check}")
    return " ".join(parts)


def _references(table, column):
    return (
        f"REFERENCES {table}({column}) "
        "ON UPDATE RESTRICT ON DELETE RESTRICT"
    )


_SCHEMA_VERSION_TABLE = f"""
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY CHECK (version > 0),
    {_timestamp_column("applied_at", default_now=True)}
) STRICT
"""

_SCHEMA_V1 = [
    # A. Registered ESP32 devices and the simulator
    f"""
    CREATE TABLE devices (
        id INTEGER PRIMARY KEY,
        device_id TEXT NOT NULL UNIQUE
            CHECK ({_not_blank("device_id")} AND length(device_id) <= 64),
        name TEXT NOT NULL CHECK ({_not_blank("name")}),
        device_type TEXT NOT NULL
            CHECK ({_one_of("device_type", DEVICE_TYPES)}),
        status TEXT NOT NULL DEFAULT 'unknown'
            CHECK ({_one_of("status", DEVICE_STATUSES)}),
        {_timestamp_column("created_at", default_now=True)},
        {_timestamp_column("last_seen_at", required=False)}
    ) STRICT
    """,
    # B. Environmental readings from a device or the simulator
    f"""
    CREATE TABLE sensor_readings (
        id INTEGER PRIMARY KEY,
        device_id TEXT NOT NULL {_references("devices", "device_id")},
        sequence INTEGER CHECK (sequence IS NULL OR sequence >= 0),
        temperature REAL
            CHECK ({_nullable(_finite("temperature", "-273.15"),
                              "temperature")}),
        humidity REAL
            CHECK (humidity IS NULL OR humidity BETWEEN 0 AND 100),
        light REAL CHECK ({_nullable(_finite("light", "0"), "light")}),
        co2 REAL CHECK ({_nullable(_finite("co2", "0"), "co2")}),
        {_timestamp_column("device_timestamp", required=False)},
        {_timestamp_column("received_at", default_now=True)},
        source TEXT NOT NULL CHECK ({_one_of("source", SOURCES)})
    ) STRICT
    """,
    # C. Occupancy model results for a sensor reading
    f"""
    CREATE TABLE occupancy_predictions (
        id INTEGER PRIMARY KEY,
        sensor_reading_id INTEGER NOT NULL
            {_references("sensor_readings", "id")},
        predicted_status TEXT NOT NULL
            CHECK ({_one_of("predicted_status", OCCUPANCY_STATUSES)}),
        occupancy_probability REAL NOT NULL
            CHECK (occupancy_probability BETWEEN 0 AND 1),
        threshold REAL NOT NULL CHECK (threshold BETWEEN 0 AND 1),
        model_name TEXT NOT NULL CHECK ({_not_blank("model_name")}),
        {_timestamp_column("created_at", default_now=True)},
        -- Same rule as OccupancyPredictionService: occupied when
        -- probability >= threshold
        CHECK (
            (predicted_status = 'Occupied'
                AND occupancy_probability >= threshold)
            OR (predicted_status = 'Unoccupied'
                AND occupancy_probability < threshold)
        )
    ) STRICT
    """,
    # D. Fan and LED measurements. State and power are independent:
    # zero power does not imply OFF, and the schema does not assume it.
    f"""
    CREATE TABLE appliance_readings (
        id INTEGER PRIMARY KEY,
        sensor_reading_id INTEGER NOT NULL
            {_references("sensor_readings", "id")},
        appliance_name TEXT NOT NULL
            CHECK ({_one_of("appliance_name", APPLIANCES)}),
        state INTEGER NOT NULL CHECK (state IN (0, 1)),
        power_w REAL NOT NULL CHECK ({_finite("power_w", "0")}),
        {_timestamp_column("device_timestamp", required=False)},
        {_timestamp_column("received_at", default_now=True)},
        UNIQUE (sensor_reading_id, appliance_name)
    ) STRICT
    """,
    # E. Detected anomalies, linked to the reading that triggered them
    f"""
    CREATE TABLE anomaly_events (
        id INTEGER PRIMARY KEY,
        appliance_reading_id INTEGER NOT NULL UNIQUE
            {_references("appliance_readings", "id")},
        anomaly_score REAL NOT NULL CHECK ({_finite("anomaly_score")}),
        threshold REAL NOT NULL CHECK ({_finite("threshold")}),
        severity TEXT NOT NULL CHECK ({_one_of("severity", SEVERITIES)}),
        description TEXT,
        acknowledged INTEGER NOT NULL DEFAULT 0
            CHECK (acknowledged IN (0, 1)),
        {_timestamp_column("created_at", default_now=True)},
        {_timestamp_column("acknowledged_at", required=False)},
        -- Same rule as AnomalyDetectionService: anomaly when
        -- score >= threshold
        CHECK (anomaly_score >= threshold),
        CHECK (
            (acknowledged = 0 AND acknowledged_at IS NULL)
            OR (acknowledged = 1 AND acknowledged_at IS NOT NULL)
        )
    ) STRICT
    """,
    # F. Measured energy per interval. A missing sample is never counted
    # as zero: an interval with missing samples is stored with
    # is_partial = 1, or not stored.
    f"""
    CREATE TABLE energy_readings (
        id INTEGER PRIMARY KEY,
        device_id TEXT NOT NULL {_references("devices", "device_id")},
        appliance_name TEXT CHECK (
            appliance_name IS NULL
            OR {_one_of("appliance_name", APPLIANCES)}
        ),
        energy_wh REAL NOT NULL CHECK ({_finite("energy_wh", "0")}),
        {_timestamp_column("interval_start")},
        {_timestamp_column("interval_end")},
        is_partial INTEGER NOT NULL DEFAULT 0 CHECK (is_partial IN (0, 1)),
        source TEXT NOT NULL CHECK ({_one_of("source", SOURCES)}),
        {_timestamp_column("created_at", default_now=True)},
        CHECK (julianday(interval_end) > julianday(interval_start))
    ) STRICT
    """,
    # G. Energy model results. The current model was trained on
    # whole-house UCI data: rows here are whole-house forecasts, not
    # Fan/LED forecasts (there is deliberately no appliance column).
    f"""
    CREATE TABLE energy_forecasts (
        id INTEGER PRIMARY KEY,
        device_id TEXT {_references("devices", "device_id")},
        predicted_energy_wh REAL NOT NULL
            CHECK ({_finite("predicted_energy_wh", "0")}),
        horizon_minutes INTEGER NOT NULL CHECK (horizon_minutes > 0),
        model_name TEXT NOT NULL CHECK ({_not_blank("model_name")}),
        {_timestamp_column("created_at", default_now=True)}
    ) STRICT
    """,
    # H. System-level events (device online/offline, rejected data, ...)
    f"""
    CREATE TABLE system_events (
        id INTEGER PRIMARY KEY,
        device_id TEXT {_references("devices", "device_id")},
        event_type TEXT NOT NULL CHECK ({_not_blank("event_type")}),
        description TEXT,
        severity TEXT NOT NULL CHECK ({_one_of("severity", SEVERITIES)}),
        {_timestamp_column("created_at", default_now=True)}
    ) STRICT
    """,
    # Indexes for future history queries
    """
    CREATE UNIQUE INDEX ux_sensor_readings_device_sequence
        ON sensor_readings (device_id, sequence)
        WHERE sequence IS NOT NULL
    """,
    """
    CREATE INDEX ix_sensor_readings_device_received
        ON sensor_readings (device_id, received_at)
    """,
    """
    CREATE INDEX ix_occupancy_predictions_reading_created
        ON occupancy_predictions (sensor_reading_id, created_at)
    """,
    """
    CREATE INDEX ix_occupancy_predictions_created
        ON occupancy_predictions (created_at)
    """,
    """
    CREATE INDEX ix_appliance_readings_appliance_received
        ON appliance_readings (appliance_name, received_at)
    """,
    """
    CREATE INDEX ix_anomaly_events_created
        ON anomaly_events (created_at)
    """,
    """
    CREATE INDEX ix_anomaly_events_acknowledged_created
        ON anomaly_events (acknowledged, created_at)
    """,
    """
    CREATE UNIQUE INDEX ux_energy_readings_device_appliance_interval
        ON energy_readings (
            device_id, ifnull(appliance_name, ''), interval_start
        )
    """,
    """
    CREATE INDEX ix_energy_forecasts_device_created
        ON energy_forecasts (device_id, created_at)
    """,
    """
    CREATE INDEX ix_system_events_device_created
        ON system_events (device_id, created_at)
    """,
]

# Version -> statements that upgrade the schema to that version.
# A future change adds version 2 here; existing statements never change.
MIGRATIONS = {1: _SCHEMA_V1}

INDEXES = (
    "ux_sensor_readings_device_sequence",
    "ix_sensor_readings_device_received",
    "ix_occupancy_predictions_reading_created",
    "ix_occupancy_predictions_created",
    "ix_appliance_readings_appliance_received",
    "ix_anomaly_events_created",
    "ix_anomaly_events_acknowledged_created",
    "ux_energy_readings_device_appliance_interval",
    "ix_energy_forecasts_device_created",
    "ix_system_events_device_created",
)


# ------------------------------------------------------------------
# Connections and transactions
# ------------------------------------------------------------------

def _resolve_path(db_path):
    if db_path is None:
        # Imported here so that importing this module has no side
        # effects and reads no configuration.
        from backend.config import load_settings
        db_path = load_settings().db_path
    return Path(db_path)


def get_connection(db_path=None, timeout=CONNECT_TIMEOUT_SECONDS):
    """Open and configure a new connection. The caller must close it;
    prefer connect(), which does that automatically.

    Creates the parent folder (and the database file) if needed.
    """
    timeout = float(timeout)
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a positive number of seconds.")

    path = _resolve_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    # isolation_level=None: autocommit; transactions are explicit
    # (see transaction()).
    connection = sqlite3.connect(
        path, timeout=timeout, isolation_level=None
    )
    try:
        connection.row_factory = sqlite3.Row
        # PRAGMA values cannot be SQL parameters; this is an int
        # computed from a validated float.
        connection.execute(f"PRAGMA busy_timeout = {int(timeout * 1000)}")
        connection.execute("PRAGMA foreign_keys = ON")
        if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise DatabaseError(
                "SQLite foreign key enforcement could not be enabled."
            )
    except BaseException:
        connection.close()
        raise
    return connection


@contextmanager
def connect(db_path=None, timeout=CONNECT_TIMEOUT_SECONDS):
    """Context manager: a configured connection that is always closed."""
    connection = get_connection(db_path, timeout)
    try:
        yield connection
    finally:
        connection.close()


@contextmanager
def connect_readonly(db_path=None, timeout=CONNECT_TIMEOUT_SECONDS):
    """Context manager: a read-only connection that is always closed.

    Used by the history endpoints. Unlike connect(), it never creates
    the database file or its folder: a missing file raises
    sqlite3.OperationalError ("unable to open database file").

    Two protections:
    - URI mode=ro: SQLite opens the file read-only, so every write
      fails with "attempt to write a readonly database".
    - PRAGMA query_only = ON: a second check inside SQLite.
    Works with the WAL database: readers see the last committed data and
    neither block nor are blocked by the telemetry writer.
    """
    timeout = float(timeout)
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a positive number of seconds.")

    # as_uri() needs an absolute path and percent-encodes characters
    # such as spaces, "?" and "#" that would otherwise change the URI.
    uri = _resolve_path(db_path).resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(
        uri, uri=True, timeout=timeout, isolation_level=None
    )
    try:
        connection.row_factory = sqlite3.Row
        # PRAGMA values cannot be SQL parameters; this is an int
        # computed from a validated float.
        connection.execute(f"PRAGMA busy_timeout = {int(timeout * 1000)}")
        connection.execute("PRAGMA query_only = ON")
        if connection.execute("PRAGMA query_only").fetchone()[0] != 1:
            raise DatabaseError(
                "SQLite query_only mode could not be enabled."
            )
        yield connection
    finally:
        connection.close()


@contextmanager
def transaction(connection):
    """Run a block as one transaction: commit if it succeeds, roll back
    if it raises (the exception is re-raised)."""
    if connection.in_transaction:
        raise DatabaseError("A transaction is already open.")
    # IMMEDIATE takes the write lock at the start, so two writers wait
    # for each other (busy_timeout) instead of failing half-way.
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield connection
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    else:
        connection.execute("COMMIT")


# ------------------------------------------------------------------
# Initialization
# ------------------------------------------------------------------

def table_names(connection):
    rows = connection.execute(
        "SELECT name FROM sqlite_schema WHERE type = 'table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [row["name"] for row in rows]


def schema_version(connection):
    """Highest applied schema version, or 0 for an empty database."""
    if "schema_version" not in table_names(connection):
        return 0
    return connection.execute(
        "SELECT COALESCE(MAX(version), 0) FROM schema_version"
    ).fetchone()[0]


def initialize_database(db_path=None):
    """Create or upgrade the database schema. Safe to call repeatedly:
    versions already recorded in schema_version are not applied again.
    Returns the schema version. Raises on any failure, leaving the
    schema unchanged (each upgrade is a single transaction).
    """
    path = _resolve_path(db_path)
    logger.info("Initializing SQLite database: %s", path)

    with connect(path) as connection:
        journal_mode = connection.execute(
            "PRAGMA journal_mode = WAL"
        ).fetchone()[0]
        if str(journal_mode).lower() != "wal":
            logger.warning(
                "SQLite WAL mode not available (journal mode: %s).",
                journal_mode
            )

        with transaction(connection):
            connection.execute(_SCHEMA_VERSION_TABLE)
            current = schema_version(connection)

            if current > SCHEMA_VERSION:
                raise DatabaseError(
                    f"Database schema version {current} is newer than "
                    f"this backend supports ({SCHEMA_VERSION})."
                )

            for version in range(current + 1, SCHEMA_VERSION + 1):
                for statement in MIGRATIONS[version]:
                    connection.execute(statement)
                connection.execute(
                    "INSERT INTO schema_version (version) VALUES (?)",
                    (version,)
                )
                logger.info("Applied database schema version %d.", version)

        missing = sorted(set(TABLES) - set(table_names(connection)))
        if missing:
            raise DatabaseError(
                "Database is missing tables: " + ", ".join(missing)
            )

    logger.info(
        "Database ready: schema version %d, journal mode %s.",
        SCHEMA_VERSION, journal_mode
    )
    return SCHEMA_VERSION
