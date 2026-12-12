"""Alert management: list stored anomaly events and acknowledge them.

An alert is a row of anomaly_events, written by telemetry when an
anomaly model flags a Fan or LED reading. Acknowledging an alert only
records that a person has reviewed it: it does not mean the appliance
was repaired, and it changes nothing else.

Storage (existing schema version 1, no migration):
* anomaly_events.acknowledged      0 or 1, default 0
* anomaly_events.acknowledged_at   NULL, or the UTC time of acknowledgement
* CHECK: acknowledged = 0 with acknowledged_at NULL, or
         acknowledged = 1 with acknowledged_at set
* index ix_anomaly_events_acknowledged_created (acknowledged, created_at)
The status therefore lives only in SQLite and survives restarts; there
is no in-memory copy.

Reads use the read-only connection and one read transaction (shared
with the history endpoints, history_service._read_page). The
acknowledgement is one write transaction (BEGIN IMMEDIATE) that changes
only acknowledged and acknowledged_at of one row, and only if it was not
acknowledged yet, so repeating it is safe. The SQL is fixed text with
named parameters.
"""

import logging
import sqlite3
from pathlib import Path

from backend.database import connect, transaction, utc_timestamp
from backend.services.history_service import (
    HistoryError,
    NO_LOWER_LIMIT,
    STATE_LABELS,
    _read_page
)

logger = logging.getLogger(__name__)


class AlertNotFound(HistoryError):
    status_code = 404
    detail = "Alert not found."


class AlertsUnavailable(HistoryError):
    status_code = 503
    detail = "Database unavailable."


class AcknowledgementFailed(HistoryError):
    status_code = 500
    detail = "Alert acknowledgement failed."


# ------------------------------------------------------------------
# SQL (fixed text; parameters only)
# ------------------------------------------------------------------

_ALERT_COLUMNS = """
    SELECT e.id AS event_id, r.device_id, a.appliance_name,
           e.created_at AS detected_at, r.id AS reading_id, r.sequence,
           r.source, a.state, a.power_w, e.anomaly_score, e.threshold,
           e.severity, e.acknowledged, e.acknowledged_at
"""

_ALERT_TABLES = """
    FROM anomaly_events e
    JOIN appliance_readings a ON a.id = e.appliance_reading_id
    JOIN sensor_readings r ON r.id = a.sensor_reading_id
"""

# The device is reached through the sensor reading (anomaly_events has
# no device column). created_at is the detection time: telemetry stores
# the reading's received_at there.
_ALERT_FILTERS = """
    WHERE (:device_id IS NULL OR r.device_id = :device_id)
      AND (:appliance_name IS NULL OR a.appliance_name = :appliance_name)
      AND (:acknowledged IS NULL OR e.acknowledged = :acknowledged)
      AND e.created_at >= :start_time
      AND e.created_at < :end_time
"""

ALERT_COUNT_SQL = f"SELECT COUNT(*) {_ALERT_TABLES} {_ALERT_FILTERS}"

# Newest first; the event id breaks ties between equal times.
ALERT_PAGE_SQL = f"""
    {_ALERT_COLUMNS} {_ALERT_TABLES} {_ALERT_FILTERS}
    ORDER BY e.created_at DESC, e.id DESC
    LIMIT :limit OFFSET :offset
"""

ALERT_BY_ID_SQL = f"""
    {_ALERT_COLUMNS} {_ALERT_TABLES}
    WHERE e.id = :event_id
"""

# Changes two columns of one row, and only an unacknowledged one
ACKNOWLEDGE_SQL = """
    UPDATE anomaly_events
    SET acknowledged = 1, acknowledged_at = :acknowledged_at
    WHERE id = :event_id AND acknowledged = 0
"""

READ_SQL = (ALERT_COUNT_SQL, ALERT_PAGE_SQL, ALERT_BY_ID_SQL)


# ------------------------------------------------------------------
# Items
# ------------------------------------------------------------------

def _alert_item(row):
    acknowledged = bool(row["acknowledged"])
    return {
        "event_id": row["event_id"],
        "device_id": row["device_id"],
        "appliance_name": row["appliance_name"],
        "detected_at": row["detected_at"],
        "reading_id": row["reading_id"],
        "sequence": row["sequence"],
        "source": row["source"],
        "state": STATE_LABELS[row["state"]],
        "power_w": row["power_w"],
        "anomaly_score": row["anomaly_score"],
        "threshold": row["threshold"],
        "severity": row["severity"],
        "status": "acknowledged" if acknowledged else "unacknowledged",
        "acknowledged": acknowledged,
        "acknowledged_at": row["acknowledged_at"],
    }


# ------------------------------------------------------------------
# Operations
# ------------------------------------------------------------------

def list_alerts(db_path, device_id, appliance_name, acknowledged,
                start_time, end_time, limit, offset):
    """Return (items, total). Raises DeviceNotFound (404) for a
    well-formed but unregistered device_id, HistoryUnavailable (503)."""
    params = {
        "device_id": device_id,
        "appliance_name": appliance_name,
        "acknowledged": None if acknowledged is None else int(acknowledged),
        "start_time": NO_LOWER_LIMIT if start_time is None else start_time,
        "end_time": end_time,
        "limit": limit,
        "offset": offset,
    }
    return _read_page(db_path, ALERT_COUNT_SQL, ALERT_PAGE_SQL, params,
                      _alert_item, device_id)


def acknowledge_alert(db_path, event_id):
    """Mark one alert as acknowledged. Returns (item, already), where
    already is True when it had been acknowledged before (nothing is
    changed then). Raises AlertNotFound (404) or AlertsUnavailable (503).
    """
    # connect() would create a missing database file
    if not Path(db_path).is_file():
        logger.error("Alert database unavailable: file not found.")
        raise AlertsUnavailable()
    try:
        with connect(db_path) as conn:
            with transaction(conn):
                row = conn.execute(ALERT_BY_ID_SQL,
                                   {"event_id": event_id}).fetchone()
                if row is None:
                    raise AlertNotFound()
                if row["acknowledged"]:
                    return _alert_item(row), True
                changed = conn.execute(ACKNOWLEDGE_SQL, {
                    "event_id": event_id,
                    "acknowledged_at": utc_timestamp(),
                }).rowcount
                if changed != 1:
                    # Cannot happen inside BEGIN IMMEDIATE; never commit
                    # anything unexpected.
                    raise AcknowledgementFailed()
                row = conn.execute(ALERT_BY_ID_SQL,
                                   {"event_id": event_id}).fetchone()
                item = _alert_item(row)
    except sqlite3.OperationalError as error:
        # Locked past the busy timeout, or not initialized
        logger.error("Alert database unavailable: %s: %s",
                     type(error).__name__, error)
        raise AlertsUnavailable() from None
    logger.info("Alert acknowledged: event %d (%s %s).", event_id,
                item["device_id"], item["appliance_name"])
    return item, False
