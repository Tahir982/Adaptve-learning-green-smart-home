"""Read stored evidence and evaluate the switch-off rules (Task 15D).

Read-only: one read transaction on connect_readonly(), fixed SQL with
named parameters. The rules themselves are in recommendation_rules.py.
Nothing here writes to the database, sends a command or switches an
appliance.

Readings read: every reading of the device received since
    evaluation time - (10 min window + 30 s freshness + 60 s gap)
which contains the whole evidence window whenever the latest reading is
fresh enough to be used. If none is that recent, only the latest reading
is read, so the response can say how old it is. Readings stored with a
time after the evaluation time are read too, and make the rules suppress
everything (server clock problem).
"""

import logging
import sqlite3
from datetime import datetime, timedelta, timezone

from backend.database import connect_readonly, utc_timestamp
from backend.services.energy_monitoring_service import source_label
from backend.services.history_service import (
    DEVICE_EXISTS_SQL, DeviceNotFound, HistoryUnavailable)
from backend.services.recommendation_rules import (
    DEFAULT_POLICY, ApplianceState, EvidenceReading, evaluate,
    suppress_all)

logger = logging.getLogger(__name__)

# More readings than this in the ~11.5-minute lookback (over 7 per
# second) is not normal telemetry; nothing is recommended.
MAX_EVIDENCE_READINGS = 5000

READING_COUNT_SQL = """
    SELECT COUNT(*) FROM sensor_readings r
    WHERE r.device_id = :device_id AND r.received_at >= :low
"""

_EVIDENCE_COLUMNS = """
    SELECT r.id, r.received_at, r.sequence, r.source, r.light,
           p.predicted_status, p.occupancy_probability,
           f.state AS fan_state, f.power_w AS fan_power,
           l.state AS led_state, l.power_w AS led_power
    FROM sensor_readings r
    LEFT JOIN occupancy_predictions p ON p.sensor_reading_id = r.id
    LEFT JOIN appliance_readings f
        ON f.sensor_reading_id = r.id AND f.appliance_name = 'Fan'
    LEFT JOIN appliance_readings l
        ON l.sensor_reading_id = r.id AND l.appliance_name = 'LED'
"""

EVIDENCE_SQL = _EVIDENCE_COLUMNS + """
    WHERE r.device_id = :device_id AND r.received_at >= :low
    ORDER BY r.received_at ASC, r.id ASC
"""

# The latest reading only (with its predictions), when nothing is recent
LATEST_SQL = _EVIDENCE_COLUMNS + """
    WHERE r.id = (
        SELECT id FROM sensor_readings
        WHERE device_id = :device_id
        ORDER BY received_at DESC, id DESC
        LIMIT 1)
"""

ALL_SQL = (DEVICE_EXISTS_SQL, READING_COUNT_SQL, EVIDENCE_SQL, LATEST_SQL)


def utc_now():
    """Evaluation time (tests replace this; the rules never read the
    clock themselves)."""
    return datetime.now(timezone.utc)


def _parse(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _readings(rows):
    """Group joined rows into EvidenceReading objects (one per reading;
    several predictions of one reading stay together)."""
    grouped = {}
    for row in rows:
        item = grouped.get(row["id"])
        if item is None:
            appliances = {}
            for name, prefix in (("Fan", "fan"), ("LED", "led")):
                if row[f"{prefix}_state"] is not None:
                    appliances[name] = ApplianceState(
                        row[f"{prefix}_state"], row[f"{prefix}_power"])
            item = grouped[row["id"]] = {
                "received_at": _parse(row["received_at"]),
                "sequence": row["sequence"], "source": row["source"],
                "light": row["light"], "predictions": [],
                "appliances": appliances}
        if row["predicted_status"] is not None:
            item["predictions"].append(
                (row["predicted_status"], row["occupancy_probability"]))
    return [EvidenceReading(
        item["received_at"], item["sequence"], item["source"],
        item["light"], tuple(item["predictions"]), item["appliances"])
        for item in grouped.values()]


def _load(db_path, device_id, low):
    try:
        with connect_readonly(db_path) as conn:
            conn.execute("BEGIN")
            if conn.execute(DEVICE_EXISTS_SQL,
                            {"device_id": device_id}).fetchone() is None:
                raise DeviceNotFound()
            params = {"device_id": device_id, "low": utc_timestamp(low)}
            count = conn.execute(READING_COUNT_SQL, params).fetchone()[0]
            if count > MAX_EVIDENCE_READINGS:
                rows, too_many = conn.execute(LATEST_SQL, params), True
            elif count:
                rows, too_many = conn.execute(EVIDENCE_SQL, params), False
            else:
                rows, too_many = conn.execute(LATEST_SQL, params), False
            readings = _readings(rows.fetchall())
            conn.execute("COMMIT")
    except sqlite3.OperationalError as error:
        logger.error("Recommendation database unavailable: %s: %s",
                     type(error).__name__, error)
        raise HistoryUnavailable() from None
    return readings, too_many


def _time(value):
    return utc_timestamp(value) if value is not None else None


def _evidence(evidence):
    if evidence is None:
        return None
    return {**evidence, "latest_supporting_reading_at":
            _time(evidence["latest_supporting_reading_at"]),
            "source_label": source_label(evidence["sources"])}


def recommendations(db_path, device_id, now, policy=DEFAULT_POLICY):
    """Evaluate the rules for a device at time now (aware datetime)."""
    lookback = timedelta(seconds=policy.min_unoccupied_seconds
                         + policy.max_telemetry_age_seconds
                         + policy.max_gap_seconds)
    readings, too_many = _load(db_path, device_id, now - lookback)
    if too_many:
        result = suppress_all(readings[-1], "too_many_readings",
                              "too_many_readings")
    else:
        result = evaluate(readings, now, policy)

    latest = result["latest"]
    latest_item = None
    if latest is not None:
        prediction = latest.prediction()
        latest_item = {
            "received_at": utc_timestamp(latest.received_at),
            "age_seconds": (now - latest.received_at).total_seconds(),
            "sequence": latest.sequence,
            "source": latest.source,
            "occupancy_status": prediction[0] if prediction else None,
            "occupied_probability": prediction[1] if prediction else None,
        }
    items = [{**item, "latest_supporting_reading_at":
              _time(item["latest_supporting_reading_at"]),
              "source_label": source_label(item["sources"])}
             for item in result["recommendations"]]
    suppressed = [{**item, "evidence": _evidence(item["evidence"])}
                  for item in result["suppressed"]]
    sources = {r.source for r in readings}
    return {
        "evaluated_at": utc_timestamp(now),
        "automatic_control": False,
        "telemetry_status": result["telemetry_status"],
        "latest_reading": latest_item,
        "source_label": source_label(sources),
        "policy": policy.as_dict(),
        "recommendations": items,
        "suppressed": suppressed,
    }
