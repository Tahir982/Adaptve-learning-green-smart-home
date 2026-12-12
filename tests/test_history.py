"""Task 13 tests: read-only history and monitoring endpoints.

    GET /api/v1/devices
    GET /api/v1/history/environment | occupancy | appliances | anomalies

Every test uses a temporary database. Realistic data is sent through
the real telemetry endpoint (simulator key) or the software simulator;
direct SQL is used only for exact timestamps (ties and boundaries),
which the API cannot produce. The development database
data/smart_home.db is never used.

Clients: FastAPI's TestClient reports the client address it is given,
so loopback (127.0.0.1, ::1) and LAN clients can be simulated.
"""

import copy
import dataclasses
import inspect
import logging
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import main as backend
from backend.api import history_schemas
from backend.api.history_schemas import parse_query_timestamp
from backend.database import (
    connect,
    connect_readonly,
    initialize_database,
    utc_timestamp
)
from backend.services import history_service
from simulator import main as sim_main

SIMULATOR_KEY = "test-simulator-key-for-history-1"
DEVICE_KEY = "test-esp32-key-for-history-0001"

HISTORY_PATHS = (
    "/api/v1/history/environment",
    "/api/v1/history/occupancy",
    "/api/v1/history/appliances",
    "/api/v1/history/anomalies",
)
APPLIANCE_PATHS = ("/api/v1/history/appliances", "/api/v1/history/anomalies")
ALL_PATHS = ("/api/v1/devices",) + HISTORY_PATHS

TABLES = ("devices", "sensor_readings", "occupancy_predictions",
          "appliance_readings", "anomaly_events")

ITEM_KEYS = {
    "/api/v1/devices": {"device_id", "device_type", "name", "created_at",
                        "last_seen_at"},
    "/api/v1/history/environment": {
        "reading_id", "sequence", "received_at", "device_timestamp",
        "source", "temperature", "humidity", "light", "co2"},
    "/api/v1/history/occupancy": {
        "reading_id", "sequence", "received_at", "source", "status",
        "probability", "threshold"},
    "/api/v1/history/appliances": {
        "appliance_reading_id", "reading_id", "sequence", "received_at",
        "source", "appliance_name", "state", "power_w"},
    "/api/v1/history/anomalies": {
        "event_id", "appliance_reading_id", "reading_id", "sequence",
        "received_at", "source", "appliance_name", "state", "power_w",
        "anomaly_score", "threshold", "severity"},
}

T0 = datetime(2026, 12, 12, 10, 0, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------

@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "history_test.db"
    initialize_database(path)
    return path


@pytest.fixture
def settings_for(monkeypatch):
    def apply(path):
        monkeypatch.setattr(backend, "settings", dataclasses.replace(
            backend.settings, db_path=path, device_api_key=DEVICE_KEY,
            simulator_api_key=SIMULATOR_KEY))
    return apply


def client_at(host):
    return TestClient(backend.app, raise_server_exceptions=False,
                      client=(host, 50000))


@pytest.fixture
def local(db_path, settings_for):
    """IPv4 loopback client on the real backend (temporary database)."""
    settings_for(db_path)
    return client_at("127.0.0.1")


@pytest.fixture
def lan(local):
    """A client on the local network, same backend and database."""
    return client_at("192.168.1.20")


@pytest.fixture(autouse=True)
def clean_anomaly_history():
    backend.anomaly_service.reset_history()
    backend.anomaly_service.clear_device_history()
    yield
    backend.anomaly_service.reset_history()
    backend.anomaly_service.clear_device_history()


def payload(device_id, sequence, fan=(1, 45.0), led=(1, 12.0),
            environment=(21.8, 27.0, 455.0, 950.0), timestamp=None):
    body = {
        "device_id": device_id,
        "sequence": sequence,
        "environment": dict(zip(("temperature", "humidity", "light", "co2"),
                                environment)),
        "appliances": {"Fan": {"state": fan[0], "power_w": fan[1]},
                       "LED": {"state": led[0], "power_w": led[1]}},
    }
    if timestamp is not None:
        body["timestamp"] = timestamp
    return body


def send(http, body, key=SIMULATOR_KEY):
    response = http.post("/api/v1/telemetry", json=body,
                         headers={"X-Device-Key": key})
    assert response.status_code == 200, response.text
    return response.json()


def run_simulator(http, db_path, scenario, device_id):
    env = {"SMART_HOME_SIMULATOR_API_KEY": SIMULATOR_KEY,
           "SMART_HOME_DB_PATH": str(db_path),
           "SMART_HOME_SIMULATOR_INTERVAL": "0"}
    code = sim_main.main(["--scenario", scenario, "--device-id", device_id],
                         env=env, http=http, out=lambda *args: None,
                         sleep=lambda seconds: None)
    assert code == 0


def ts(moment):
    return utc_timestamp(moment)


def insert_fixture(db_path, device_id, times, device_type="simulator",
                   anomalies=("Fan",)):
    """Direct SQL, only for exact timestamps. One sensor reading per
    time, with its prediction, Fan and LED readings and anomaly events
    for the appliances named in `anomalies`. Returns the reading ids."""
    ids = []
    with connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT OR IGNORE INTO devices (device_id, name, device_type) "
            "VALUES (?, ?, ?)", (device_id, "Fixture", device_type))
        start = conn.execute(
            "SELECT COALESCE(MAX(sequence), -1) + 1 FROM sensor_readings "
            "WHERE device_id = ?", (device_id,)).fetchone()[0]
        for offset, received in enumerate(times):
            reading_id = conn.execute(
                "INSERT INTO sensor_readings (device_id, sequence, "
                "temperature, humidity, light, co2, received_at, source) "
                "VALUES (?, ?, 21.8, 27.0, 455.0, 950.0, ?, 'simulated')",
                (device_id, start + offset, received)).lastrowid
            conn.execute(
                "INSERT INTO occupancy_predictions (sensor_reading_id, "
                "predicted_status, occupancy_probability, threshold, "
                "model_name, created_at) VALUES (?, 'Occupied', 0.9, 0.6, "
                "'fixture', ?)", (reading_id, received))
            for name, power in (("Fan", 45.0), ("LED", 12.0)):
                appliance_id = conn.execute(
                    "INSERT INTO appliance_readings (sensor_reading_id, "
                    "appliance_name, state, power_w, received_at) "
                    "VALUES (?, ?, 1, ?, ?)",
                    (reading_id, name, power, received)).lastrowid
                if name in anomalies:
                    conn.execute(
                        "INSERT INTO anomaly_events (appliance_reading_id, "
                        "anomaly_score, threshold, severity, description, "
                        "created_at) VALUES (?, 0.2, 0.1, 'warning', "
                        "'fixture', ?)", (appliance_id, received))
            ids.append(reading_id)
        conn.execute("COMMIT")
    return ids


def dump(db_path):
    """Every row of every table, to prove nothing changed."""
    with connect(db_path) as conn:
        return {table: [tuple(row) for row in conn.execute(
                    f"SELECT * FROM {table} ORDER BY rowid")]
                for table in TABLES}


def get_all(http, path, **params):
    """Follow pages of 1000 and return every item."""
    items, offset = [], 0
    while True:
        body = http.get(path, params={**params, "limit": 1000,
                                      "offset": offset}).json()
        items += body["items"]
        if not body["pagination"]["has_more"]:
            return items
        offset += 1000


def errors_at(response, field):
    assert response.status_code == 422, response.text
    return [error for error in response.json()["detail"]
            if error["loc"] == ["query", field]]


# ---------------------------------------------------------------
# Loopback-only access
# ---------------------------------------------------------------

@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "::ffff:127.0.0.1"])
def test_loopback_clients_are_allowed(db_path, settings_for, host):
    settings_for(db_path)
    http = client_at(host)
    send(http, payload("sim-a", 0))
    for path in ALL_PATHS:
        response = http.get(path, params={} if path == "/api/v1/devices"
                            else {"device_id": "sim-a"})
        assert response.status_code == 200, (path, response.text)
        if not path.endswith("anomalies"):     # a normal reading
            assert response.json()["items"]


@pytest.mark.parametrize("host", [
    "192.168.1.20", "10.0.0.5", "172.16.0.9", "8.8.8.8", "0.0.0.0",
    "127.0.0.2", "127.1.2.3", "::2", "fe80::1", "::ffff:192.168.1.20",
    "testclient", "localhost", ""])
def test_non_loopback_clients_are_refused(local, host):
    send(local, payload("sim-a", 0))
    http = client_at(host)
    for path in ALL_PATHS:
        response = http.get(path, params={} if path == "/api/v1/devices"
                            else {"device_id": "sim-a"})
        assert response.status_code == 403, (host, path)
        assert response.json() == {"detail": backend.LOOPBACK_ONLY_DETAIL}


def test_lan_client_receives_no_history_data(local, lan, db_path):
    send(local, payload("sim-secret-room", 0, fan=(1, 100.0)))
    for path in ALL_PATHS:
        response = lan.get(path, params={} if path == "/api/v1/devices"
                           else {"device_id": "sim-secret-room"})
        assert response.status_code == 403
        assert set(response.json()) == {"detail"}
        text = response.text
        for leaked in ("sim-secret-room", "items", "received_at", "455",
                       "100.0", "simulated", "Occupied"):
            assert leaked not in text


def test_refusal_happens_before_validation(lan):
    # Invalid, unknown and repeated parameters still get 403, not 422,
    # so a refused client learns nothing about the API's rules.
    for query in ("", "?device_id=../x", "?device_id=a&limit=0",
                  "?device_id=a&device_id=b", "?device_id=a&secret=1",
                  "?device_id=a&start_time=yesterday"):
        for path in ALL_PATHS:
            assert lan.get(path + query).status_code == 403


@pytest.mark.parametrize("headers", [
    {"X-Forwarded-For": "127.0.0.1"},
    {"X-Forwarded-For": "::1"},
    {"X-Real-IP": "127.0.0.1"},
    {"Forwarded": "for=127.0.0.1"},
    {"Host": "127.0.0.1:8000"},
    {"Origin": "http://127.0.0.1:5500"},
])
def test_forwarding_headers_cannot_unlock_history(lan, headers):
    for path in ALL_PATHS:
        response = lan.get(path, params={"device_id": "sim-a"}
                           if path != "/api/v1/devices" else {},
                           headers=headers)
        assert response.status_code == 403


def test_forwarding_headers_do_not_block_loopback(local):
    send(local, payload("sim-a", 0))
    response = local.get("/api/v1/history/environment",
                         params={"device_id": "sim-a"},
                         headers={"X-Forwarded-For": "192.168.1.20"})
    assert response.status_code == 200


def test_loopback_check_unit():
    allowed = ("127.0.0.1", "::1", "::ffff:127.0.0.1")
    refused = (None, "", "localhost", "testclient", "127.0.0.2", "::2",
               "192.168.1.20", "::ffff:10.0.0.1", "1.2.3.4.5", "::1%1",
               "127.0.0.1 ")
    for host in allowed:
        assert backend.is_loopback_client(host), host
    for host in refused:
        assert not backend.is_loopback_client(host), host


def test_telemetry_endpoint_is_not_restricted_to_loopback(lan, db_path):
    # Its access rules are unchanged: the key decides, not the address
    body = send(lan, payload("sim-lan-device", 0))
    assert body["success"] is True
    response = lan.post("/api/v1/telemetry", json=payload("sim-lan-device", 1),
                        headers={"X-Device-Key": "wrong-key-000000000000"})
    assert response.status_code == 401


def test_refusal_log_has_no_client_address(lan, caplog):
    with caplog.at_level(logging.WARNING, logger="backend.main"):
        lan.get("/api/v1/history/environment",
                params={"device_id": "sim-a"})
    text = "\n".join(record.getMessage() for record in caplog.records
                     if record.name.startswith("backend"))
    assert "HTTP 403" in text
    assert "192.168.1.20" not in text


# ---------------------------------------------------------------
# Devices
# ---------------------------------------------------------------

def test_devices_empty_database(local):
    response = local.get("/api/v1/devices")
    assert response.status_code == 200
    assert response.json() == {
        "success": True,
        "pagination": {"limit": 100, "offset": 0, "returned": 0,
                       "total": 0, "has_more": False},
        "items": [],
    }


def test_devices_listed_in_order_without_status(local, db_path):
    send(local, payload("sim-b", 0))
    send(local, payload("esp32-a", 0), key=DEVICE_KEY)
    send(local, payload("sim-a", 0))
    body = local.get("/api/v1/devices").json()
    assert [item["device_id"] for item in body["items"]] == [
        "esp32-a", "sim-a", "sim-b"]
    for item in body["items"]:
        assert set(item) == ITEM_KEYS["/api/v1/devices"]
        assert "status" not in item
    types = {item["device_id"]: item["device_type"] for item in body["items"]}
    assert types == {"esp32-a": "esp32", "sim-a": "simulator",
                     "sim-b": "simulator"}
    stored = {device: (created, seen)
              for device, created, seen in _devices(db_path)}
    for item in body["items"]:
        assert (item["created_at"], item["last_seen_at"]) == \
            stored[item["device_id"]]

    page = local.get("/api/v1/devices", params={"limit": 1, "offset": 1})
    assert page.json()["items"][0]["device_id"] == "sim-a"
    assert page.json()["pagination"] == {"limit": 1, "offset": 1,
                                         "returned": 1, "total": 3,
                                         "has_more": True}


def _devices(db_path):
    with connect(db_path) as conn:
        return [(r["device_id"], r["created_at"], r["last_seen_at"])
                for r in conn.execute("SELECT * FROM devices")]


def test_devices_rejects_history_parameters(local):
    for params in ({"device_id": "sim-a"}, {"start_time": "2026-01-01T00:00:00Z"},
                   {"appliance_name": "Fan"}):
        response = local.get("/api/v1/devices", params=params)
        assert response.status_code == 422
        assert response.json()["detail"][0]["type"] == "extra_forbidden"


# ---------------------------------------------------------------
# Content correctness (seeded through the telemetry API)
# ---------------------------------------------------------------

def test_environment_and_occupancy_match_telemetry(local):
    sent, answers = [], []
    for sequence, environment in enumerate([
            (21.8, 27.0, 455.0, 950.0), (20.2, 26.2, 0.0, 446.0),
            (22.4, 30.5, 380.0, 1100.0)]):
        body = payload("sim-a", sequence, environment=environment,
                       timestamp=f"2026-12-12T10:0{sequence}:00+05:00")
        sent.append(body)
        answers.append(send(local, body))

    environment = local.get("/api/v1/history/environment",
                            params={"device_id": "sim-a"}).json()
    occupancy = local.get("/api/v1/history/occupancy",
                          params={"device_id": "sim-a"}).json()
    # Newest first
    for item, body, answer in zip(environment["items"], reversed(sent),
                                  reversed(answers)):
        assert set(item) == ITEM_KEYS["/api/v1/history/environment"]
        assert item["sequence"] == body["sequence"]
        assert item["source"] == "simulated"
        assert item["received_at"] == answer["received_at"]
        assert item["device_timestamp"] == answer["device_timestamp"]
        for field in ("temperature", "humidity", "light", "co2"):
            assert item[field] == body["environment"][field]
    for item, answer in zip(occupancy["items"], reversed(answers)):
        assert set(item) == ITEM_KEYS["/api/v1/history/occupancy"]
        assert item["status"] == answer["occupancy"]["status"]
        assert item["probability"] == answer["occupancy"][
            "occupancy_probability"]
        assert item["threshold"] == answer["occupancy"]["threshold"]
    # Same readings in both endpoints
    assert [i["reading_id"] for i in environment["items"]] == \
        [i["reading_id"] for i in occupancy["items"]]
    assert [i["status"] for i in occupancy["items"]] == [
        answers[2]["occupancy"]["status"], "Unoccupied", "Occupied"]
    # The device time was converted to UTC
    assert environment["items"][-1]["device_timestamp"] == \
        "2026-12-12T05:00:00.000Z"


def test_appliances_match_telemetry_and_claim_no_anomaly_result(local):
    send(local, payload("sim-a", 0, fan=(1, 45.2), led=(0, 0.0)))
    send(local, payload("sim-a", 1, fan=(0, 0.0), led=(1, 11.9)))
    items = local.get("/api/v1/history/appliances",
                      params={"device_id": "sim-a"}).json()["items"]
    assert [(i["sequence"], i["appliance_name"], i["state"], i["power_w"])
            for i in items] == [
        (1, "Fan", "OFF", 0.0), (1, "LED", "ON", 11.9),
        (0, "Fan", "ON", 45.2), (0, "LED", "OFF", 0.0)]
    for item in items:
        assert set(item) == ITEM_KEYS["/api/v1/history/appliances"]
        # No field says "normal": a missing event is not a confirmed result
        for key in item:
            assert "anomal" not in key and "status" not in key


def test_anomalies_equal_events_reported_by_telemetry(local):
    reported = {}
    readings = [(45.0, 12.0), (44.6, 12.1), (100.0, 12.0), (101.0, 35.0),
                (45.0, 35.5), (45.0, 12.0), (0.0, 12.0)]
    for sequence, (fan, led) in enumerate(readings):
        answer = send(local, payload("sim-a", sequence, fan=(1, fan),
                                     led=(1, led)))
        for name in ("Fan", "LED"):
            result = answer["appliances"][name]
            if result["is_anomaly"]:
                reported[result["anomaly_event_id"]] = (
                    sequence, name, result["anomaly_score"],
                    result["threshold"], result["power_w"])
    assert reported, "the scenario must produce anomaly events"
    items = local.get("/api/v1/history/anomalies",
                      params={"device_id": "sim-a"}).json()["items"]
    assert {i["event_id"]: (i["sequence"], i["appliance_name"],
                            i["anomaly_score"], i["threshold"], i["power_w"])
            for i in items} == reported
    for item in items:
        assert set(item) == ITEM_KEYS["/api/v1/history/anomalies"]
        assert item["severity"] == "warning"
        assert item["state"] == "ON"
        assert item["anomaly_score"] >= item["threshold"]


def test_simulator_scenario_history_matches_database(local, db_path):
    run_simulator(local, db_path, "C", "sim-room-01")
    with connect(db_path) as conn:
        stored_events = conn.execute(
            "SELECT e.id, r.sequence, a.appliance_name FROM anomaly_events e "
            "JOIN appliance_readings a ON a.id = e.appliance_reading_id "
            "JOIN sensor_readings r ON r.id = a.sensor_reading_id "
            "ORDER BY r.received_at DESC, r.id DESC, a.appliance_name"
        ).fetchall()
        readings = conn.execute(
            "SELECT id, sequence FROM sensor_readings "
            "ORDER BY received_at DESC, id DESC").fetchall()
    events = local.get("/api/v1/history/anomalies",
                       params={"device_id": "sim-room-01"}).json()["items"]
    assert [(e["event_id"], e["sequence"], e["appliance_name"])
            for e in events] == [tuple(row) for row in stored_events]
    environment = local.get("/api/v1/history/environment",
                            params={"device_id": "sim-room-01"}).json()
    assert [(i["reading_id"], i["sequence"]) for i in environment["items"]] \
        == [tuple(row) for row in readings]
    assert environment["pagination"]["total"] == 7
    assert {i["source"] for i in environment["items"]} == {"simulated"}


def test_source_distinguishes_esp32_from_simulator(local):
    send(local, payload("esp32-a", 0), key=DEVICE_KEY)
    send(local, payload("sim-a", 0))
    for path in HISTORY_PATHS[:3]:
        assert {i["source"] for i in local.get(
            path, params={"device_id": "esp32-a"}).json()["items"]} == \
            {"esp32"}
        assert {i["source"] for i in local.get(
            path, params={"device_id": "sim-a"}).json()["items"]} == \
            {"simulated"}


def test_no_secrets_or_internal_details_in_responses(local):
    send(local, payload("sim-a", 0, fan=(1, 100.0)))
    send(local, payload("esp32-a", 0), key=DEVICE_KEY)
    text = ""
    for path in ALL_PATHS:
        for device in ("sim-a", "esp32-a"):
            params = {} if path == "/api/v1/devices" else \
                {"device_id": device}
            response = local.get(path, params=params)
            assert response.status_code == 200
            text += response.text
    for secret in (SIMULATOR_KEY, DEVICE_KEY, ".pkl", "joblib",
                   "model_name", "description", "acknowledged", "unknown",
                   "humidity_ratio"):
        assert secret not in text, secret


# ---------------------------------------------------------------
# Device isolation
# ---------------------------------------------------------------

def test_devices_with_identical_timestamps_are_isolated(local, db_path):
    times = [ts(T0 + timedelta(seconds=i)) for i in range(4)]
    ids = {device: insert_fixture(db_path, device, times[:count])
           for device, count in (("dev-a", 4), ("dev-b", 3), ("dev-c", 2))}
    for device, reading_ids in ids.items():
        for path in HISTORY_PATHS:
            body = local.get(path, params={"device_id": device}).json()
            expected = {"/api/v1/history/appliances": 2,
                        "/api/v1/history/anomalies": 1}.get(path, 1)
            assert body["device_id"] == device
            assert body["pagination"]["total"] == expected * len(reading_ids)
            assert {i["reading_id"] for i in body["items"]} == \
                set(reading_ids)


def test_anomalies_of_one_device_never_appear_for_another(local, db_path):
    run_simulator(local, db_path, "C", "sim-a")   # Fan faults
    run_simulator(local, db_path, "A", "sim-b")   # normal
    a = get_all(local, "/api/v1/history/anomalies", device_id="sim-a")
    b = get_all(local, "/api/v1/history/anomalies", device_id="sim-b")
    assert a and {i["event_id"] for i in a}.isdisjoint(
        {i["event_id"] for i in b})
    with connect(db_path) as conn:
        b_events = conn.execute(
            "SELECT COUNT(*) FROM anomaly_events e JOIN appliance_readings a "
            "ON a.id = e.appliance_reading_id JOIN sensor_readings r "
            "ON r.id = a.sensor_reading_id WHERE r.device_id = 'sim-b'"
        ).fetchone()[0]
    assert len(b) == b_events
    a_fan = get_all(local, "/api/v1/history/appliances", device_id="sim-a",
                    appliance_name="Fan")
    assert len(a_fan) == 7
    assert {i["appliance_name"] for i in a_fan} == {"Fan"}
    b_ids = {i["reading_id"] for i in get_all(
        local, "/api/v1/history/environment", device_id="sim-b")}
    assert b_ids.isdisjoint({i["reading_id"] for i in a_fan})


# ---------------------------------------------------------------
# Empty results, unknown devices and unavailable database
# ---------------------------------------------------------------

def test_registered_device_without_data_in_range(local, db_path):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    for path in HISTORY_PATHS:
        response = local.get(path, params={
            "device_id": "dev-a", "start_time": "2025-01-01T00:00:00Z",
            "end_time": "2025-02-01T00:00:00Z"})
        assert response.status_code == 200
        body = response.json()
        assert body["items"] == []
        assert body["pagination"] == {"limit": 100, "offset": 0,
                                      "returned": 0, "total": 0,
                                      "has_more": False}


def test_device_without_anomalies_returns_empty_list(local):
    send(local, payload("sim-a", 0))
    body = local.get("/api/v1/history/anomalies",
                     params={"device_id": "sim-a"}).json()
    assert body["items"] == [] and body["pagination"]["total"] == 0


def test_offset_past_the_end(local, db_path):
    insert_fixture(db_path, "dev-a", [ts(T0 + timedelta(seconds=i))
                                      for i in range(3)])
    body = local.get("/api/v1/history/environment", params={
        "device_id": "dev-a", "offset": 10}).json()
    assert body["items"] == []
    assert body["pagination"] == {"limit": 100, "offset": 10, "returned": 0,
                                  "total": 3, "has_more": False}


def test_unknown_devices_return_404(local, db_path):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    for device in ("dev-b", "DEV-A", "dev-a.", "a" * 64):
        for path in HISTORY_PATHS:
            response = local.get(path, params={"device_id": device})
            assert response.status_code == 404
            assert response.json() == {"detail": "Device not found."}


def test_fresh_database_has_no_devices(local):
    for path in HISTORY_PATHS:
        assert local.get(path, params={"device_id": "sim-room-01"}
                         ).status_code == 404


def test_missing_database_returns_503_and_is_not_created(
        tmp_path, settings_for):
    missing = tmp_path / "not-created" / "missing.db"
    settings_for(missing)
    http = client_at("127.0.0.1")
    for path in ALL_PATHS:
        response = http.get(path, params={} if path == "/api/v1/devices"
                            else {"device_id": "sim-a"})
        assert response.status_code == 503
        assert response.json() == {"detail": "Database unavailable."}
    assert not missing.exists()
    assert not missing.parent.exists()


def test_uninitialized_database_returns_503_and_stays_empty(
        tmp_path, settings_for):
    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    settings_for(empty)
    http = client_at("127.0.0.1")
    for path in ALL_PATHS:
        response = http.get(path, params={} if path == "/api/v1/devices"
                            else {"device_id": "sim-a"})
        assert response.status_code == 503
    assert empty.read_bytes() == b""


def test_locked_database_returns_503(local, monkeypatch):
    class Locked:
        def __enter__(self):
            raise sqlite3.OperationalError("database is locked")

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(history_service, "connect_readonly",
                        lambda db_path: Locked())
    for path in ALL_PATHS:
        response = local.get(path, params={} if path == "/api/v1/devices"
                             else {"device_id": "sim-a"})
        assert response.status_code == 503
        assert response.json() == {"detail": "Database unavailable."}


def test_unexpected_error_returns_generic_500(local, monkeypatch, caplog):
    def broken(*args, **kwargs):
        raise RuntimeError("internal detail must not reach the client")

    for name in ("list_devices", "environment_history", "occupancy_history",
                 "appliance_history", "anomaly_history"):
        monkeypatch.setattr(history_service, name, broken)
    for path in ALL_PATHS:
        response = local.get(path, params={} if path == "/api/v1/devices"
                             else {"device_id": "sim-a"})
        assert response.status_code == 500
        assert response.json() == {"detail": "History query failed."}
        assert "internal detail" not in response.text


# ---------------------------------------------------------------
# device_id validation
# ---------------------------------------------------------------

def test_device_id_is_required(local):
    for path in HISTORY_PATHS:
        response = local.get(path)
        assert errors_at(response, "device_id")[0]["type"] == "missing"


@pytest.mark.parametrize("device_id", [
    "", " ", "-sim", ".sim", "_sim", "a" * 65, "../x", "a/b", "a b",
    "sim;DROP TABLE devices", "sim'--", "é", "sim\n", "sim%00", "*"])
def test_invalid_device_ids_are_rejected(local, device_id):
    for path in HISTORY_PATHS:
        response = local.get(path, params={"device_id": device_id})
        assert errors_at(response, "device_id"), (path, device_id)


# ---------------------------------------------------------------
# Timestamps
# ---------------------------------------------------------------

INVALID_TIMESTAMPS = [
    "2026-12-12T10:00:00",              # no time zone
    "2026-12-12T10:00:00.123",          # no time zone
    "2026-12-12",                       # date only
    "1765533600",                       # Unix time
    "2026-12-12 10:00:00Z",             # space instead of T
    "2026-12-12T10:00:00.1234Z",        # more than 3 decimals
    "2026-12-12T10:00:00.Z",            # empty fraction
    "2026-12-12T10:00Z",                # no seconds
    "2026-12-12T10:00:00+0500",         # offset without colon
    "2026-12-12T10:00:00+05",           # incomplete offset
    "2026-12-12T10:00:00+24:00",        # offset too large
    "2026-12-12T10:00:00+05:60",        # offset minutes
    "2026-12-12T10:00:00z",             # lower-case z
    "2026-02-30T00:00:00Z",             # no such date
    "2026-13-01T00:00:00Z",             # month 13
    "2026-12-12T24:00:00Z",             # hour 24
    "2026-12-12T10:60:00Z",             # minute 60
    "2026-12-12T10:00:60Z",             # leap second not supported
    "2019-12-31T23:59:59.999Z",         # before 2020
    "2100-01-01T00:00:00.001Z",         # after 2100-01-01
    "0001-01-01T00:00:00+01:00",        # would overflow
    "9999-12-31T23:59:59-01:00",        # would overflow
    "now", "", " ", "null",
    "２０２６-12-12T10:00:00Z",          # non-ASCII digits
    "2026-12-12T10:00:00Z\n",           # trailing newline
    "+2026-12-12T10:00:00Z",
]


@pytest.mark.parametrize("value", INVALID_TIMESTAMPS)
@pytest.mark.parametrize("field", ["start_time", "end_time"])
def test_invalid_timestamps_are_rejected(local, db_path, field, value):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    for path in HISTORY_PATHS:
        response = local.get(path, params={"device_id": "dev-a",
                                           field: value})
        assert errors_at(response, field), (path, field, value)


def test_unencoded_plus_explains_the_fix(local, db_path):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    # A literal "+" in a URL query is decoded as a space
    response = local.get("/api/v1/history/environment?device_id=dev-a"
                         "&start_time=2026-12-12T15:00:00+05:00")
    message = errors_at(response, "start_time")[0]["msg"]
    assert "%2B" in message


@pytest.mark.parametrize("value, expected", [
    ("2026-12-12T10:00:00Z", "2026-12-12T10:00:00.000Z"),
    ("2026-12-12T10:00:00.5Z", "2026-12-12T10:00:00.500Z"),
    ("2026-12-12T10:00:00.12Z", "2026-12-12T10:00:00.120Z"),
    ("2026-12-12T10:00:00.123Z", "2026-12-12T10:00:00.123Z"),
    ("2026-12-12T15:00:00+05:00", "2026-12-12T10:00:00.000Z"),
    ("2026-12-12T06:30:00.250-03:30", "2026-12-12T10:00:00.250Z"),
    ("2026-12-13T00:30:00+14:30", "2026-12-12T10:00:00.000Z"),
    ("2026-12-12T10:00:00+00:00", "2026-12-12T10:00:00.000Z"),
    ("2026-12-12T10:00:00-00:00", "2026-12-12T10:00:00.000Z"),
    ("2020-01-01T00:00:00Z", "2020-01-01T00:00:00.000Z"),
    ("2019-12-31T23:00:00-01:00", "2020-01-01T00:00:00.000Z"),
    ("2028-02-29T00:00:00Z", "2028-02-29T00:00:00.000Z"),
])
def test_valid_timestamps_are_converted_to_utc(local, db_path, value,
                                                expected):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    checks = [("start_time", "end_time", "2100-01-01T00:00:00Z")]
    if expected > "2020-01-01T00:00:00.000Z":
        # As end_time it needs an earlier start_time
        checks.append(("end_time", "start_time", "2020-01-01T00:00:00Z"))
    for field, other, other_value in checks:
        response = local.get("/api/v1/history/environment", params={
            "device_id": "dev-a", field: value, other: other_value})
        assert response.status_code == 200, response.text
        assert response.json()["filters"][field] == expected


def test_latest_allowed_end_time(local, db_path):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    response = local.get("/api/v1/history/environment", params={
        "device_id": "dev-a", "end_time": "2100-01-01T00:00:00Z"})
    assert response.status_code == 200
    assert response.json()["filters"]["end_time"] == \
        "2100-01-01T00:00:00.000Z"
    assert response.json()["pagination"]["total"] == 1


def test_parse_query_timestamp_unit():
    moment = parse_query_timestamp("2026-12-12T15:00:00.007+05:00")
    assert moment == datetime(2026, 12, 12, 10, 0, 0, 7000,
                              tzinfo=timezone.utc)
    assert moment.tzinfo is timezone.utc
    for value in (None, 1765533600, b"2026-12-12T10:00:00Z"):
        with pytest.raises(ValueError):
            parse_query_timestamp(value)


def test_start_must_be_before_end(local, db_path):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    for start, end in (("2026-12-12T10:00:00Z", "2026-12-12T10:00:00Z"),
                       ("2026-12-12T10:00:00.001Z", "2026-12-12T10:00:00Z"),
                       ("2026-12-12T15:00:00+05:00", "2026-12-12T10:00:00Z")):
        for path in HISTORY_PATHS:
            response = local.get(path, params={
                "device_id": "dev-a", "start_time": start, "end_time": end})
            assert "earlier than end_time" in \
                errors_at(response, "start_time")[0]["msg"]


def test_start_in_the_future_without_end_is_rejected(local, db_path):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    response = local.get("/api/v1/history/environment", params={
        "device_id": "dev-a", "start_time": "2099-01-01T00:00:00Z"})
    assert errors_at(response, "start_time")


def test_default_end_time_is_the_request_time(local, db_path):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    before = ts(datetime.now(timezone.utc))
    body = local.get("/api/v1/history/environment",
                     params={"device_id": "dev-a"}).json()
    after = ts(datetime.now(timezone.utc))
    assert before <= body["filters"]["end_time"] <= after
    assert body["filters"]["start_time"] is None
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z",
                        body["filters"]["end_time"])


def test_echoed_end_time_keeps_pages_stable(local, db_path):
    now = datetime.now(timezone.utc)
    insert_fixture(db_path, "dev-a", [ts(now - timedelta(seconds=10 - i))
                                      for i in range(5)])
    first = local.get("/api/v1/history/environment",
                      params={"device_id": "dev-a", "limit": 2}).json()
    end = first["filters"]["end_time"]
    # A newer reading arrives between two page requests
    insert_fixture(db_path, "dev-a", [ts(datetime.now(timezone.utc)
                                         + timedelta(seconds=1))])
    second = local.get("/api/v1/history/environment", params={
        "device_id": "dev-a", "limit": 2, "offset": 2,
        "end_time": end}).json()
    seen = [i["reading_id"] for i in first["items"] + second["items"]]
    assert len(set(seen)) == 4
    assert second["pagination"]["total"] == 5


# ---------------------------------------------------------------
# Boundaries (start inclusive, end exclusive)
# ---------------------------------------------------------------

def _boundary_fixture(db_path):
    ms = timedelta(milliseconds=1)
    times = {"before": ts(T0 - ms), "at": ts(T0), "after": ts(T0 + ms)}
    ids = insert_fixture(db_path, "dev-a", list(times.values()),
                         anomalies=("Fan", "LED"))
    return dict(zip(times, ids))


def _ids(local, path, **params):
    return {i["reading_id"] for i in local.get(
        path, params={"device_id": "dev-a", **params}).json()["items"]}


@pytest.mark.parametrize("path", HISTORY_PATHS)
def test_start_time_is_inclusive(local, db_path, path):
    ids = _boundary_fixture(db_path)
    assert _ids(local, path, start_time="2026-12-12T10:00:00.000Z") == \
        {ids["at"], ids["after"]}
    assert _ids(local, path, start_time="2026-12-12T09:59:59.999Z") == \
        set(ids.values())
    assert _ids(local, path, start_time="2026-12-12T10:00:00.001Z") == \
        {ids["after"]}


@pytest.mark.parametrize("path", HISTORY_PATHS)
def test_end_time_is_exclusive(local, db_path, path):
    ids = _boundary_fixture(db_path)
    assert _ids(local, path, end_time="2026-12-12T10:00:00.000Z") == \
        {ids["before"]}
    assert _ids(local, path, end_time="2026-12-12T10:00:00.001Z") == \
        {ids["before"], ids["at"]}
    assert _ids(local, path, start_time="2026-12-12T10:00:00Z",
                end_time="2026-12-12T10:00:00.001Z") == {ids["at"]}


def test_boundaries_apply_after_utc_conversion(local, db_path):
    ids = _boundary_fixture(db_path)
    assert _ids(local, "/api/v1/history/environment",
                start_time="2026-12-12T15:00:00+05:00",
                end_time="2026-12-12T05:00:00.001-05:00") == {ids["at"]}


# ---------------------------------------------------------------
# Equal timestamps and ordering
# ---------------------------------------------------------------

def test_equal_timestamps_are_ordered_by_id(local, db_path):
    same = ts(T0)
    older = insert_fixture(db_path, "dev-a", [ts(T0 - timedelta(seconds=1))])
    tied = insert_fixture(db_path, "dev-a", [same] * 5,
                          anomalies=("Fan", "LED"))
    newer = insert_fixture(db_path, "dev-a", [ts(T0 + timedelta(seconds=1))])
    expected = newer + sorted(tied, reverse=True) + older

    for path in ("/api/v1/history/environment", "/api/v1/history/occupancy"):
        full = [i["reading_id"] for i in get_all(local, path,
                                                 device_id="dev-a")]
        assert full == expected
        # Same order on every request, and pages neither overlap nor skip
        paged = []
        for offset in range(0, 7, 2):
            paged += [i["reading_id"] for i in local.get(path, params={
                "device_id": "dev-a", "limit": 2, "offset": offset,
                "end_time": "2027-01-01T00:00:00Z"}).json()["items"]]
        assert paged == expected

    for path in APPLIANCE_PATHS:
        items = get_all(local, path, device_id="dev-a")
        order = [(i["reading_id"], i["appliance_name"]) for i in items]
        if path.endswith("anomalies"):
            assert order == [(r, n) for r in expected for n in ("Fan", "LED")
                             if r in tied or n == "Fan"]
        else:
            assert order == [(r, n) for r in expected for n in ("Fan", "LED")]
        paged = []
        for offset in range(0, len(items), 3):
            paged += [(i["reading_id"], i["appliance_name"]) for i in
                      local.get(path, params={
                          "device_id": "dev-a", "limit": 3,
                          "offset": offset}).json()["items"]]
        assert paged == order


def test_devices_with_equal_names_order(local, db_path):
    for device in ("b", "A", "a", "B-1", "0"):
        insert_fixture(db_path, device, [ts(T0)])
    names = [i["device_id"] for i in
             local.get("/api/v1/devices").json()["items"]]
    assert names == sorted(names) == ["0", "A", "B-1", "a", "b"]


# ---------------------------------------------------------------
# Pagination and limits
# ---------------------------------------------------------------

def test_pagination_defaults(local, db_path):
    insert_fixture(db_path, "dev-a", [ts(T0 + timedelta(seconds=i))
                                      for i in range(150)])
    body = local.get("/api/v1/history/environment",
                     params={"device_id": "dev-a"}).json()
    assert body["pagination"] == {"limit": 100, "offset": 0, "returned": 100,
                                  "total": 150, "has_more": True}
    last = local.get("/api/v1/history/environment",
                     params={"device_id": "dev-a", "offset": 100}).json()
    assert last["pagination"] == {"limit": 100, "offset": 100,
                                  "returned": 50, "total": 150,
                                  "has_more": False}
    assert [i["reading_id"] for i in body["items"] + last["items"]] == [
        i["reading_id"] for i in local.get(
            "/api/v1/history/environment",
            params={"device_id": "dev-a", "limit": 1000}).json()["items"]]


def test_maximum_limit_and_offset(local, db_path):
    insert_fixture(db_path, "dev-a", [ts(T0 + timedelta(milliseconds=i))
                                      for i in range(1005)])
    body = local.get("/api/v1/history/environment",
                     params={"device_id": "dev-a", "limit": 1000}).json()
    assert body["pagination"]["returned"] == 1000
    assert body["pagination"]["has_more"] is True
    for path in ALL_PATHS:
        params = {"limit": 1, "offset": 1_000_000}
        if path != "/api/v1/devices":
            params["device_id"] = "dev-a"
        response = local.get(path, params=params)
        assert response.status_code == 200
        assert response.json()["items"] == []


@pytest.mark.parametrize("value", [
    "0", "1001", "-1", "abc", "1.5", "1.0", "+5", " 5", "5 ", "1_0", "1e2",
    "", "0x10", "99999999999", "١٠"])
def test_invalid_limits_are_rejected(local, db_path, value):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    for path in ALL_PATHS:
        params = {"limit": value}
        if path != "/api/v1/devices":
            params["device_id"] = "dev-a"
        assert errors_at(local.get(path, params=params), "limit"), \
            (path, value)


@pytest.mark.parametrize("value", [
    "-1", "1000001", "x", "1.0", "+1", "", "2e3"])
def test_invalid_offsets_are_rejected(local, db_path, value):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    for path in ALL_PATHS:
        params = {"offset": value}
        if path != "/api/v1/devices":
            params["device_id"] = "dev-a"
        assert errors_at(local.get(path, params=params), "offset"), \
            (path, value)


@pytest.mark.parametrize("query", [
    "device_id=dev-a&device_id=dev-b",
    "device_id=dev-a&limit=1&limit=2",
    "device_id=dev-a&limit=5&limit=5",
    "device_id=dev-a&offset=0&offset=1",
    "device_id=dev-a&start_time=2026-01-01T00:00:00Z"
    "&start_time=2026-02-01T00:00:00Z",
    "device_id=dev-a&end_time=2026-01-01T00:00:00Z"
    "&end_time=2026-02-01T00:00:00Z",
])
def test_repeated_parameters_are_rejected(local, db_path, query):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    insert_fixture(db_path, "dev-b", [ts(T0)])
    for path in HISTORY_PATHS:
        response = local.get(f"{path}?{query}")
        assert response.status_code == 422
        assert response.json()["detail"][0]["type"] == "repeated_parameter"
    response = local.get("/api/v1/devices?limit=1&limit=2")
    assert response.json()["detail"][0]["type"] == "repeated_parameter"


def test_repeated_appliance_name_is_rejected(local, db_path):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    for path in APPLIANCE_PATHS:
        response = local.get(
            f"{path}?device_id=dev-a&appliance_name=Fan&appliance_name=LED")
        assert errors_at(response, "appliance_name")[0]["type"] == \
            "repeated_parameter"


@pytest.mark.parametrize("path, params", [
    ("/api/v1/history/environment", {"appliance_name": "Fan"}),
    ("/api/v1/history/occupancy", {"appliance_name": "LED"}),
    ("/api/v1/history/appliances", {"appliance": "Fan"}),
    ("/api/v1/history/anomalies", {"acknowledged": "0"}),
    ("/api/v1/history/environment", {"device": "dev-a"}),
    ("/api/v1/history/environment", {"start": "2026-01-01T00:00:00Z"}),
    ("/api/v1/history/environment", {"order": "asc"}),
    ("/api/v1/history/environment", {"LIMIT": "5"}),
])
def test_unknown_parameters_are_rejected(local, db_path, path, params):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    response = local.get(path, params={"device_id": "dev-a", **params})
    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "extra_forbidden"


# ---------------------------------------------------------------
# Appliance names
# ---------------------------------------------------------------

@pytest.mark.parametrize("value", [
    "fan", "led", "FAN", "Led", "Heater", "", " Fan", "Fan ", "Fan,LED",
    "0", "null"])
def test_invalid_appliance_names_are_rejected(local, db_path, value):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    for path in APPLIANCE_PATHS:
        response = local.get(path, params={"device_id": "dev-a",
                                           "appliance_name": value})
        assert errors_at(response, "appliance_name"), (path, value)


def test_appliance_name_filter(local, db_path):
    insert_fixture(db_path, "dev-a", [ts(T0 + timedelta(seconds=i))
                                      for i in range(3)],
                   anomalies=("Fan", "LED"))
    for path in APPLIANCE_PATHS:
        both = local.get(path, params={"device_id": "dev-a"}).json()
        assert both["filters"]["appliance_name"] is None
        assert both["pagination"]["total"] == 6
        for name in ("Fan", "LED"):
            body = local.get(path, params={"device_id": "dev-a",
                                           "appliance_name": name}).json()
            assert body["filters"]["appliance_name"] == name
            assert body["pagination"]["total"] == 3
            assert {i["appliance_name"] for i in body["items"]} == {name}


# ---------------------------------------------------------------
# Read-only enforcement
# ---------------------------------------------------------------

@pytest.mark.parametrize("statement", [
    "INSERT INTO devices (device_id, name, device_type) "
    "VALUES ('x', 'x', 'simulator')",
    "UPDATE devices SET name = 'changed'",
    "DELETE FROM anomaly_events",
    "CREATE TABLE intruder (x)",
    "DROP TABLE system_events",
    "CREATE INDEX ix_intruder ON devices (name)",
    "BEGIN IMMEDIATE",
    "PRAGMA user_version = 7",
])
def test_readonly_connection_refuses_writes(db_path, statement):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    before = dump(db_path)
    with connect_readonly(db_path) as conn:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute(statement)
    assert dump(db_path) == before


def test_readonly_connection_settings(db_path):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    with connect_readonly(db_path) as conn:
        assert conn.execute("PRAGMA query_only").fetchone()[0] == 1
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        row = conn.execute("SELECT device_id FROM devices").fetchone()
        assert row["device_id"] == "dev-a"      # sqlite3.Row access
    # Closed afterwards
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")


def test_readonly_connection_does_not_create_files(tmp_path):
    missing = tmp_path / "folder" / "missing.db"
    with pytest.raises(sqlite3.OperationalError):
        with connect_readonly(missing):
            pass
    assert not missing.parent.exists()
    with pytest.raises(ValueError):
        with connect_readonly(tmp_path / "x.db", timeout=0):
            pass


def test_readonly_connection_does_not_create_a_missing_file(tmp_path):
    missing = tmp_path / "missing.db"           # the folder exists
    with pytest.raises(sqlite3.OperationalError):
        with connect_readonly(missing):
            pass
    assert list(tmp_path.iterdir()) == []


def test_mode_ro_protects_even_without_query_only(db_path):
    # Each protection works on its own: switch query_only off and the
    # read-only file mode still refuses writes.
    insert_fixture(db_path, "dev-a", [ts(T0)])
    before = dump(db_path)
    with connect_readonly(db_path) as conn:
        conn.execute("PRAGMA query_only = OFF")
        with pytest.raises(sqlite3.OperationalError,
                           match="readonly database"):
            conn.execute("DELETE FROM anomaly_events")
    assert dump(db_path) == before


def test_service_items_have_only_documented_fields(db_path):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    end = "2100-01-01T00:00:00.000Z"
    calls = {
        "/api/v1/devices": history_service.list_devices(db_path, 10, 0),
        "/api/v1/history/environment": history_service.environment_history(
            db_path, "dev-a", None, end, 10, 0),
        "/api/v1/history/occupancy": history_service.occupancy_history(
            db_path, "dev-a", None, end, 10, 0),
        "/api/v1/history/appliances": history_service.appliance_history(
            db_path, "dev-a", None, end, 10, 0),
        "/api/v1/history/anomalies": history_service.anomaly_history(
            db_path, "dev-a", None, end, 10, 0),
    }
    for path, (items, total) in calls.items():
        assert items and total == len(items)
        for item in items:
            assert set(item) == ITEM_KEYS[path], path


def test_readonly_connection_handles_special_paths(tmp_path):
    folder = tmp_path / "dir with space #1 %41"
    folder.mkdir()
    path = folder / "a b%20c.db"
    initialize_database(path)
    with connect_readonly(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM schema_version"
                            ).fetchone()[0] == 1
    # The encoded URI did not open (and create) a different file
    assert sorted(p.name for p in folder.iterdir() if p.suffix == ".db") \
        == ["a b%20c.db"]


def test_history_requests_change_nothing(local, db_path):
    run_simulator(local, db_path, "C", "sim-a")
    insert_fixture(db_path, "dev-b", [ts(T0)] * 3)
    before = dump(db_path)
    shared = copy.deepcopy(backend.anomaly_service.history)
    device = backend.anomaly_service.device_history_snapshot("sim-a")
    for _ in range(3):
        for path in ALL_PATHS:
            for params in ({"device_id": "sim-a"}, {"device_id": "dev-b",
                                                    "limit": 1}):
                if path == "/api/v1/devices":
                    params = {}
                assert local.get(path, params=params).status_code == 200
    assert dump(db_path) == before
    assert backend.anomaly_service.history == shared
    assert backend.anomaly_service.device_history_snapshot("sim-a") == device


def test_reads_do_not_block_telemetry_and_see_one_snapshot(local, db_path):
    send(local, payload("sim-a", 0))
    with connect_readonly(db_path) as reader:
        reader.execute("BEGIN")
        first = reader.execute(
            "SELECT COUNT(*) FROM sensor_readings").fetchone()[0]
        # The writer is not blocked by the open read transaction
        send(local, payload("sim-a", 1))
        assert reader.execute(
            "SELECT COUNT(*) FROM sensor_readings").fetchone()[0] == first
        reader.execute("COMMIT")
        assert reader.execute(
            "SELECT COUNT(*) FROM sensor_readings").fetchone()[0] == first + 1
    assert local.get("/api/v1/history/environment", params={
        "device_id": "sim-a"}).json()["pagination"]["total"] == 2


def test_history_service_contains_only_reads():
    for statement in history_service.ALL_SQL:
        assert statement.strip().upper().startswith("SELECT"), statement
    source = inspect.getsource(history_service)
    code = re.sub(r'""".*?"""', "", source, flags=re.S)
    code = re.sub(r"#.*", "", code)
    for word in ("INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP",
                 "ALTER", "VACUUM", "ATTACH", "PRAGMA"):
        assert not re.search(rf"\b{word}\b", code, re.I), word
    assert "connect_readonly" in code
    assert not re.search(r"\b(?:connect|get_connection|transaction)\(", code)


def test_queries_use_parameters_not_values():
    # Every execute() gets a fixed statement (a module constant), never
    # text built at query time; values go only into the parameters.
    source = inspect.getsource(history_service)
    statements = re.findall(r"\.execute\(\s*([^,)]+)", source)
    assert statements and set(statements) <= {
        "DEVICE_EXISTS_SQL", "count_sql", "page_sql", '"BEGIN"',
        '"COMMIT"'}
    callers = re.findall(r"_read_page\([^)]*?(\w+_SQL), (\w+_SQL)", source,
                         flags=re.S)
    assert len(callers) == 5
    for statement in history_service.ALL_SQL:
        assert "{" not in statement and "}" not in statement


def test_sql_injection_attempts_are_rejected_or_harmless(local, db_path):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    before = dump(db_path)
    for value in ("dev-a' OR '1'='1", "dev-a;DELETE FROM devices"):
        response = local.get("/api/v1/history/environment",
                             params={"device_id": value})
        assert response.status_code == 422
    assert dump(db_path) == before


# ---------------------------------------------------------------
# Query plans (Task 13A: existing indexes, no temporary sort)
# ---------------------------------------------------------------

@pytest.mark.parametrize("statement", [
    "ENVIRONMENT_PAGE_SQL", "OCCUPANCY_PAGE_SQL", "APPLIANCE_PAGE_SQL",
    "ANOMALY_PAGE_SQL", "READING_COUNT_SQL", "OCCUPANCY_COUNT_SQL",
    "APPLIANCE_COUNT_SQL", "ANOMALY_COUNT_SQL"])
@pytest.mark.parametrize("appliance", [None, "Fan"])
def test_history_queries_use_the_device_index(db_path, statement,
                                              appliance):
    insert_fixture(db_path, "dev-a", [ts(T0 + timedelta(seconds=i))
                                      for i in range(50)])
    params = {"device_id": "dev-a", "start_time": "",
              "end_time": "2100-01-01T00:00:00.000Z", "limit": 100,
              "offset": 0, "appliance_name": appliance}
    with connect_readonly(db_path) as conn:
        plan = " | ".join(row[3] for row in conn.execute(
            "EXPLAIN QUERY PLAN " + getattr(history_service, statement),
            params))
    assert "ix_sensor_readings_device_received" in plan, plan
    assert "TEMP B-TREE" not in plan, plan
    assert not re.search(r"\bSCAN\b", plan), plan


# ---------------------------------------------------------------
# Logging
# ---------------------------------------------------------------

def test_rejected_values_are_not_logged(local, caplog):
    with caplog.at_level(logging.DEBUG, logger="backend"):
        local.get("/api/v1/history/environment", params={
            "device_id": "private-room/../x",
            "start_time": "private-2026-value"})
    text = "\n".join(record.getMessage() for record in caplog.records
                     if record.name.startswith("backend"))
    assert "private" not in text
    assert "HTTP 422" in text


# ---------------------------------------------------------------
# Existing APIs, OpenAPI and CORS
# ---------------------------------------------------------------

def test_existing_apis_unchanged(local, db_path):
    run_simulator(local, db_path, "A", "sim-room-01")
    assert local.get("/api/v1/history/environment", params={
        "device_id": "sim-room-01"}).status_code == 200
    occupancy = local.post("/api/occupancy/predict", json={
        "temperature": 21.76, "humidity": 31.1333333333333,
        "light": 437.333333333333, "co2": 1029.66666666667,
        "humidity_ratio": 0.00502101089021385})
    assert occupancy.status_code == 200
    assert occupancy.json()["prediction"]["occupancy_probability"] == \
        0.9833333333333333
    energy = local.post("/api/energy/predict", json={
        "energy_current": 60.0, "energy_lag_1": 60.0, "energy_lag_2": 40.0,
        "energy_lag_3": 60.0, "energy_lag_6": 50.0,
        "energy_rolling_mean_3": 53.333333333333336,
        "energy_rolling_mean_6": 53.333333333333336,
        "time_sin": 0.9537169507482268, "time_cos": 0.3007057995042733,
        "next_day_of_week": 5, "next_is_weekend": 1})
    assert energy.status_code == 200
    assert energy.json()["prediction"]["predicted_energy"] == \
        55.253328259294484
    for appliance, power, score in (("Fan", 85.0, 0.19430900059564493),
                                    ("LED", 15.0, 0.13115959374338348)):
        demo = local.post("/api/anomaly/demo/predict", json={
            "appliance": appliance, "power_w": power, "state": 1})
        assert demo.status_code == 200
        assert demo.json()["prediction"]["anomaly_score"] == score
    root = local.get("/").json()
    assert set(root) == {"project", "message", "version"}
    health = local.get("/health")
    assert health.status_code == 200
    assert set(health.json()) == {"status", "services_loaded",
                                  "anomaly_models",
                                  "energy_forecast_horizon_minutes"}


def test_existing_endpoints_are_not_restricted_to_loopback(lan):
    assert lan.get("/").status_code == 200
    assert lan.get("/health").status_code == 200
    assert lan.post("/api/anomaly/demo/predict", json={
        "appliance": "Fan", "power_w": 45.0, "state": 1}).status_code == 200


def test_telemetry_response_format_unchanged(local):
    answer = send(local, payload("sim-a", 0))
    assert set(answer) == {"success", "device_id", "sequence", "source",
                           "received_at", "device_timestamp", "occupancy",
                           "appliances", "records_persisted"}
    assert set(answer["occupancy"]) == {
        "status", "occupancy_probability", "threshold",
        "confidence_percentage", "humidity_ratio", "model_name"}


def test_openapi_documents_history_endpoints():
    paths = TestClient(backend.app).get("/openapi.json").json()["paths"]
    for path in ALL_PATHS:
        assert set(paths[path]) == {"get"}
    parameters = {p["name"]: p for p in
                  paths["/api/v1/history/anomalies"]["get"]["parameters"]}
    assert set(parameters) == {"device_id", "start_time", "end_time",
                               "limit", "offset", "appliance_name"}
    assert parameters["device_id"]["required"] is True


def test_cors_allows_get_from_configured_origin(local, db_path):
    insert_fixture(db_path, "dev-a", [ts(T0)])
    origin = backend.settings.cors_origins[0]
    response = local.get("/api/v1/history/environment",
                         params={"device_id": "dev-a"},
                         headers={"Origin": origin})
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin


def test_history_module_limits_match_documentation():
    assert history_schemas.DEFAULT_LIMIT == 100
    assert history_schemas.MAX_LIMIT == 1000
    assert history_schemas.MAX_OFFSET == 1_000_000
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(
        encoding="utf-8")
    for path in ALL_PATHS:
        assert path in readme
    assert "loopback" in readme.lower()
