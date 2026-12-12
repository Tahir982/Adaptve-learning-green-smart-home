"""Payloads and sequence numbers for the simulated device.

Sequence numbers
----------------
The backend accepts a reading only if its sequence is greater than the
highest sequence it has stored for the device. The simulator therefore
starts at (highest stored sequence + 1), found like this:

1. --start-sequence N, if given (the server still checks it);
2. otherwise the database file (SMART_HOME_DB_PATH) is opened READ-ONLY
   and the device's highest stored sequence is read;
3. if the database file does not exist yet (the backend has never run),
   or the device has no readings, it starts at 0.

The counter moves forward only when the API confirms a reading was
stored. A rejected or failed reading does not use up a number, and a
retry sends the same payload with the same number.
"""

import sqlite3
from datetime import datetime, timezone

TELEMETRY_PATH = "/api/v1/telemetry"


def utc_now():
    return datetime.now(timezone.utc)


def format_timestamp(moment):
    """ISO-8601 UTC with milliseconds, e.g. 2026-12-12T10:15:00.123Z."""
    if moment.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    moment = moment.astimezone(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + \
        f"{moment.microsecond // 1000:03d}Z"


def build_payload(device_id, sequence, step, moment):
    """The exact JSON body for POST /api/v1/telemetry.

    Only the fields the API defines: no source, device_type or
    humidity_ratio (the server decides and calculates those)."""
    return {
        "device_id": device_id,
        "sequence": sequence,
        "timestamp": format_timestamp(moment),
        "environment": {
            "temperature": float(step.temperature),
            "humidity": float(step.humidity),
            "light": float(step.light),
            "co2": float(step.co2),
        },
        "appliances": {
            "Fan": {"state": int(step.fan_state),
                    "power_w": float(step.fan_power)},
            "LED": {"state": int(step.led_state),
                    "power_w": float(step.led_power)},
        },
    }


class SequenceLookupError(RuntimeError):
    pass


def highest_stored_sequence(db_path, device_id):
    """The device's highest stored sequence, read without changing the
    database. Returns None if the file does not exist or the device has
    no readings."""
    if not db_path.exists():
        return None
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    except sqlite3.Error as error:
        raise SequenceLookupError(
            f"Cannot open the database read-only: {error}") from None
    try:
        return conn.execute(
            "SELECT MAX(sequence) FROM sensor_readings WHERE device_id = ?",
            (device_id,)
        ).fetchone()[0]
    except sqlite3.Error as error:
        raise SequenceLookupError(
            f"Cannot read sensor_readings from {db_path}: {error}. Start "
            "the backend once to create the database, or give "
            "--start-sequence.") from None
    finally:
        conn.close()


def initial_sequence(db_path, device_id, override=None):
    """(next sequence, explanation)."""
    if override is not None:
        if override < 0:
            raise ValueError("--start-sequence must be 0 or more")
        return override, f"--start-sequence {override} (the server still checks it)"
    highest = highest_stored_sequence(db_path, device_id)
    if highest is None:
        if not db_path.exists():
            return 0, f"no database file yet at {db_path}: starting at 0"
        return 0, "no stored readings for this device: starting at 0"
    return highest + 1, (f"highest stored sequence {highest} (read-only "
                         f"from {db_path}): continuing at {highest + 1}")


class SimulatedDevice:
    """Builds payloads and keeps the sequence counter. The counter moves
    on only through mark_stored()."""

    def __init__(self, device_id, next_sequence, clock=utc_now):
        self.device_id = device_id
        self.next_sequence = next_sequence
        self.clock = clock

    def build(self, step):
        return build_payload(self.device_id, self.next_sequence, step,
                             self.clock())

    def mark_stored(self, sequence):
        if sequence != self.next_sequence:
            raise ValueError("stored sequence does not match the counter")
        self.next_sequence += 1
