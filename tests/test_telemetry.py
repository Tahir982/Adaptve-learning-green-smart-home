"""Task 11 tests: POST /api/v1/telemetry.

Every test uses its own temporary database (pytest's tmp_path) and test
keys defined below; the development database data/smart_home.db is
never touched. No ESP32 hardware is involved: requests are sent by the
test client, and readings are either values from the existing demo
flows or plain test values.
"""

import copy
import dataclasses
import json
import logging
import math
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.config import ConfigError, load_settings
from backend.database import connect, initialize_database
from backend.services import telemetry_service as telemetry_module
from backend.services.anomaly_service import BASE_DIR
from backend.services.occupancy_service import (
    humidity_ratio,
    humidity_ratio_bounds
)

URL = "/api/v1/telemetry"

# Test credentials (not real secrets)
DEVICE_KEY = "test-esp32-key-0123456789"
SIMULATOR_KEY = "test-simulator-key-9876543210"
ESP32 = {"X-Device-Key": DEVICE_KEY}
SIMULATOR = {"X-Device-Key": SIMULATOR_KEY}

TABLES = ("devices", "sensor_readings", "occupancy_predictions",
          "appliance_readings", "anomaly_events")

# Occupancy demo row used by the dashboard (an "Occupied" row of the
# UCI data set)
DEMO_ENVIRONMENT = {"temperature": 21.76, "humidity": 31.1333333333333,
                    "light": 437.333333333333, "co2": 1029.66666666667}
DEMO_HUMIDITY_RATIO = 0.00502101089021385

# Appliance demo readings (dashboard): first reading Fan -> Anomaly,
# LED -> Normal
DEMO_APPLIANCES = {"Fan": {"state": 1, "power_w": 85.0},
                   "LED": {"state": 1, "power_w": 15.0}}
DEMO_SCORES = {"Fan": (0.19430900059564493, "Anomaly"),
               "LED": (0.13115959374338348, "Normal")}

# Typical ON readings: Normal for both appliances on a new history
NORMAL_APPLIANCES = {"Fan": {"state": 1, "power_w": 45.0},
                     "LED": {"state": 1, "power_w": 12.0}}


def make_body(device_id="esp32-test-01", sequence=1, appliances=None,
              environment=None, timestamp="2026-12-12T10:15:00+05:00"):
    body = {
        "device_id": device_id,
        "sequence": sequence,
        "environment": copy.deepcopy(environment or DEMO_ENVIRONMENT),
        "appliances": copy.deepcopy(appliances or DEMO_APPLIANCES),
    }
    if timestamp is not None:
        body["timestamp"] = timestamp
    return body


def changed(body, path, value):
    """Copy of body with the dotted path set to value."""
    body = copy.deepcopy(body)
    *parents, last = path.split(".")
    target = body
    for key in parents:
        target = target[key]
    target[last] = value
    return body


def removed(body, path):
    body = copy.deepcopy(body)
    *parents, last = path.split(".")
    target = body
    for key in parents:
        target = target[key]
    del target[last]
    return body


# ---------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------

@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "telemetry_test.db"
    initialize_database(path)
    return path


@pytest.fixture
def configure(db_path, monkeypatch):
    """Point the app at the temporary database and set the test keys.
    Call again to change the keys."""
    def apply(device_key=DEVICE_KEY, simulator_key=SIMULATOR_KEY):
        monkeypatch.setattr(main, "settings", dataclasses.replace(
            main.settings, db_path=db_path, device_api_key=device_key,
            simulator_api_key=simulator_key
        ))
    apply()
    return apply


@pytest.fixture(autouse=True)
def clean_anomaly_history():
    main.anomaly_service.reset_history()
    main.anomaly_service.clear_device_history()
    yield
    main.anomaly_service.reset_history()
    main.anomaly_service.clear_device_history()


@pytest.fixture
def client(configure):
    return TestClient(main.app, raise_server_exceptions=False)


@pytest.fixture
def captured_logs():
    records = []

    class Collect(logging.Handler):
        def emit(self, record):
            records.append(record)

    handler = Collect(level=logging.DEBUG)
    logger = logging.getLogger("backend")
    logger.addHandler(handler)
    formatter = logging.Formatter("%(levelname)s %(name)s %(message)s")
    yield lambda: "\n".join(formatter.format(r) for r in records)
    logger.removeHandler(handler)


def counts(db_path):
    with connect(db_path) as conn:
        return {table: conn.execute(f"SELECT COUNT(*) FROM {table}")
                .fetchone()[0] for table in TABLES}


def rows(db_path, sql, params=()):
    with connect(db_path) as conn:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]


EMPTY = {table: 0 for table in TABLES}


def post(client, body, headers=ESP32):
    return client.post(URL, json=body, headers=headers)


# ---------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------

def test_keys_have_no_default():
    settings = load_settings({})
    assert settings.device_api_key is None
    assert settings.simulator_api_key is None


def test_keys_are_loaded_from_environment():
    settings = load_settings({
        "SMART_HOME_DEVICE_API_KEY": DEVICE_KEY,
        "SMART_HOME_SIMULATOR_API_KEY": SIMULATOR_KEY,
    })
    assert settings.device_api_key == DEVICE_KEY
    assert settings.simulator_api_key == SIMULATOR_KEY


def test_keys_are_hidden_from_settings_repr():
    settings = load_settings({"SMART_HOME_DEVICE_API_KEY": DEVICE_KEY,
                              "SMART_HOME_SIMULATOR_API_KEY": SIMULATOR_KEY})
    assert DEVICE_KEY not in repr(settings)
    assert SIMULATOR_KEY not in repr(settings)


@pytest.mark.parametrize("value", [
    "short-key",                 # under 16 characters
    "x" * 257,                   # over 256 characters
    "has a space in the key 1",  # space
    "café-key-0123456789",  # non-ASCII
])
def test_invalid_key_is_rejected_without_echoing_it(value):
    with pytest.raises(ConfigError) as error:
        load_settings({"SMART_HOME_DEVICE_API_KEY": value})
    assert value not in str(error.value)


def test_device_and_simulator_keys_must_differ():
    with pytest.raises(ConfigError) as error:
        load_settings({"SMART_HOME_DEVICE_API_KEY": DEVICE_KEY,
                       "SMART_HOME_SIMULATOR_API_KEY": DEVICE_KEY})
    assert DEVICE_KEY not in str(error.value)


# ---------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------

def test_missing_key_is_rejected(client, db_path):
    response = client.post(URL, json=make_body())
    assert response.status_code == 401
    assert response.json() == {"detail": "Missing or invalid device key."}
    assert counts(db_path) == EMPTY


@pytest.mark.parametrize("key", [
    "wrong-key-0000000000000",
    DEVICE_KEY.upper(),
    DEVICE_KEY + "x",
    DEVICE_KEY[:-1],
    " " + DEVICE_KEY,
    "",
])
def test_incorrect_key_is_rejected(client, db_path, key):
    response = client.post(URL, json=make_body(),
                           headers={"X-Device-Key": key})
    assert response.status_code == 401
    assert counts(db_path) == EMPTY


def test_key_in_another_header_is_not_accepted(client, db_path):
    response = client.post(URL, json=make_body(),
                           headers={"Authorization": f"Bearer {DEVICE_KEY}"})
    assert response.status_code == 401
    assert counts(db_path) == EMPTY


def test_correct_device_key_is_accepted(client):
    response = post(client, make_body())
    assert response.status_code == 200
    assert response.json()["success"] is True


def test_authentication_runs_before_body_validation(client, db_path):
    # An unauthenticated client gets 401, not a description of the
    # body rules
    response = client.post(URL, json={"anything": 1})
    assert response.status_code == 401
    assert counts(db_path) == EMPTY


def test_fails_closed_when_no_key_is_configured(client, configure, db_path):
    configure(device_key=None, simulator_key=None)
    for headers in (ESP32, {}, {"X-Device-Key": ""}):
        response = client.post(URL, json=make_body(), headers=headers)
        assert response.status_code == 503
        assert response.json() == {
            "detail": "Telemetry is not configured on this server."
        }
    assert counts(db_path) == EMPTY


def test_only_configured_keys_are_accepted(client, configure, db_path):
    configure(device_key=None, simulator_key=SIMULATOR_KEY)
    assert post(client, make_body(), ESP32).status_code == 401
    assert post(client, make_body(), SIMULATOR).status_code == 200


def test_keys_are_compared_in_constant_time(client, monkeypatch):
    calls = []
    real = telemetry_module.hmac.compare_digest

    def spy(a, b):
        calls.append(True)
        return real(a, b)

    monkeypatch.setattr(telemetry_module.hmac, "compare_digest", spy)
    assert post(client, make_body()).status_code == 200
    # Both configured keys are compared, whichever one matches
    assert len(calls) == 2


def test_key_never_appears_in_logs_or_responses(client, db_path,
                                                captured_logs, monkeypatch):
    near_miss = DEVICE_KEY[:-1] + "?"
    responses = [
        post(client, make_body(sequence=1)),                     # 200
        post(client, make_body(sequence=1)),                     # 409
        post(client, make_body(sequence=2), SIMULATOR),          # 403
        post(client, make_body(sequence=3), {"X-Device-Key": near_miss}),
        post(client, changed(make_body(sequence=4),              # 422
                             "environment.co2", -5.0)),
    ]

    def fail(*args, **kwargs):
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(main.occupancy_service, "predict", fail)
    responses.append(post(client, make_body(sequence=5)))         # 500

    assert [r.status_code for r in responses] == [200, 409, 403, 401, 422,
                                                  500]
    logs = captured_logs()
    assert "Telemetry stored" in logs
    assert "Traceback" in logs or "simulated failure" in logs
    for secret in (DEVICE_KEY, SIMULATOR_KEY, near_miss):
        assert secret not in logs
        for response in responses:
            assert secret not in response.text
            assert secret not in str(response.headers)


def test_rejections_do_not_log_sensor_values(client, captured_logs):
    body = changed(make_body(), "environment.co2", 12345.678)
    assert post(client, body).status_code == 422
    assert "12345.678" not in captured_logs()


# ---------------------------------------------------------------
# Source classification and device type
# ---------------------------------------------------------------

def test_device_key_marks_submission_as_esp32(client, db_path):
    response = post(client, make_body())
    assert response.json()["source"] == "esp32"
    assert rows(db_path, "SELECT source FROM sensor_readings") == [
        {"source": "esp32"}]
    assert rows(db_path, "SELECT device_type FROM devices") == [
        {"device_type": "esp32"}]


def test_simulator_key_marks_submission_as_simulated(client, db_path):
    response = post(client, make_body(device_id="sim-01"), SIMULATOR)
    assert response.status_code == 200
    assert response.json()["source"] == "simulated"
    assert rows(db_path, "SELECT source FROM sensor_readings") == [
        {"source": "simulated"}]
    assert rows(db_path, "SELECT device_type, name FROM devices") == [
        {"device_type": "simulator", "name": "Software simulator sim-01"}]


@pytest.mark.parametrize("field, value", [
    ("source", "dataset"),
    ("source", "esp32"),
    ("device_type", "esp32"),
    ("humidity_ratio", 0.005),
    ("environment.humidity_ratio", 0.005),
    ("environment.HumidityRatio", 0.005),
    ("appliances.Fan.source", "dataset"),
])
def test_client_cannot_choose_source_type_or_humidity_ratio(client, db_path,
                                                            field, value):
    response = post(client, changed(make_body(), field, value))
    assert response.status_code == 422
    assert counts(db_path) == EMPTY


def test_dataset_source_is_never_stored_by_the_endpoint(client, db_path):
    post(client, make_body(sequence=1))
    post(client, make_body(device_id="sim-01", sequence=1), SIMULATOR)
    sources = {r["source"] for r in rows(
        db_path, "SELECT source FROM sensor_readings")}
    assert sources == {"esp32", "simulated"}


def test_device_id_cannot_switch_device_type(client, db_path):
    assert post(client, make_body(sequence=1)).status_code == 200
    before = counts(db_path)
    last_seen = rows(db_path, "SELECT last_seen_at FROM devices")

    response = post(client, make_body(sequence=2), SIMULATOR)
    assert response.status_code == 403
    assert counts(db_path) == before
    assert rows(db_path, "SELECT last_seen_at FROM devices") == last_seen


# ---------------------------------------------------------------
# Validation (HTTP 422, nothing stored)
# ---------------------------------------------------------------

INVALID_VALUES = [
    # Environment, ranges from SENSOR_VALID_RANGES
    ("environment.temperature", -40.01),
    ("environment.temperature", 80.01),
    ("environment.temperature", "22.0"),
    ("environment.temperature", True),
    ("environment.temperature", None),
    ("environment.humidity", -0.01),
    ("environment.humidity", 100.01),
    ("environment.light", -1.0),
    ("environment.light", 65535.01),
    ("environment.co2", -1.0),
    ("environment.co2", 10000.01),
    ("environment.co2", [400]),
    # Appliance state
    ("appliances.Fan.state", 2),
    ("appliances.Fan.state", -1),
    ("appliances.Fan.state", 0.5),
    ("appliances.Fan.state", "1"),
    ("appliances.Fan.state", True),
    ("appliances.LED.state", "ON"),
    # Power (DEFAULT_MAX_POWER_W: Fan 250 W, LED 100 W)
    ("appliances.Fan.power_w", -0.01),
    ("appliances.Fan.power_w", 250.01),
    ("appliances.LED.power_w", -1.0),
    ("appliances.LED.power_w", 100.01),
    ("appliances.LED.power_w", "12"),
    # Timestamps
    ("timestamp", "not a date"),
    ("timestamp", "2026-12-12T10:15:00"),          # no time zone
    ("timestamp", "2026-12-12"),                   # date only
    ("timestamp", "2026-13-01T00:00:00Z"),         # month 13
    ("timestamp", "2026-12-12T24:00:01Z"),
    ("timestamp", "2019-12-31T23:59:59Z"),         # clock not set
    ("timestamp", "1970-01-01T00:00:00Z"),
    ("timestamp", 1765500000),                     # Unix time
    ("timestamp", (datetime.now(timezone.utc)
                   + timedelta(hours=1)).isoformat()),
    # Sequence
    ("sequence", -1),
    ("sequence", 1.5),
    ("sequence", "1"),
    ("sequence", True),
    ("sequence", 2**63),
    # Device identifier
    ("device_id", ""),
    ("device_id", " esp32"),
    ("device_id", "esp32 room"),
    ("device_id", "-esp32"),
    ("device_id", "../esp32"),
    ("device_id", "esp32;drop"),
    ("device_id", "x" * 65),
    ("device_id", 123),
    ("device_id", None),
    # Extra appliances or fields
    ("appliances.Heater", {"state": 1, "power_w": 10.0}),
    ("environment.pressure", 101325.0),
]


@pytest.mark.parametrize("path, value", INVALID_VALUES)
def test_invalid_value_is_rejected(client, db_path, path, value):
    response = post(client, changed(make_body(), path, value))
    assert response.status_code == 422
    assert counts(db_path) == EMPTY


MISSING_FIELDS = [
    "device_id", "sequence", "environment", "appliances",
    "environment.temperature", "environment.humidity",
    "environment.light", "environment.co2",
    "appliances.Fan", "appliances.LED",
    "appliances.Fan.state", "appliances.Fan.power_w",
    "appliances.LED.state", "appliances.LED.power_w",
]


@pytest.mark.parametrize("path", MISSING_FIELDS)
def test_missing_field_is_rejected(client, db_path, path):
    response = post(client, removed(make_body(), path))
    assert response.status_code == 422
    assert counts(db_path) == EMPTY


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
@pytest.mark.parametrize("field", ["temperature", "humidity", "light",
                                   "co2", "Fan", "LED"])
def test_nan_and_infinity_are_rejected(client, db_path, token, field):
    # Python's JSON parser accepts these non-standard tokens, so they
    # reach validation and must be rejected there.
    body = make_body()
    if field in ("Fan", "LED"):
        body["appliances"][field]["power_w"] = "__VALUE__"
    else:
        body["environment"][field] = "__VALUE__"
    content = json.dumps(body).replace('"__VALUE__"', token)
    response = client.post(URL, content=content, headers={
        **ESP32, "Content-Type": "application/json"})
    assert response.status_code == 422
    assert counts(db_path) == EMPTY


def test_body_that_is_not_json_is_rejected(client, db_path):
    response = client.post(URL, content="temperature=21", headers={
        **ESP32, "Content-Type": "application/json"})
    assert response.status_code == 422
    assert counts(db_path) == EMPTY


@pytest.mark.parametrize("path, value", [
    ("environment.temperature", -40.0),
    ("environment.temperature", 80.0),
    ("environment.humidity", 0.0),
    ("environment.humidity", 100.0),
    ("environment.light", 0.0),
    ("environment.light", 65535.0),
    ("environment.co2", 0.0),
    ("environment.co2", 10000.0),
    ("environment.temperature", 22),          # integer JSON number
    ("appliances.Fan.power_w", 0.0),
    ("appliances.Fan.power_w", 250.0),
    ("appliances.LED.power_w", 100.0),
    ("appliances.Fan.state", 0),
    ("sequence", 0),
    ("sequence", 2**63 - 1),
    ("device_id", "a"),
    ("device_id", "ESP32_room-01.v2"),
    ("device_id", "x" * 64),
])
def test_boundary_values_are_accepted(client, path, value):
    assert post(client, changed(make_body(), path, value)).status_code == 200


def test_each_appliance_is_validated_independently(client, db_path):
    # A valid Fan does not excuse an invalid LED, and the other way round
    for path in ("appliances.Fan.power_w", "appliances.LED.power_w"):
        response = post(client, changed(make_body(), path, -1.0))
        assert response.status_code == 422
        errors = response.json()["detail"]
        assert [e["loc"][2] for e in errors] == [path.split(".")[1]]
    assert counts(db_path) == EMPTY


def test_timestamp_is_optional(client, db_path):
    response = post(client, make_body(timestamp=None))
    assert response.status_code == 200
    assert response.json()["device_timestamp"] is None
    assert rows(db_path, "SELECT device_timestamp FROM sensor_readings") == [
        {"device_timestamp": None}]


@pytest.mark.parametrize("timestamp, stored", [
    ("2026-12-12T10:15:00+05:00", "2026-12-12T05:15:00.000Z"),
    ("2026-12-12T05:15:00Z", "2026-12-12T05:15:00.000Z"),
    ("2026-12-12T00:15:00.250-05:00", "2026-12-12T05:15:00.250Z"),
    ("2026-12-12T05:15:00.123456+00:00", "2026-12-12T05:15:00.123Z"),
])
def test_timestamp_is_stored_in_utc(client, db_path, timestamp, stored):
    response = post(client, make_body(timestamp=timestamp))
    assert response.status_code == 200
    assert response.json()["device_timestamp"] == stored
    assert rows(db_path, "SELECT device_timestamp FROM sensor_readings")[0][
        "device_timestamp"] == stored
    assert {r["device_timestamp"] for r in rows(
        db_path, "SELECT device_timestamp FROM appliance_readings")} == {
        stored}


# ---------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------

def test_unknown_device_is_registered(client, db_path):
    response = post(client, make_body())
    data = response.json()
    devices = rows(db_path, "SELECT * FROM devices")
    assert len(devices) == 1
    device = devices[0]
    assert device["device_id"] == "esp32-test-01"
    assert device["device_type"] == "esp32"
    assert device["name"] == "ESP32 device esp32-test-01"
    assert device["status"] == "unknown"
    assert device["last_seen_at"] == data["received_at"]
    assert data["records_persisted"]["devices_registered"] == 1


def test_known_device_is_not_registered_again(client, db_path):
    first = post(client, make_body(sequence=1)).json()
    second = post(client, make_body(sequence=2)).json()
    devices = rows(db_path, "SELECT * FROM devices")
    assert len(devices) == 1
    assert second["records_persisted"]["devices_registered"] == 0
    assert devices[0]["last_seen_at"] == second["received_at"]
    assert second["received_at"] >= first["received_at"]


def test_existing_device_information_is_preserved(client, db_path):
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO devices (device_id, name, device_type, status, "
            "created_at) VALUES ('esp32-test-01', 'Living room board', "
            "'esp32', 'unknown', '2026-01-01T00:00:00.000Z')"
        )
    response = post(client, make_body())
    assert response.status_code == 200
    device = rows(db_path, "SELECT * FROM devices")[0]
    assert device["name"] == "Living room board"
    assert device["created_at"] == "2026-01-01T00:00:00.000Z"
    assert device["last_seen_at"] == response.json()["received_at"]


def test_sensor_reading_is_stored(client, db_path):
    data = post(client, make_body(sequence=7)).json()
    stored = rows(db_path, "SELECT * FROM sensor_readings")
    assert len(stored) == 1
    reading = stored[0]
    assert reading["device_id"] == "esp32-test-01"
    assert reading["sequence"] == 7
    for field, value in DEMO_ENVIRONMENT.items():
        assert reading[field] == value
    assert reading["received_at"] == data["received_at"]
    assert reading["source"] == "esp32"


def test_occupancy_prediction_is_stored(client, db_path):
    data = post(client, make_body()).json()
    stored = rows(db_path, "SELECT p.*, r.sequence FROM "
                  "occupancy_predictions p JOIN sensor_readings r "
                  "ON r.id = p.sensor_reading_id")
    assert len(stored) == 1
    prediction = stored[0]
    assert prediction["predicted_status"] == data["occupancy"]["status"]
    assert prediction["occupancy_probability"] == (
        data["occupancy"]["occupancy_probability"])
    assert prediction["threshold"] == 0.60
    assert prediction["model_name"] == "occupancy_random_forest.pkl"
    assert prediction["created_at"] == data["received_at"]


@pytest.mark.parametrize("appliance", ["Fan", "LED"])
def test_appliance_reading_is_stored(client, db_path, appliance):
    data = post(client, make_body()).json()
    stored = rows(db_path, "SELECT a.* FROM appliance_readings a JOIN "
                  "sensor_readings r ON r.id = a.sensor_reading_id "
                  "WHERE a.appliance_name = ?", (appliance,))
    assert len(stored) == 1
    assert stored[0]["state"] == DEMO_APPLIANCES[appliance]["state"]
    assert stored[0]["power_w"] == DEMO_APPLIANCES[appliance]["power_w"]
    assert stored[0]["received_at"] == data["received_at"]


def test_anomaly_event_is_stored_and_linked(client, db_path):
    data = post(client, make_body()).json()
    fan = data["appliances"]["Fan"]
    assert fan["status"] == "Anomaly"
    events = rows(db_path, "SELECT e.*, a.appliance_name FROM "
                  "anomaly_events e JOIN appliance_readings a "
                  "ON a.id = e.appliance_reading_id")
    assert len(events) == 1
    event = events[0]
    assert event["id"] == fan["anomaly_event_id"]
    assert event["appliance_name"] == "Fan"
    assert event["anomaly_score"] == fan["anomaly_score"]
    assert event["threshold"] == fan["threshold"]
    assert event["severity"] == "warning"
    assert event["acknowledged"] == 0
    assert event["created_at"] == data["received_at"]


def test_no_anomaly_event_for_normal_readings(client, db_path):
    data = post(client, make_body(appliances=NORMAL_APPLIANCES)).json()
    assert data["appliances"]["Fan"]["status"] == "Normal"
    assert data["appliances"]["LED"]["status"] == "Normal"
    assert data["appliances"]["Fan"]["anomaly_event_id"] is None
    assert counts(db_path)["anomaly_events"] == 0
    assert data["records_persisted"]["anomaly_events"] == 0


def test_records_persisted_matches_database(client, db_path):
    data = post(client, make_body()).json()
    assert data["records_persisted"] == {
        "devices_registered": 1, "sensor_readings": 1,
        "occupancy_predictions": 1, "appliance_readings": 2,
        "anomaly_events": 1, "total": 6}
    assert counts(db_path) == {
        "devices": 1, "sensor_readings": 1, "occupancy_predictions": 1,
        "appliance_readings": 2, "anomaly_events": 1}


def test_response_structure(client):
    data = post(client, make_body(sequence=3)).json()
    assert set(data) == {"success", "device_id", "sequence", "source",
                         "received_at", "device_timestamp", "occupancy",
                         "appliances", "records_persisted"}
    assert data["device_id"] == "esp32-test-01"
    assert data["sequence"] == 3
    assert data["received_at"].endswith("Z")
    assert set(data["appliances"]) == {"Fan", "LED"}


def test_energy_forecasting_model_is_not_used(client, monkeypatch):
    class Unavailable:
        def __getattr__(self, name):
            raise AssertionError("energy service must not be used")

    monkeypatch.setattr(main, "energy_service", Unavailable())
    assert post(client, make_body()).status_code == 200


def test_no_energy_records_are_created(client, db_path):
    post(client, make_body())
    assert rows(db_path, "SELECT COUNT(*) AS n FROM energy_readings") == [
        {"n": 0}]
    assert rows(db_path, "SELECT COUNT(*) AS n FROM energy_forecasts") == [
        {"n": 0}]


# ---------------------------------------------------------------
# Duplicate protection
# ---------------------------------------------------------------

@pytest.fixture
def model_calls(monkeypatch):
    calls = {"occupancy": 0, "anomaly": 0}
    occupancy_predict = main.occupancy_service.predict
    score = main.anomaly_service.score_device_readings

    def count_occupancy(*args, **kwargs):
        calls["occupancy"] += 1
        return occupancy_predict(*args, **kwargs)

    def count_anomaly(*args, **kwargs):
        calls["anomaly"] += 1
        return score(*args, **kwargs)

    monkeypatch.setattr(main.occupancy_service, "predict", count_occupancy)
    monkeypatch.setattr(main.anomaly_service, "score_device_readings",
                        count_anomaly)
    return calls


def test_duplicate_sequence_is_rejected(client, db_path, model_calls):
    assert post(client, make_body()).status_code == 200
    before = counts(db_path)
    history = main.anomaly_service.device_history_snapshot("esp32-test-01")

    response = post(client, make_body())
    assert response.status_code == 409
    assert response.json() == {"detail": (
        "Telemetry with this device_id and sequence has already been "
        "processed.")}
    assert counts(db_path) == before
    # The models ran once, for the first submission only
    assert model_calls == {"occupancy": 1, "anomaly": 1}
    assert main.anomaly_service.device_history_snapshot(
        "esp32-test-01") == history


def test_duplicate_with_different_values_is_still_rejected(client, db_path):
    assert post(client, make_body()).status_code == 200
    other = make_body(appliances=NORMAL_APPLIANCES)
    assert post(client, other).status_code == 409
    assert rows(db_path, "SELECT power_w FROM appliance_readings "
                "WHERE appliance_name = 'Fan'") == [{"power_w": 85.0}]


def test_duplicate_does_not_update_last_seen(client, db_path):
    post(client, make_body())
    last_seen = rows(db_path, "SELECT last_seen_at FROM devices")
    post(client, make_body())
    assert rows(db_path, "SELECT last_seen_at FROM devices") == last_seen


def test_same_sequence_on_different_devices_is_accepted(client, db_path):
    assert post(client, make_body("esp32-a", 5)).status_code == 200
    assert post(client, make_body("esp32-b", 5)).status_code == 200
    assert counts(db_path)["sensor_readings"] == 2
    assert counts(db_path)["devices"] == 2


def test_concurrent_duplicates_store_one_submission(client, db_path,
                                                    model_calls):
    attempts = 8
    barrier = threading.Barrier(attempts)
    statuses = []

    def submit():
        # Separate client and database connections per thread
        own_client = TestClient(main.app, raise_server_exceptions=False)
        barrier.wait()
        statuses.append(post(own_client, make_body()).status_code)

    threads = [threading.Thread(target=submit) for _ in range(attempts)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert sorted(statuses) == [200] + [409] * (attempts - 1)
    assert counts(db_path) == {
        "devices": 1, "sensor_readings": 1, "occupancy_predictions": 1,
        "appliance_readings": 2, "anomaly_events": 1}
    assert model_calls == {"occupancy": 1, "anomaly": 1}
    history = main.anomaly_service.device_history_snapshot("esp32-test-01")
    assert list(history["Fan"]["recent_on_power"]) == [85.0]


def test_concurrent_submissions_from_different_devices(client, db_path):
    devices = [f"esp32-{n}" for n in range(6)]
    barrier = threading.Barrier(len(devices))
    statuses = []

    def submit(device_id):
        own_client = TestClient(main.app, raise_server_exceptions=False)
        barrier.wait()
        statuses.append(post(own_client, make_body(device_id)).status_code)

    threads = [threading.Thread(target=submit, args=(d,)) for d in devices]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert statuses == [200] * len(devices)
    assert counts(db_path)["sensor_readings"] == len(devices)


def test_duplicate_stored_by_another_process_is_rejected(client, db_path,
                                                         monkeypatch):
    """The duplicate check passes, but another process (with its own
    connection and lock) stores the same sequence before this request's
    transaction: the unique index rejects it and nothing is kept."""
    real_store = telemetry_module.TelemetryService._store

    def other_process_wins(self, *args, **kwargs):
        with connect(db_path) as conn:
            conn.execute("INSERT INTO devices (device_id, name, "
                         "device_type) VALUES ('esp32-test-01', 'x', "
                         "'esp32')")
            conn.execute("INSERT INTO sensor_readings (device_id, sequence, "
                         "temperature, humidity, light, co2, source) VALUES "
                         "('esp32-test-01', 1, 21.0, 30.0, 0.0, 450.0, "
                         "'esp32')")
        return real_store(self, *args, **kwargs)

    monkeypatch.setattr(telemetry_module.TelemetryService, "_store",
                        other_process_wins)
    response = post(client, make_body())
    assert response.status_code == 409
    assert counts(db_path) == {
        "devices": 1, "sensor_readings": 1, "occupancy_predictions": 0,
        "appliance_readings": 0, "anomaly_events": 0}
    # The failed submission did not advance the anomaly history
    assert main.anomaly_service.device_history_snapshot(
        "esp32-test-01") is None


# ---------------------------------------------------------------
# Transaction safety
# ---------------------------------------------------------------

def add_failure(db_path, table, condition="1"):
    """Simulate a database failure: inserts into table fail."""
    with connect(db_path) as conn:
        conn.execute(f"CREATE TRIGGER simulated_failure BEFORE INSERT ON "
                     f"{table} WHEN {condition} BEGIN "
                     f"SELECT RAISE(ABORT, 'simulated database failure'); "
                     f"END")


def remove_failure(db_path):
    with connect(db_path) as conn:
        conn.execute("DROP TRIGGER simulated_failure")


@pytest.mark.parametrize("table, condition", [
    ("anomaly_events", "1"),                              # last insert
    ("appliance_readings", "NEW.appliance_name = 'LED'"),
    ("occupancy_predictions", "1"),
    ("sensor_readings", "1"),
])
def test_database_failure_rolls_back_everything(client, db_path,
                                                captured_logs, table,
                                                condition):
    add_failure(db_path, table, condition)
    response = post(client, make_body())
    assert response.status_code == 500
    assert response.json() == {"detail": "Telemetry processing failed."}
    assert "simulated" not in response.text
    # Nothing at all was stored, not even the device registration
    assert counts(db_path) == EMPTY
    # The in-memory history did not move forward
    assert main.anomaly_service.device_history_snapshot(
        "esp32-test-01") is None
    assert "Telemetry processing failed with an unexpected error" in (
        captured_logs())


def test_failure_keeps_existing_device_and_history(client, db_path):
    assert post(client, make_body(appliances=NORMAL_APPLIANCES,
                                  sequence=1)).status_code == 200
    before = counts(db_path)
    last_seen = rows(db_path, "SELECT last_seen_at FROM devices")
    history = main.anomaly_service.device_history_snapshot("esp32-test-01")

    add_failure(db_path, "anomaly_events")
    assert post(client, make_body(sequence=2)).status_code == 500

    assert counts(db_path) == before
    assert rows(db_path, "SELECT last_seen_at FROM devices") == last_seen
    assert main.anomaly_service.device_history_snapshot(
        "esp32-test-01") == history


def test_failed_submission_can_be_retried(client, db_path):
    add_failure(db_path, "anomaly_events")
    assert post(client, make_body()).status_code == 500
    remove_failure(db_path)

    # Not a duplicate: nothing of the failed attempt was kept
    response = post(client, make_body())
    assert response.status_code == 200
    # The retry is scored as the device's first reading, exactly as if
    # the failed attempt had never happened
    for appliance, (score, status) in DEMO_SCORES.items():
        assert response.json()["appliances"][appliance]["anomaly_score"] == (
            score)
        assert response.json()["appliances"][appliance]["status"] == status
    history = main.anomaly_service.device_history_snapshot("esp32-test-01")
    assert list(history["Fan"]["recent_on_power"]) == [85.0]


def test_model_failure_stores_nothing(client, db_path, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("simulated model failure")

    monkeypatch.setattr(main.anomaly_service, "score_device_readings", fail)
    response = post(client, make_body())
    assert response.status_code == 500
    assert "simulated" not in response.text
    assert counts(db_path) == EMPTY


def test_history_matches_stored_readings_after_mixed_outcomes(client,
                                                              db_path):
    """After successes, a duplicate and a failure, the in-memory history
    holds exactly the readings stored in the database, in order."""
    powers = [44.0, 46.0, 45.0]
    for sequence, power in enumerate(powers, start=1):
        body = make_body(sequence=sequence, appliances={
            "Fan": {"state": 1, "power_w": power},
            "LED": {"state": 1, "power_w": 12.0}})
        assert post(client, body).status_code == 200
    assert post(client, make_body(sequence=2)).status_code == 409
    add_failure(db_path, "sensor_readings")
    assert post(client, make_body(sequence=4)).status_code == 500
    remove_failure(db_path)

    stored = [r["power_w"] for r in rows(
        db_path, "SELECT a.power_w FROM appliance_readings a JOIN "
        "sensor_readings r ON r.id = a.sensor_reading_id WHERE "
        "a.appliance_name = 'Fan' ORDER BY r.sequence")]
    history = main.anomaly_service.device_history_snapshot("esp32-test-01")
    assert stored == powers
    assert list(history["Fan"]["recent_on_power"]) == powers
    assert history["Fan"]["previous_power"] == powers[-1]


# ---------------------------------------------------------------
# AI integration
# ---------------------------------------------------------------

def test_humidity_ratio_is_calculated_by_the_server(client):
    data = post(client, make_body()).json()
    ratio = data["occupancy"]["humidity_ratio"]
    assert ratio == humidity_ratio(DEMO_ENVIRONMENT["temperature"],
                                   DEMO_ENVIRONMENT["humidity"])
    # Within 0.03 % of the value in the UCI data set
    assert abs(ratio - DEMO_HUMIDITY_RATIO) / DEMO_HUMIDITY_RATIO < 3e-4
    low, high = humidity_ratio_bounds(DEMO_ENVIRONMENT["temperature"],
                                      DEMO_ENVIRONMENT["humidity"])
    assert low <= ratio <= high


def test_humidity_ratio_formula_reproduces_the_uci_data():
    data = pd.read_csv(BASE_DIR / "ai_models" / "occupancy_prediction"
                       / "data" / "datatraining.txt")
    calculated = [humidity_ratio(t, h)
                  for t, h in zip(data.Temperature, data.Humidity)]
    relative = (pd.Series(calculated) - data.HumidityRatio.values).abs() \
        / data.HumidityRatio.values
    assert relative.max() < 3e-4


@pytest.mark.parametrize("temperature, humidity", [
    (-40.0, 0.0), (-40.0, 100.0), (80.0, 0.0), (80.0, 100.0), (21.0, 35.0)
])
def test_humidity_ratio_passes_service_validation(temperature, humidity):
    ratio = humidity_ratio(temperature, humidity)
    assert math.isfinite(ratio)
    low, high = humidity_ratio_bounds(temperature, humidity)
    assert low <= ratio <= high


def test_occupancy_prediction_parity(client):
    data = post(client, make_body()).json()["occupancy"]
    ratio = humidity_ratio(DEMO_ENVIRONMENT["temperature"],
                           DEMO_ENVIRONMENT["humidity"])
    direct = main.occupancy_service.predict(
        temperature=DEMO_ENVIRONMENT["temperature"],
        humidity=DEMO_ENVIRONMENT["humidity"],
        light=DEMO_ENVIRONMENT["light"],
        co2=DEMO_ENVIRONMENT["co2"],
        humidity_ratio=ratio)
    api = client.post("/api/occupancy/predict", json={
        "temperature": DEMO_ENVIRONMENT["temperature"],
        "humidity": DEMO_ENVIRONMENT["humidity"],
        "light": DEMO_ENVIRONMENT["light"],
        "co2": DEMO_ENVIRONMENT["co2"],
        "humidity_ratio": ratio}).json()["prediction"]
    for key in ("status", "occupancy_probability", "threshold",
                "confidence_percentage"):
        assert data[key] == direct[key] == api[key]
    assert data["threshold"] == 0.60
    assert data["status"] == "Occupied"
    assert data["occupancy_probability"] == 0.9833333333333333


@pytest.mark.parametrize("environment", [
    {"temperature": 20.2, "humidity": 26.0, "light": 0.0, "co2": 450.0},
    {"temperature": 23.0, "humidity": 27.0, "light": 500.0, "co2": 900.0},
    {"temperature": 19.5, "humidity": 35.0, "light": 50.0, "co2": 600.0},
])
def test_occupancy_status_follows_threshold(client, db_path, environment):
    data = post(client, make_body(environment=environment)).json()
    occupancy = data["occupancy"]
    expected = ("Occupied" if occupancy["occupancy_probability"] >= 0.60
                else "Unoccupied")
    assert occupancy["status"] == expected
    direct = main.occupancy_service.predict(
        humidity_ratio=humidity_ratio(environment["temperature"],
                                      environment["humidity"]),
        **environment)
    assert occupancy["occupancy_probability"] == (
        direct["occupancy_probability"])


def test_anomaly_model_and_threshold_parity(client):
    """A device's telemetry is scored exactly like the same readings sent
    to /api/anomaly/predict on a fresh history."""
    readings = [((44.0, 1), (12.0, 1)), ((46.0, 1), (12.2, 1)),
                ((0.0, 0), (0.0, 0)), ((85.0, 1), (15.0, 1)),
                ((45.0, 1), (35.0, 1))]
    telemetry = []
    for sequence, (fan, led) in enumerate(readings, start=1):
        body = make_body(sequence=sequence, appliances={
            "Fan": {"power_w": fan[0], "state": fan[1]},
            "LED": {"power_w": led[0], "state": led[1]}})
        telemetry.append(post(client, body).json()["appliances"])

    main.anomaly_service.reset_history()
    for index, (fan, led) in enumerate(readings):
        for appliance, (power, state) in (("Fan", fan), ("LED", led)):
            live = client.post("/api/anomaly/predict", json={
                "appliance": appliance, "power_w": power,
                "state": state}).json()["prediction"]
            result = telemetry[index][appliance]
            assert result["anomaly_score"] == live["anomaly_score"]
            assert result["status"] == live["status"]
            assert result["is_anomaly"] == live["is_anomaly"]
            assert result["threshold"] == live["threshold"] == (
                main.anomaly_service.thresholds[appliance])


def test_device_histories_are_isolated(client):
    # Device A builds up a history of normal readings
    for sequence, power in enumerate((44.0, 46.0, 45.0), start=1):
        post(client, make_body("esp32-a", sequence, appliances={
            "Fan": {"state": 1, "power_w": power},
            "LED": {"state": 1, "power_w": 12.0}}))

    # Device B's first reading is scored on an empty history, so it
    # equals the isolated demo result, not a continuation of device A
    data = post(client, make_body("esp32-b", 1)).json()["appliances"]
    for appliance, (score, status) in DEMO_SCORES.items():
        assert data[appliance]["anomaly_score"] == score
        assert data[appliance]["status"] == status

    a = main.anomaly_service.device_history_snapshot("esp32-a")
    b = main.anomaly_service.device_history_snapshot("esp32-b")
    assert list(a["Fan"]["recent_on_power"]) == [44.0, 46.0, 45.0]
    assert list(b["Fan"]["recent_on_power"]) == [85.0]


def test_interleaved_devices_equal_separate_runs(client):
    a_readings = [44.0, 46.0, 45.0, 85.0]
    b_readings = [80.0, 0.0, 45.0, 44.0]

    def body(device, sequence, power):
        return make_body(device, sequence, appliances={
            "Fan": {"state": 1 if power else 0, "power_w": power},
            "LED": {"state": 1, "power_w": 12.0}})

    interleaved = {"esp32-a": [], "esp32-b": []}
    for sequence, (a, b) in enumerate(zip(a_readings, b_readings), start=1):
        for device, power in (("esp32-a", a), ("esp32-b", b)):
            interleaved[device].append(post(client, body(
                device, sequence, power)).json()["appliances"]["Fan"][
                "anomaly_score"])

    main.anomaly_service.clear_device_history()
    for device, powers in (("esp32-c", a_readings), ("esp32-d", b_readings)):
        alone = [post(client, body(device, sequence, power)).json()[
            "appliances"]["Fan"]["anomaly_score"]
            for sequence, power in enumerate(powers, start=1)]
        original = "esp32-a" if device == "esp32-c" else "esp32-b"
        assert alone == interleaved[original]


def live_history():
    return {appliance: (history["previous_power"],
                        history["previous_state"],
                        list(history["recent_on_power"]))
            for appliance, history in main.anomaly_service.history.items()}


def test_telemetry_does_not_change_shared_live_history(client):
    for power in (44.0, 46.0):
        client.post("/api/anomaly/predict", json={
            "appliance": "Fan", "power_w": power, "state": 1})
    before = live_history()
    post(client, make_body(sequence=1))
    post(client, make_body(sequence=2))
    assert live_history() == before


def test_shared_live_history_does_not_affect_telemetry(client):
    for power in (44.0, 46.0, 45.0):
        client.post("/api/anomaly/predict", json={
            "appliance": "Fan", "power_w": power, "state": 1})
    data = post(client, make_body()).json()["appliances"]
    for appliance, (score, status) in DEMO_SCORES.items():
        assert data[appliance]["anomaly_score"] == score


def test_demo_endpoint_does_not_touch_device_history(client):
    post(client, make_body(appliances=NORMAL_APPLIANCES))
    before = main.anomaly_service.device_history_snapshot("esp32-test-01")
    for appliance, reading in DEMO_APPLIANCES.items():
        response = client.post("/api/anomaly/demo/predict", json={
            "appliance": appliance, **reading})
        assert response.status_code == 200
    assert main.anomaly_service.device_history_snapshot(
        "esp32-test-01") == before


def test_live_telemetry_does_not_use_the_demo_method(client, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("predict_isolated must not be used")

    monkeypatch.setattr(main.anomaly_service, "predict_isolated", forbidden)
    assert post(client, make_body()).status_code == 200


def test_anomaly_reset_endpoint_keeps_device_history(client):
    post(client, make_body())
    before = main.anomaly_service.device_history_snapshot("esp32-test-01")
    assert client.post("/api/anomaly/reset").status_code == 200
    assert main.anomaly_service.device_history_snapshot(
        "esp32-test-01") == before


# ---------------------------------------------------------------
# Existing APIs still work (dashboard demo values)
# ---------------------------------------------------------------

def test_existing_demo_predictions_are_unchanged(client):
    post(client, make_body())

    occupancy = client.post("/api/occupancy/predict", json={
        **DEMO_ENVIRONMENT, "humidity_ratio": DEMO_HUMIDITY_RATIO})
    assert occupancy.status_code == 200
    assert occupancy.json()["prediction"]["occupancy_probability"] == (
        0.9833333333333333)

    for appliance, (score, status) in DEMO_SCORES.items():
        demo = client.post("/api/anomaly/demo/predict", json={
            "appliance": appliance, **DEMO_APPLIANCES[appliance]})
        assert demo.status_code == 200
        assert demo.json()["prediction"]["anomaly_score"] == score
        assert demo.json()["prediction"]["status"] == status


def test_health_and_root_still_work(client):
    assert client.get("/health").status_code == 200
    assert client.get("/").status_code == 200


def test_telemetry_is_documented_in_openapi(client):
    schema = client.get("/openapi.json").json()
    operation = schema["paths"]["/api/v1/telemetry"]["post"]
    headers = [p["name"] for p in operation["parameters"]
               if p["in"] == "header"]
    assert headers == ["X-Device-Key"]
    request = schema["components"]["schemas"]["TelemetryRequest"]
    assert "source" not in request["properties"]
    assert "humidity_ratio" not in request["properties"]


def test_application_startup_with_telemetry(tmp_path, monkeypatch):
    path = tmp_path / "startup.db"
    monkeypatch.setattr(main, "settings", dataclasses.replace(
        main.settings, db_path=path, device_api_key=DEVICE_KEY,
        simulator_api_key=None))
    with TestClient(main.app) as started:
        response = post(started, make_body())
        assert response.status_code == 200
    assert counts(path)["sensor_readings"] == 1


# ---------------------------------------------------------------
# Same-device concurrency (Task 11 review)
#
# TelemetryService.process() holds one lock per device_id for the whole
# of: duplicate check, reading the device's anomaly history, scoring,
# the database transaction and the history update. These tests force
# requests to overlap and check that the result is the same as handling
# them one after the other. The lock is per process: the last test shows
# what that means for two processes.
# ---------------------------------------------------------------

THREAD_TIMEOUT = 60

# Fan powers chosen so that history matters: each score depends on the
# previous reading and the last five ON readings.
VARIED_FAN = [44.0, 46.0, 0.0, 45.0, 85.0, 44.0, 120.0, 45.0, 0.0, 46.0,
              44.0, 60.0, 45.0, 46.0, 30.0, 44.0, 45.0, 90.0, 46.0, 45.0]


def fan_body(device_id, sequence, power):
    return make_body(device_id, sequence, appliances={
        "Fan": {"state": 1 if power else 0, "power_w": power},
        "LED": {"state": 1, "power_w": 12.0}})


def run_threads(targets):
    threads = [threading.Thread(target=target) for target in targets]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=THREAD_TIMEOUT)
    # No deadlock: every request finished
    assert not any(thread.is_alive() for thread in threads)


def stored_fan_readings(db_path, device_id):
    """(sequence, power) in the order the transactions committed."""
    return [(r["sequence"], r["power_w"]) for r in rows(
        db_path, "SELECT r.sequence, a.power_w FROM sensor_readings r "
        "JOIN appliance_readings a ON a.sensor_reading_id = r.id "
        "WHERE r.device_id = ? AND a.appliance_name = 'Fan' ORDER BY r.id",
        (device_id,))]


def sequential_fan_scores(powers):
    """Scores for these Fan readings handled strictly one after another,
    computed with the existing /api/anomaly/predict code path
    (AnomalyDetectionService.predict) on a fresh shared history."""
    main.anomaly_service.reset_history("Fan")
    try:
        return [main.anomaly_service.predict(
            "Fan", power, 1 if power else 0)["anomaly_score"]
            for power in powers]
    finally:
        main.anomaly_service.reset_history("Fan")


def assert_history_matches(device_id, powers):
    history = main.anomaly_service.device_history_snapshot(device_id)["Fan"]
    assert history["previous_power"] == powers[-1]
    assert history["previous_state"] == (1 if powers[-1] else 0)
    assert list(history["recent_on_power"]) == [
        power if power else None for power in powers][-5:]


@pytest.fixture
def pause_first_store(monkeypatch):
    """Holds the first matching request inside the critical section:
    after scoring, before its database transaction."""
    real_store = telemetry_module.TelemetryService._store
    state = {"device": None, "entered": threading.Event(),
             "release": threading.Event()}

    def store(self, db_path, device_id, *args, **kwargs):
        if device_id == state["device"] and not state["entered"].is_set():
            state["entered"].set()
            assert state["release"].wait(THREAD_TIMEOUT)
        return real_store(self, db_path, device_id, *args, **kwargs)

    monkeypatch.setattr(telemetry_module.TelemetryService, "_store", store)
    return state


def test_overlapping_sequences_are_serialized(client, db_path,
                                              pause_first_store,
                                              model_calls):
    """Sequence 10 is held after scoring, before its commit. Sequence 11
    must not read the history or run the models until 10 has committed,
    so it cannot be scored against stale history."""
    pause_first_store["device"] = "esp32-test-01"
    responses = {}

    def send(sequence, power):
        def target():
            responses[sequence] = post(TestClient(
                main.app, raise_server_exceptions=False),
                fan_body("esp32-test-01", sequence, power))
        return target

    first = threading.Thread(target=send(10, 44.0))
    first.start()
    assert pause_first_store["entered"].wait(THREAD_TIMEOUT)
    assert model_calls["anomaly"] == 1

    second = threading.Thread(target=send(11, 85.0))
    second.start()
    second.join(timeout=1.0)
    # Still waiting for the device lock: no scoring, nothing stored
    assert second.is_alive()
    assert model_calls == {"occupancy": 1, "anomaly": 1}
    assert counts(db_path)["sensor_readings"] == 0

    pause_first_store["release"].set()
    first.join(timeout=THREAD_TIMEOUT)
    second.join(timeout=THREAD_TIMEOUT)
    assert not first.is_alive() and not second.is_alive()

    assert responses[10].status_code == responses[11].status_code == 200
    assert stored_fan_readings(db_path, "esp32-test-01") == [
        (10, 44.0), (11, 85.0)]
    # Sequence 11 was scored on a history that already contained 10
    expected = sequential_fan_scores([44.0, 85.0])
    assert [responses[s].json()["appliances"]["Fan"]["anomaly_score"]
            for s in (10, 11)] == expected
    assert_history_matches("esp32-test-01", [44.0, 85.0])


DUPLICATE_DETAIL = ("Telemetry with this device_id and sequence has "
                    "already been processed.")
OUT_OF_ORDER_DETAIL = ("Sequence must be greater than the last accepted "
                       "sequence for this device.")


def check_ordered_outcome(db_path, device, results):
    """results: (sequence, response) for one device, sent concurrently.

    With strict ordering, which requests succeed depends on arrival
    order, so the test checks the guarantees instead of a fixed outcome:
    * the stored sequences strictly increase in commit order;
    * every 200 is stored, every other request is 409 and stored nothing;
    * no stale scoring: replaying the stored readings one by one gives
      exactly the scores the accepted requests received;
    * no lost updates: the history holds the stored readings;
    * anomaly events belong to accepted requests only.
    Returns the stored (sequence, power) list."""
    committed = stored_fan_readings(db_path, device)
    sequences = [sequence for sequence, _ in committed]
    assert sequences == sorted(set(sequences))

    accepted = [(sequence, response) for sequence, response in results
                if response.status_code == 200]
    rejected = [response for _, response in results
                if response.status_code != 200]
    assert sorted(sequence for sequence, _ in accepted) == sequences
    for response in rejected:
        assert response.status_code == 409
        assert response.json()["detail"] in (DUPLICATE_DETAIL,
                                             OUT_OF_ORDER_DETAIL)

    by_sequence = dict(accepted)
    powers = [power for _, power in committed]
    assert [by_sequence[sequence].json()["appliances"]["Fan"]
            ["anomaly_score"] for sequence in sequences] == (
        sequential_fan_scores(powers))
    assert_history_matches(device, powers)

    with connect(db_path) as conn:
        stored_events = conn.execute(
            "SELECT COUNT(*) FROM anomaly_events e "
            "JOIN appliance_readings a ON a.id = e.appliance_reading_id "
            "JOIN sensor_readings r ON r.id = a.sensor_reading_id "
            "WHERE r.device_id = ?", (device,)).fetchone()[0]
    assert stored_events == sum(
        response.json()["appliances"][name]["is_anomaly"]
        for _, response in accepted for name in ("Fan", "LED"))
    return committed


def send_concurrently(work):
    """work: (device, sequence, power); all released together.
    Returns {device: [(sequence, response), ...]}."""
    barrier = threading.Barrier(len(work))
    results = {}
    guard = threading.Lock()

    def target_for(device, sequence, power):
        def target():
            own_client = TestClient(main.app, raise_server_exceptions=False)
            barrier.wait()
            response = post(own_client, fan_body(device, sequence, power))
            with guard:
                results.setdefault(device, []).append((sequence, response))
        return target

    run_threads([target_for(*item) for item in work])
    return results


def test_concurrent_sequences_lose_no_history_updates(client, db_path):
    """20 different sequences for one device, released together. Only an
    increasing series can be stored; everything accepted is scored on
    the up-to-date history and nothing is lost."""
    device = "esp32-test-01"
    results = send_concurrently([
        (device, sequence, power)
        for sequence, power in enumerate(VARIED_FAN, start=100)])[device]
    assert len(results) == len(VARIED_FAN)
    committed = check_ordered_outcome(db_path, device, results)
    assert committed                      # at least one was accepted
    assert counts(db_path)["occupancy_predictions"] == len(committed)
    assert counts(db_path)["appliance_readings"] == 2 * len(committed)

    # The next reading continues from that history
    following = post(client, fan_body(device, 500, 85.0))
    assert following.status_code == 200
    assert following.json()["appliances"]["Fan"]["anomaly_score"] == (
        sequential_fan_scores([p for _, p in committed] + [85.0])[-1])


def test_concurrent_duplicates_and_new_sequences_mixed(client, db_path):
    """Four copies of each of 5 sequences at once: no sequence is stored
    twice, and the outcome obeys the ordering guarantees."""
    device = "esp32-test-01"
    powers = {1: 44.0, 2: 46.0, 3: 85.0, 4: 45.0, 5: 0.0}
    results = send_concurrently([
        (device, s, p) for s, p in powers.items() for _ in range(4)])[device]
    committed = check_ordered_outcome(db_path, device, results)
    assert all(powers[sequence] == power for sequence, power in committed)
    assert sum(r.status_code == 200 for _, r in results) == len(committed)
    assert sum(r.status_code == 409 for _, r in results) == (
        20 - len(committed))


def test_failure_releases_the_device_lock(client, db_path, monkeypatch):
    """A request that fails inside the critical section does not block
    the next request for the same device."""
    real_store = telemetry_module.TelemetryService._store
    calls = []

    def store(self, *args, **kwargs):
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError("simulated failure")
        return real_store(self, *args, **kwargs)

    monkeypatch.setattr(telemetry_module.TelemetryService, "_store", store)
    assert post(client, fan_body("esp32-test-01", 1, 44.0)).status_code == 500
    # From another thread, so a lock left held would block it (and fail
    # the timeout check in run_threads)
    results = []
    run_threads([lambda: results.append(post(
        TestClient(main.app, raise_server_exceptions=False),
        fan_body("esp32-test-01", 2, 46.0)).status_code)])
    assert results == [200]
    assert_history_matches("esp32-test-01", [46.0])


def test_other_devices_are_not_blocked(client, db_path, pause_first_store):
    """While device A is held inside its critical section, device B is
    processed normally: the lock is per device, not global."""
    pause_first_store["device"] = "esp32-a"
    held = {}

    def send_a():
        held["a"] = post(TestClient(main.app, raise_server_exceptions=False),
                         fan_body("esp32-a", 1, 44.0))

    first = threading.Thread(target=send_a)
    first.start()
    assert pause_first_store["entered"].wait(THREAD_TIMEOUT)

    response = post(client, fan_body("esp32-b", 1, 85.0))
    assert response.status_code == 200
    assert first.is_alive()          # A is still held

    pause_first_store["release"].set()
    first.join(timeout=THREAD_TIMEOUT)
    assert not first.is_alive()
    assert held["a"].status_code == 200
    assert_history_matches("esp32-a", [44.0])
    assert_history_matches("esp32-b", [85.0])


def test_concurrent_devices_keep_separate_histories(client, db_path):
    """4 devices x 6 sequences, all at once. Each device's outcome obeys
    the ordering guarantees on its own; no device affects another."""
    devices = {f"esp32-{n}": VARIED_FAN[n * 4:n * 4 + 6] for n in range(4)}
    results = send_concurrently([
        (device, sequence, power)
        for device, powers in devices.items()
        for sequence, power in enumerate(powers, start=1)])
    for device, powers in devices.items():
        committed = check_ordered_outcome(db_path, device, results[device])
        assert committed
        assert all(powers[sequence - 1] == power
                   for sequence, power in committed)


def test_lock_is_per_process_not_cross_process(db_path):
    """Documents the limit of the protection. Two TelemetryService
    instances with their own locks and in-memory histories stand for two
    backend processes. The database still stores each sequence once, but
    each process scores against its own history, so the histories
    diverge. The backend is therefore supported as ONE process only."""
    def process_like_service():
        anomaly = copy.copy(main.anomaly_service)
        anomaly.device_history = {}
        anomaly.lock = threading.Lock()
        return telemetry_module.TelemetryService(main.occupancy_service,
                                                 anomaly)

    first, second = process_like_service(), process_like_service()
    request_1 = main.TelemetryRequest(**fan_body("esp32-test-01", 1, 44.0))
    request_2 = main.TelemetryRequest(**fan_body("esp32-test-01", 2, 85.0))

    first.process(request_1, "esp32", db_path)
    result = second.process(request_2, "esp32", db_path)

    # Database: both sequences stored once. Ordering is checked against
    # the database, so it holds across processes too
    assert counts(db_path)["sensor_readings"] == 2
    with pytest.raises(telemetry_module.SequenceOutOfOrder):
        second.process(request_1, "esp32", db_path)
    with pytest.raises(telemetry_module.DuplicateSubmission):
        first.process(request_2, "esp32", db_path)

    # In memory: process 2 never saw sequence 1, so it scored sequence 2
    # as the device's first reading (not the sequential result)
    first_reading = sequential_fan_scores([85.0])[0]
    sequential = sequential_fan_scores([44.0, 85.0])[1]
    assert result["appliances"]["Fan"]["anomaly_score"] == first_reading
    assert first_reading != sequential


# ---------------------------------------------------------------
# Monotonic sequence numbers (Task 11.2)
#
# A device's sequence numbers must strictly increase. The highest
# accepted sequence is the highest one stored in the database, so only
# committed telemetry counts.
# ---------------------------------------------------------------

def highest_stored_sequence(db_path, device_id="esp32-test-01"):
    return rows(db_path, "SELECT MAX(sequence) AS s FROM sensor_readings "
                "WHERE device_id = ?", (device_id,))[0]["s"]


@pytest.mark.parametrize("sequences", [(10, 11), (11, 12), (0, 1),
                                       (10, 15), (1, 2**63 - 1)])
def test_increasing_sequences_are_accepted(client, db_path, sequences):
    for sequence in sequences:
        assert post(client, make_body(sequence=sequence)).status_code == 200
    assert highest_stored_sequence(db_path) == sequences[-1]
    assert counts(db_path)["sensor_readings"] == 2


def test_lower_sequence_is_rejected(client, db_path, model_calls):
    assert post(client, make_body(sequence=11)).status_code == 200
    before = counts(db_path)
    last_seen = rows(db_path, "SELECT last_seen_at FROM devices")
    history = main.anomaly_service.device_history_snapshot("esp32-test-01")

    response = post(client, make_body(sequence=10))
    assert response.status_code == 409
    assert response.json() == {"detail": OUT_OF_ORDER_DETAIL}
    # No model run, no record, no last_seen_at update, no history change
    assert model_calls == {"occupancy": 1, "anomaly": 1}
    assert counts(db_path) == before
    assert rows(db_path, "SELECT last_seen_at FROM devices") == last_seen
    assert main.anomaly_service.device_history_snapshot(
        "esp32-test-01") == history


def test_equal_sequence_is_rejected_as_duplicate(client, db_path,
                                                 model_calls):
    assert post(client, make_body(sequence=11)).status_code == 200
    response = post(client, make_body(sequence=11))
    assert response.status_code == 409
    assert response.json() == {"detail": DUPLICATE_DETAIL}
    assert model_calls == {"occupancy": 1, "anomaly": 1}
    assert counts(db_path)["sensor_readings"] == 1


def test_skipped_sequences_cannot_be_filled_in_later(client, db_path):
    # Gaps are allowed (lost messages), but a late message for a skipped
    # number is rejected
    assert post(client, make_body(sequence=10)).status_code == 200
    assert post(client, make_body(sequence=15)).status_code == 200
    response = post(client, make_body(sequence=12))
    assert response.status_code == 409
    assert response.json() == {"detail": OUT_OF_ORDER_DETAIL}
    assert post(client, make_body(sequence=16)).status_code == 200
    assert [r["sequence"] for r in rows(
        db_path, "SELECT sequence FROM sensor_readings ORDER BY id")] == [
        10, 15, 16]


def test_rejected_sequence_logs_category_only(client, captured_logs):
    post(client, make_body(sequence=11))
    post(client, make_body(sequence=10))
    logs = captured_logs()
    assert "(HTTP 409, SequenceOutOfOrder)" in logs


def test_failed_transaction_does_not_advance_the_sequence(client, db_path):
    assert post(client, make_body(sequence=10)).status_code == 200
    add_failure(db_path, "sensor_readings")
    assert post(client, make_body(sequence=12)).status_code == 500
    remove_failure(db_path)
    assert highest_stored_sequence(db_path) == 10

    # 11 is still accepted: the failed 12 never counted
    assert post(client, make_body(sequence=11)).status_code == 200
    # ...and so is a retry of 12
    assert post(client, make_body(sequence=12)).status_code == 200
    assert highest_stored_sequence(db_path) == 12


def test_failed_transaction_then_retry_of_same_sequence(client, db_path):
    assert post(client, make_body(sequence=10)).status_code == 200
    add_failure(db_path, "anomaly_events")
    assert post(client, make_body(sequence=11)).status_code == 500
    remove_failure(db_path)
    response = post(client, make_body(sequence=11))
    assert response.status_code == 200
    assert highest_stored_sequence(db_path) == 11


def test_sequence_counters_are_independent_per_device(client, db_path):
    assert post(client, make_body("esp32-a", 100)).status_code == 200
    assert post(client, make_body("esp32-b", 1)).status_code == 200
    assert post(client, make_body("esp32-b", 2)).status_code == 200
    assert post(client, make_body("esp32-a", 50)).status_code == 409
    assert post(client, make_body("esp32-b", 3)).status_code == 200
    assert highest_stored_sequence(db_path, "esp32-a") == 100
    assert highest_stored_sequence(db_path, "esp32-b") == 3


def test_simulator_and_esp32_counters_are_independent(client, db_path):
    assert post(client, make_body("esp32-a", 100)).status_code == 200
    assert post(client, make_body("sim-a", 1), SIMULATOR).status_code == 200


def test_lower_sequence_waiting_on_the_lock_is_rejected(client, db_path,
                                                        pause_first_store,
                                                        model_calls):
    """11 is held inside the critical section; 10 arrives meanwhile.
    10 waits for the device lock, then sees 11 stored and is rejected
    without running the models."""
    pause_first_store["device"] = "esp32-test-01"
    responses = {}

    def send(sequence):
        def target():
            responses[sequence] = post(TestClient(
                main.app, raise_server_exceptions=False),
                make_body(sequence=sequence))
        return target

    first = threading.Thread(target=send(11))
    first.start()
    assert pause_first_store["entered"].wait(THREAD_TIMEOUT)
    second = threading.Thread(target=send(10))
    second.start()
    second.join(timeout=1.0)
    assert second.is_alive()        # waiting for the device lock

    pause_first_store["release"].set()
    for thread in (first, second):
        thread.join(timeout=THREAD_TIMEOUT)
        assert not thread.is_alive()

    assert responses[11].status_code == 200
    assert responses[10].status_code == 409
    assert responses[10].json() == {"detail": OUT_OF_ORDER_DETAIL}
    assert model_calls == {"occupancy": 1, "anomaly": 1}
    assert [r["sequence"] for r in rows(
        db_path, "SELECT sequence FROM sensor_readings")] == [11]
    history = main.anomaly_service.device_history_snapshot("esp32-test-01")
    assert list(history["Fan"]["recent_on_power"]) == [85.0]


def test_ordering_is_rechecked_inside_the_transaction(client, db_path,
                                                      monkeypatch):
    """Another process stores sequence 20 after this request's first
    check but before its transaction. The check inside the transaction
    rejects sequence 15, and nothing of it is kept."""
    real_store = telemetry_module.TelemetryService._store

    def other_process_wins(self, *args, **kwargs):
        with connect(db_path) as conn:
            conn.execute("INSERT INTO devices (device_id, name, "
                         "device_type) VALUES ('esp32-test-01', 'x', "
                         "'esp32')")
            conn.execute("INSERT INTO sensor_readings (device_id, sequence, "
                         "temperature, humidity, light, co2, source) VALUES "
                         "('esp32-test-01', 20, 21.0, 30.0, 0.0, 450.0, "
                         "'esp32')")
        return real_store(self, *args, **kwargs)

    monkeypatch.setattr(telemetry_module.TelemetryService, "_store",
                        other_process_wins)
    response = post(client, make_body(sequence=15))
    assert response.status_code == 409
    assert response.json() == {"detail": OUT_OF_ORDER_DETAIL}
    assert counts(db_path) == {
        "devices": 1, "sensor_readings": 1, "occupancy_predictions": 0,
        "appliance_readings": 0, "anomaly_events": 0}
    assert main.anomaly_service.device_history_snapshot(
        "esp32-test-01") is None


def test_unique_index_still_rejects_duplicates(client, db_path,
                                               monkeypatch):
    """Duplicate protection does not depend on the ordering check: with
    the check switched off, the database's unique index still rejects
    the duplicate, and the endpoint still answers 409."""
    assert post(client, make_body(sequence=5)).status_code == 200
    before = counts(db_path)
    monkeypatch.setattr(telemetry_module, "_check_sequence_order",
                        lambda conn, device_id, sequence: None)
    response = post(client, make_body(sequence=5))
    assert response.status_code == 409
    assert response.json() == {"detail": DUPLICATE_DETAIL}
    assert counts(db_path) == before


def test_highest_sequence_lookup_uses_the_unique_index(db_path):
    with connect(db_path) as conn:
        plan = " ".join(row["detail"] for row in conn.execute(
            "EXPLAIN QUERY PLAN SELECT MAX(sequence) FROM sensor_readings "
            "WHERE device_id = ? AND sequence IS NOT NULL", ("x",)))
    assert "ux_sensor_readings_device_sequence" in plan
