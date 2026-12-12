"""Telemetry processing: authentication, AI integration and storage.

Flow for one authenticated, validated submission (see process()):

  under a per-device lock
  1. Read-only checks: the device is not registered with a different
     type, and the sequence is greater than the highest sequence stored
     for this device (see "Sequence ordering" below). A failed check
     stops here, before any model runs (HTTP 403 / 409).
  2. AI: HumidityRatio is calculated from temperature and humidity, the
     existing occupancy model is run, and Fan and LED are scored by the
     existing anomaly models against a COPY of this device's history.
  3. One database transaction: register the device or update its
     last_seen_at, then store the sensor reading, occupancy prediction,
     Fan and LED readings, and an anomaly event for each Anomaly. Any
     failure rolls back all of it.
  4. Only after the commit: the device's anomaly history is updated.
     A failed, duplicate or out-of-order submission never changes the
     history.

The per-device lock serializes submissions from the same device, so its
history is read and written in order, and two concurrent duplicates are
handled one after the other (the second gets HTTP 409). The database's
unique (device_id, sequence) index is the final guarantee, also across
processes.

Sequence ordering: a device's sequence numbers must strictly increase.
The highest accepted sequence is MAX(sequence) over the device's STORED
readings, so only successfully committed telemetry counts: a failed
transaction stores nothing and never advances it, and the same sequence
can be retried. The check runs twice:
  * in step 1, under the per-device lock, so a rejected request runs no
    model and writes nothing;
  * again inside the write transaction (BEGIN IMMEDIATE, which only one
    writer can hold), so ordering also holds if another process wrote
    in between. A failure there rolls the transaction back.
Both use the existing unique (device_id, sequence) index; the schema is
unchanged.

The energy forecasting model is NOT used: it was trained on whole-house
UCI data and does not forecast Fan or LED energy.
"""

import hmac
import logging
import sqlite3
from threading import Lock

from backend.database import connect, transaction, utc_timestamp
from backend.services.occupancy_service import MODEL_PATH, humidity_ratio

logger = logging.getLogger(__name__)

# Source and device type follow from the key that authenticated the
# request, never from the request body.
SOURCE_ESP32 = "esp32"
SOURCE_SIMULATED = "simulated"
DEVICE_TYPE_BY_SOURCE = {SOURCE_ESP32: "esp32", SOURCE_SIMULATED: "simulator"}
DEVICE_NAME_BY_SOURCE = {SOURCE_ESP32: "ESP32 device",
                         SOURCE_SIMULATED: "Software simulator"}

OCCUPANCY_MODEL_NAME = MODEL_PATH.name

# No severity model exists; every detected anomaly is stored as a
# warning. The score and threshold are stored with it.
ANOMALY_SEVERITY = "warning"

# SQLite's message when the unique (device_id, sequence) index
# (ux_sensor_readings_device_sequence) rejects an insert
_DUPLICATE_MESSAGE = (
    "UNIQUE constraint failed: sensor_readings.device_id, "
    "sensor_readings.sequence"
)


class TelemetryError(Exception):
    """An expected rejection with an HTTP status and a safe message."""

    status_code = 400
    detail = "Telemetry rejected."


class TelemetryNotConfigured(TelemetryError):
    status_code = 503
    detail = "Telemetry is not configured on this server."


class InvalidDeviceKey(TelemetryError):
    status_code = 401
    detail = "Missing or invalid device key."


class DeviceTypeConflict(TelemetryError):
    status_code = 403
    detail = ("This device_id is registered as a different device type "
              "and cannot be used with this key.")


class DuplicateSubmission(TelemetryError):
    status_code = 409
    detail = ("Telemetry with this device_id and sequence has already "
              "been processed.")


class SequenceOutOfOrder(TelemetryError):
    status_code = 409
    detail = ("Sequence must be greater than the last accepted sequence "
              "for this device.")


def _check_sequence_order(conn, device_id, sequence):
    """Raise unless sequence is greater than every stored sequence of
    this device. "sequence IS NOT NULL" lets SQLite use the partial
    unique index ux_sensor_readings_device_sequence."""
    highest = conn.execute(
        "SELECT MAX(sequence) FROM sensor_readings "
        "WHERE device_id = ? AND sequence IS NOT NULL",
        (device_id,)
    ).fetchone()[0]
    if highest is None or sequence > highest:
        return
    if sequence == highest:
        raise DuplicateSubmission()
    raise SequenceOutOfOrder()


def authenticate(provided_key, settings):
    """Return the source ("esp32" or "simulated") for a device key.

    Fails closed: if no key is configured, every request is refused.
    Keys are compared in constant time (hmac.compare_digest), and every
    configured key is compared, so timing does not reveal which matched.
    """
    configured = [
        (key, source) for key, source in (
            (settings.device_api_key, SOURCE_ESP32),
            (settings.simulator_api_key, SOURCE_SIMULATED),
        ) if key
    ]
    if not configured:
        raise TelemetryNotConfigured()
    if not provided_key:
        raise InvalidDeviceKey()

    provided = provided_key.encode("utf-8", "surrogateescape")
    matched = None
    for key, source in configured:
        if hmac.compare_digest(provided, key.encode("utf-8")):
            matched = source
    if matched is None:
        raise InvalidDeviceKey()
    return matched


class TelemetryService:

    def __init__(self, occupancy_service, anomaly_service):
        self.occupancy_service = occupancy_service
        self.anomaly_service = anomaly_service
        self._device_locks = {}
        self._device_locks_guard = Lock()

    def _device_lock(self, device_id):
        with self._device_locks_guard:
            lock = self._device_locks.get(device_id)
            if lock is None:
                lock = self._device_locks[device_id] = Lock()
            return lock

    def process(self, payload, source, db_path):
        """Process one validated TelemetryRequest. Returns the response
        content (dict). Raises TelemetryError subclasses for expected
        rejections; anything else is an internal error."""
        device_id = payload.device_id
        sequence = payload.sequence
        device_type = DEVICE_TYPE_BY_SOURCE[source]

        with self._device_lock(device_id):
            # 1. Read-only checks, before any model runs
            with connect(db_path) as conn:
                device = conn.execute(
                    "SELECT device_type FROM devices WHERE device_id = ?",
                    (device_id,)
                ).fetchone()
                if device is not None and device["device_type"] != device_type:
                    raise DeviceTypeConflict()
                _check_sequence_order(conn, device_id, sequence)

            # 2. AI modules (existing services, unchanged)
            environment = payload.environment
            ratio = humidity_ratio(environment.temperature,
                                   environment.humidity)
            occupancy = self.occupancy_service.predict(
                temperature=environment.temperature,
                humidity=environment.humidity,
                light=environment.light,
                co2=environment.co2,
                humidity_ratio=ratio
            )
            appliances = payload.appliances
            anomaly_results, new_history = (
                self.anomaly_service.score_device_readings(device_id, {
                    "Fan": (appliances.Fan.power_w, appliances.Fan.state),
                    "LED": (appliances.LED.power_w, appliances.LED.state),
                })
            )

            # 3. Store everything in one transaction
            received_at = utc_timestamp()
            device_timestamp = (
                utc_timestamp(payload.timestamp)
                if payload.timestamp is not None else None
            )
            try:
                stored = self._store(
                    db_path, device_id, device_type, source, sequence,
                    received_at, device_timestamp, environment, occupancy,
                    anomaly_results, registered=device is None
                )
            except sqlite3.IntegrityError as error:
                # A duplicate stored between the check and the insert
                # (e.g. by another process): nothing was written.
                if str(error) == _DUPLICATE_MESSAGE:
                    raise DuplicateSubmission() from None
                raise

            # 4. Only now does the in-memory history move forward
            self.anomaly_service.commit_device_history(device_id, new_history)

        logger.info(
            "Telemetry stored: device=%s sequence=%d source=%s "
            "occupancy=%s anomalies=%d",
            device_id, sequence, source, occupancy["status"],
            stored["anomaly_events"]
        )

        appliance_results = {}
        for name, result in anomaly_results.items():
            appliance_results[name] = {
                "appliance": result["appliance"],
                "state": result["state"],
                "power_w": result["power_w"],
                "anomaly_score": result["anomaly_score"],
                "threshold": result["threshold"],
                "status": result["status"],
                "is_anomaly": result["is_anomaly"],
                "anomaly_event_id": stored["event_ids"].get(name),
            }

        records = {
            "devices_registered": stored["devices_registered"],
            "sensor_readings": 1,
            "occupancy_predictions": 1,
            "appliance_readings": 2,
            "anomaly_events": stored["anomaly_events"],
        }
        records["total"] = sum(records.values())

        return {
            "success": True,
            "device_id": device_id,
            "sequence": sequence,
            "source": source,
            "received_at": received_at,
            "device_timestamp": device_timestamp,
            "occupancy": {
                "status": occupancy["status"],
                "occupancy_probability": occupancy["occupancy_probability"],
                "threshold": occupancy["threshold"],
                "confidence_percentage": occupancy["confidence_percentage"],
                "humidity_ratio": ratio,
                "model_name": OCCUPANCY_MODEL_NAME,
            },
            "appliances": appliance_results,
            "records_persisted": records,
        }

    def _store(self, db_path, device_id, device_type, source, sequence,
               received_at, device_timestamp, environment, occupancy,
               anomaly_results, registered):
        event_ids = {}
        with connect(db_path) as conn:
            with transaction(conn):
                # Register, or keep the existing record and only update
                # last_seen_at
                conn.execute(
                    "INSERT INTO devices "
                    "(device_id, name, device_type, last_seen_at) "
                    "VALUES (?, ?, ?, ?) "
                    "ON CONFLICT (device_id) DO UPDATE "
                    "SET last_seen_at = excluded.last_seen_at",
                    (device_id,
                     f"{DEVICE_NAME_BY_SOURCE[source]} {device_id}",
                     device_type, received_at)
                )
                stored_type = conn.execute(
                    "SELECT device_type FROM devices WHERE device_id = ?",
                    (device_id,)
                ).fetchone()["device_type"]
                if stored_type != device_type:
                    # Registered with another type by another process
                    # since the check: roll back everything.
                    raise DeviceTypeConflict()

                # Repeated inside the write transaction, in case another
                # process stored a reading for this device since step 1
                _check_sequence_order(conn, device_id, sequence)

                reading_id = conn.execute(
                    "INSERT INTO sensor_readings (device_id, sequence, "
                    "temperature, humidity, light, co2, device_timestamp, "
                    "received_at, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (device_id, sequence, environment.temperature,
                     environment.humidity, environment.light,
                     environment.co2, device_timestamp, received_at, source)
                ).lastrowid

                conn.execute(
                    "INSERT INTO occupancy_predictions (sensor_reading_id, "
                    "predicted_status, occupancy_probability, threshold, "
                    "model_name, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (reading_id, occupancy["status"],
                     occupancy["occupancy_probability"],
                     occupancy["threshold"], OCCUPANCY_MODEL_NAME,
                     received_at)
                )

                for name in ("Fan", "LED"):
                    result = anomaly_results[name]
                    appliance_reading_id = conn.execute(
                        "INSERT INTO appliance_readings (sensor_reading_id, "
                        "appliance_name, state, power_w, device_timestamp, "
                        "received_at) VALUES (?, ?, ?, ?, ?, ?)",
                        (reading_id, name, result["state"],
                         result["power_w"], device_timestamp, received_at)
                    ).lastrowid

                    if result["is_anomaly"]:
                        event_ids[name] = conn.execute(
                            "INSERT INTO anomaly_events "
                            "(appliance_reading_id, anomaly_score, "
                            "threshold, severity, description, created_at) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (appliance_reading_id, result["anomaly_score"],
                             result["threshold"], ANOMALY_SEVERITY,
                             f"{name} anomaly score "
                             f"{result['anomaly_score']:.4f} is at or above "
                             f"the threshold {result['threshold']:.4f}.",
                             received_at)
                        ).lastrowid

        return {
            "devices_registered": 1 if registered else 0,
            "anomaly_events": len(event_ids),
            "event_ids": event_ids,
        }
