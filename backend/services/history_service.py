"""Read-only history queries for the monitoring endpoints.

Everything here only reads: each call opens a read-only connection
(database.connect_readonly: URI mode=ro and PRAGMA query_only), runs a
COUNT and a page query in one read transaction (so both see the same
committed data) and closes the connection. The SQL is fixed text with
named parameters; no value is ever put into the SQL itself.

Device isolation: every history query filters on
sensor_readings.device_id. Predictions, appliance readings and anomaly
events have no device column of their own and are reached only through
their sensor reading, so a row of another device cannot be returned.

Time axis: sensor_readings.received_at (server time, stored as
YYYY-MM-DDTHH:MM:SS.fffZ). Telemetry writes the same value into the
prediction, appliance and anomaly rows of a reading. Every stored value
has the same format, so comparing the text compares the times.

Ordering (newest first, fully deterministic):
* readings: received_at DESC, id DESC
* appliances and anomalies: received_at DESC, reading id DESC,
  appliance_name ASC
* devices: device_id ASC

Indexes used (Task 13A query plans): ix_sensor_readings_device_received
for the device and time range (also gives the order), and the unique
indexes on appliance_readings (sensor_reading_id, appliance_name) and
anomaly_events (appliance_reading_id) for the joins.
"""

import logging
import sqlite3

from backend.database import connect_readonly

logger = logging.getLogger(__name__)

# Lower limit used when no start_time is given: every stored timestamp
# is a non-empty text, and text >= '' is always true. This keeps one
# fixed query per endpoint instead of building SQL from pieces.
NO_LOWER_LIMIT = ""

# An absent anomaly event means "no anomaly event was stored", not
# "confirmed normal": the appliance endpoint therefore has no anomaly
# field at all.
STATE_LABELS = {0: "OFF", 1: "ON"}


class HistoryError(Exception):
    """An expected failure with an HTTP status and a safe message."""
    status_code = 500
    detail = "History query failed."


class DeviceNotFound(HistoryError):
    status_code = 404
    detail = "Device not found."


class HistoryUnavailable(HistoryError):
    status_code = 503
    detail = "Database unavailable."


# ------------------------------------------------------------------
# SQL (fixed text; parameters only)
# ------------------------------------------------------------------

DEVICE_EXISTS_SQL = "SELECT 1 FROM devices WHERE device_id = :device_id"

DEVICE_COUNT_SQL = "SELECT COUNT(*) FROM devices"
DEVICE_PAGE_SQL = """
    SELECT device_id, device_type, name, created_at, last_seen_at
    FROM devices
    ORDER BY device_id ASC
    LIMIT :limit OFFSET :offset
"""

_READING_RANGE = """
    r.device_id = :device_id
    AND r.received_at >= :start_time
    AND r.received_at < :end_time
"""

READING_COUNT_SQL = f"""
    SELECT COUNT(*) FROM sensor_readings r
    WHERE {_READING_RANGE}
"""

ENVIRONMENT_PAGE_SQL = f"""
    SELECT r.id AS reading_id, r.sequence, r.received_at,
           r.device_timestamp, r.source,
           r.temperature, r.humidity, r.light, r.co2
    FROM sensor_readings r
    WHERE {_READING_RANGE}
    ORDER BY r.received_at DESC, r.id DESC
    LIMIT :limit OFFSET :offset
"""

# Every reading stored by telemetry has exactly one prediction; the
# count joins anyway, so total always matches the rows a page can hold.
OCCUPANCY_COUNT_SQL = f"""
    SELECT COUNT(*) FROM sensor_readings r
    JOIN occupancy_predictions p ON p.sensor_reading_id = r.id
    WHERE {_READING_RANGE}
"""

OCCUPANCY_PAGE_SQL = f"""
    SELECT r.id AS reading_id, r.sequence, r.received_at, r.source,
           p.predicted_status, p.occupancy_probability, p.threshold
    FROM sensor_readings r
    JOIN occupancy_predictions p ON p.sensor_reading_id = r.id
    WHERE {_READING_RANGE}
    ORDER BY r.received_at DESC, r.id DESC
    LIMIT :limit OFFSET :offset
"""

_APPLIANCE_FILTER = """
    AND (:appliance_name IS NULL OR a.appliance_name = :appliance_name)
"""

APPLIANCE_COUNT_SQL = f"""
    SELECT COUNT(*) FROM sensor_readings r
    JOIN appliance_readings a ON a.sensor_reading_id = r.id
    WHERE {_READING_RANGE} {_APPLIANCE_FILTER}
"""

APPLIANCE_PAGE_SQL = f"""
    SELECT a.id AS appliance_reading_id, r.id AS reading_id, r.sequence,
           r.received_at, r.source, a.appliance_name, a.state, a.power_w
    FROM sensor_readings r
    JOIN appliance_readings a ON a.sensor_reading_id = r.id
    WHERE {_READING_RANGE} {_APPLIANCE_FILTER}
    ORDER BY r.received_at DESC, r.id DESC, a.appliance_name ASC
    LIMIT :limit OFFSET :offset
"""

ANOMALY_COUNT_SQL = f"""
    SELECT COUNT(*) FROM sensor_readings r
    JOIN appliance_readings a ON a.sensor_reading_id = r.id
    JOIN anomaly_events e ON e.appliance_reading_id = a.id
    WHERE {_READING_RANGE} {_APPLIANCE_FILTER}
"""

ANOMALY_PAGE_SQL = f"""
    SELECT e.id AS event_id, a.id AS appliance_reading_id,
           r.id AS reading_id, r.sequence, r.received_at, r.source,
           a.appliance_name, a.state, a.power_w,
           e.anomaly_score, e.threshold, e.severity
    FROM sensor_readings r
    JOIN appliance_readings a ON a.sensor_reading_id = r.id
    JOIN anomaly_events e ON e.appliance_reading_id = a.id
    WHERE {_READING_RANGE} {_APPLIANCE_FILTER}
    ORDER BY r.received_at DESC, r.id DESC, a.appliance_name ASC
    LIMIT :limit OFFSET :offset
"""

# Every statement this module can run (tests check they only read)
ALL_SQL = (
    DEVICE_EXISTS_SQL, DEVICE_COUNT_SQL, DEVICE_PAGE_SQL,
    READING_COUNT_SQL, ENVIRONMENT_PAGE_SQL,
    OCCUPANCY_COUNT_SQL, OCCUPANCY_PAGE_SQL,
    APPLIANCE_COUNT_SQL, APPLIANCE_PAGE_SQL,
    ANOMALY_COUNT_SQL, ANOMALY_PAGE_SQL,
)


# ------------------------------------------------------------------
# Item formats (only the fields the API documents)
# ------------------------------------------------------------------

def _environment_item(row):
    return {
        "reading_id": row["reading_id"],
        "sequence": row["sequence"],
        "received_at": row["received_at"],
        "device_timestamp": row["device_timestamp"],
        "source": row["source"],
        "temperature": row["temperature"],
        "humidity": row["humidity"],
        "light": row["light"],
        "co2": row["co2"],
    }


def _occupancy_item(row):
    # model_name (the internal model file name) is not exposed
    return {
        "reading_id": row["reading_id"],
        "sequence": row["sequence"],
        "received_at": row["received_at"],
        "source": row["source"],
        "status": row["predicted_status"],
        "probability": row["occupancy_probability"],
        "threshold": row["threshold"],
    }


def _appliance_item(row):
    return {
        "appliance_reading_id": row["appliance_reading_id"],
        "reading_id": row["reading_id"],
        "sequence": row["sequence"],
        "received_at": row["received_at"],
        "source": row["source"],
        "appliance_name": row["appliance_name"],
        "state": STATE_LABELS[row["state"]],
        "power_w": row["power_w"],
    }


def _anomaly_item(row):
    # The stored description only restates score and threshold.
    # Acknowledgement is reported by GET /api/v1/alerts, not here.
    return {
        "event_id": row["event_id"],
        **_appliance_item(row),
        "anomaly_score": row["anomaly_score"],
        "threshold": row["threshold"],
        "severity": row["severity"],
    }


def _device_item(row):
    # devices.status is never maintained (always 'unknown'): not exposed
    return {
        "device_id": row["device_id"],
        "device_type": row["device_type"],
        "name": row["name"],
        "created_at": row["created_at"],
        "last_seen_at": row["last_seen_at"],
    }


# ------------------------------------------------------------------
# Queries
# ------------------------------------------------------------------

def _read_page(db_path, count_sql, page_sql, params, to_item,
               device_id=None):
    """Run COUNT and page query in one read transaction.
    Returns (items, total)."""
    try:
        with connect_readonly(db_path) as conn:
            # A deferred read transaction: both queries see one snapshot
            # (on an error, closing the connection ends it).
            conn.execute("BEGIN")
            if device_id is not None and conn.execute(
                    DEVICE_EXISTS_SQL, {"device_id": device_id}
            ).fetchone() is None:
                raise DeviceNotFound()
            total = conn.execute(count_sql, params).fetchone()[0]
            rows = conn.execute(page_sql, params).fetchall()
            conn.execute("COMMIT")
    except sqlite3.OperationalError as error:
        # Missing file, locked past the timeout, or not initialized.
        # The SQLite message names no request values.
        logger.error("History database unavailable: %s: %s",
                     type(error).__name__, error)
        raise HistoryUnavailable() from None
    return [to_item(row) for row in rows], total


def list_devices(db_path, limit, offset):
    return _read_page(db_path, DEVICE_COUNT_SQL, DEVICE_PAGE_SQL,
                      {"limit": limit, "offset": offset}, _device_item)


def _history_params(device_id, start_time, end_time, limit, offset,
                    appliance_name=None):
    return {
        "device_id": device_id,
        "start_time": NO_LOWER_LIMIT if start_time is None else start_time,
        "end_time": end_time,
        "limit": limit,
        "offset": offset,
        "appliance_name": appliance_name,
    }


def environment_history(db_path, device_id, start_time, end_time,
                        limit, offset):
    params = _history_params(device_id, start_time, end_time, limit, offset)
    return _read_page(db_path, READING_COUNT_SQL, ENVIRONMENT_PAGE_SQL,
                      params, _environment_item, device_id)


def occupancy_history(db_path, device_id, start_time, end_time,
                      limit, offset):
    params = _history_params(device_id, start_time, end_time, limit, offset)
    return _read_page(db_path, OCCUPANCY_COUNT_SQL, OCCUPANCY_PAGE_SQL,
                      params, _occupancy_item, device_id)


def appliance_history(db_path, device_id, start_time, end_time,
                      limit, offset, appliance_name=None):
    params = _history_params(device_id, start_time, end_time, limit,
                             offset, appliance_name)
    return _read_page(db_path, APPLIANCE_COUNT_SQL, APPLIANCE_PAGE_SQL,
                      params, _appliance_item, device_id)


def anomaly_history(db_path, device_id, start_time, end_time,
                    limit, offset, appliance_name=None):
    params = _history_params(device_id, start_time, end_time, limit,
                             offset, appliance_name)
    return _read_page(db_path, ANOMALY_COUNT_SQL, ANOMALY_PAGE_SQL,
                      params, _anomaly_item, device_id)
