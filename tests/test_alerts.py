"""Task 14 tests: alert management and acknowledgement.

    GET  /api/v1/alerts
    POST /api/v1/alerts/{event_id}/acknowledge

Every test uses a temporary database. Alerts are produced through the
real telemetry endpoint (simulator key) or the software simulator;
direct SQL is used only for exact timestamps (ties and boundaries) and
for acknowledged fixtures. The development database is never used.
"""

import dataclasses
import inspect
import logging
import re
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend import main as backend
from backend.api.alert_schemas import MAX_EVENT_ID, parse_event_id
from backend.database import connect, initialize_database, utc_timestamp
from backend.services import alert_service
from simulator import main as sim_main

SIMULATOR_KEY = "test-simulator-key-for-alerts-01"
DEVICE_KEY = "test-esp32-key-for-alerts-000001"

ALERTS = "/api/v1/alerts"
TABLES = ("devices", "sensor_readings", "occupancy_predictions",
          "appliance_readings", "anomaly_events")
ALERT_KEYS = {
    "event_id", "device_id", "appliance_name", "detected_at", "reading_id",
    "sequence", "source", "state", "power_w", "anomaly_score", "threshold",
    "severity", "status", "acknowledged", "acknowledged_at"}
T0 = datetime(2026, 12, 12, 10, 0, 0, tzinfo=timezone.utc)
TIMESTAMP = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z"


def ack_path(event_id):
    return f"{ALERTS}/{event_id}/acknowledge"


# ---------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------

@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "alerts_test.db"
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
    settings_for(db_path)
    return client_at("127.0.0.1")


@pytest.fixture
def lan(local):
    return client_at("192.168.1.20")


@pytest.fixture(autouse=True)
def clean_anomaly_history():
    backend.anomaly_service.reset_history()
    backend.anomaly_service.clear_device_history()
    yield
    backend.anomaly_service.reset_history()
    backend.anomaly_service.clear_device_history()


def payload(device_id, sequence, fan=45.0, led=12.0):
    return {
        "device_id": device_id,
        "sequence": sequence,
        "environment": {"temperature": 21.8, "humidity": 27.0,
                        "light": 455.0, "co2": 950.0},
        "appliances": {"Fan": {"state": 1, "power_w": fan},
                       "LED": {"state": 1, "power_w": led}},
    }


def send(http, body, key=SIMULATOR_KEY):
    response = http.post("/api/v1/telemetry", json=body,
                         headers={"X-Device-Key": key})
    assert response.status_code == 200, response.text
    return response.json()


def run_simulator(http, db_path, scenario, device_id):
    env = {"SMART_HOME_SIMULATOR_API_KEY": SIMULATOR_KEY,
           "SMART_HOME_DB_PATH": str(db_path),
           "SMART_HOME_SIMULATOR_INTERVAL": "0"}
    assert sim_main.main(["--scenario", scenario, "--device-id", device_id],
                         env=env, http=http, out=lambda *args: None,
                         sleep=lambda seconds: None) == 0


def ts(moment):
    return utc_timestamp(moment)


def insert_alerts(db_path, device_id, times, appliances=("Fan",),
                  acknowledged_at=None):
    """Direct SQL, only for exact timestamps: one sensor reading per
    time with Fan and LED readings, and an alert for each appliance in
    `appliances`. acknowledged_at: None, or a timestamp for every alert.
    Returns the new event ids in insertion order."""
    ids = []
    with connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT OR IGNORE INTO devices (device_id, name, device_type) "
            "VALUES (?, 'Fixture', 'simulator')", (device_id,))
        start = conn.execute(
            "SELECT COALESCE(MAX(sequence), -1) + 1 FROM sensor_readings "
            "WHERE device_id = ?", (device_id,)).fetchone()[0]
        for offset, moment in enumerate(times):
            reading = conn.execute(
                "INSERT INTO sensor_readings (device_id, sequence, "
                "received_at, source) VALUES (?, ?, ?, 'simulated')",
                (device_id, start + offset, moment)).lastrowid
            for name, power in (("Fan", 100.0), ("LED", 35.0)):
                appliance = conn.execute(
                    "INSERT INTO appliance_readings (sensor_reading_id, "
                    "appliance_name, state, power_w, received_at) "
                    "VALUES (?, ?, 1, ?, ?)",
                    (reading, name, power, moment)).lastrowid
                if name in appliances:
                    ids.append(conn.execute(
                        "INSERT INTO anomaly_events (appliance_reading_id, "
                        "anomaly_score, threshold, severity, description, "
                        "acknowledged, acknowledged_at, created_at) "
                        "VALUES (?, 0.2, 0.1, 'warning', 'fixture', ?, ?, ?)",
                        (appliance, int(acknowledged_at is not None),
                         acknowledged_at, moment)).lastrowid)
        conn.execute("COMMIT")
    return ids


def dump(db_path):
    with connect(db_path) as conn:
        return {table: [tuple(row) for row in conn.execute(
                    f"SELECT * FROM {table} ORDER BY rowid")]
                for table in TABLES}


def event_row(db_path, event_id):
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM anomaly_events WHERE id = ?",
                           (event_id,)).fetchone()
    return dict(row) if row else None


def errors_at(response, location):
    assert response.status_code == 422, response.text
    return [error for error in response.json()["detail"]
            if error["loc"] == list(location)]


def get_all(http, **params):
    items, offset = [], 0
    while True:
        body = http.get(ALERTS, params={**params, "limit": 1000,
                                        "offset": offset}).json()
        items += body["items"]
        if not body["pagination"]["has_more"]:
            return items
        offset += 1000


def seed_faults(http, device_id="sim-a"):
    """Fan and LED faults through the real telemetry API. Returns the
    alerts the API reported: {event_id: (sequence, appliance, power)}."""
    reported = {}
    readings = [(45.0, 12.0), (44.6, 12.1), (100.0, 12.0), (101.0, 35.0),
                (45.0, 35.5), (45.0, 12.0)]
    for sequence, (fan, led) in enumerate(readings):
        answer = send(http, payload(device_id, sequence, fan, led))
        for name in ("Fan", "LED"):
            result = answer["appliances"][name]
            if result["is_anomaly"]:
                reported[result["anomaly_event_id"]] = (
                    sequence, name, result["power_w"],
                    result["anomaly_score"], result["threshold"])
    assert reported
    return reported


# ---------------------------------------------------------------
# Schema: acknowledgement is persistent without a migration
# ---------------------------------------------------------------

def test_existing_schema_supports_acknowledgement(db_path):
    with connect(db_path) as conn:
        columns = {row["name"]: row for row in
                   conn.execute("PRAGMA table_info(anomaly_events)")}
        indexes = {row["name"] for row in
                   conn.execute("PRAGMA index_list(anomaly_events)")}
        version = conn.execute("SELECT MAX(version) FROM schema_version"
                               ).fetchone()[0]
    assert columns["acknowledged"]["notnull"] == 1
    assert columns["acknowledged"]["dflt_value"] == "0"
    assert columns["acknowledged_at"]["notnull"] == 0
    assert "ix_anomaly_events_acknowledged_created" in indexes
    assert version == 1
    # The CHECK keeps the flag and the time consistent
    ids = insert_alerts(db_path, "dev-a", [ts(T0)])
    for flag, moment in ((1, None), (0, ts(T0))):
        with pytest.raises(sqlite3.IntegrityError):
            with connect(db_path) as conn:
                conn.execute("UPDATE anomaly_events SET acknowledged = ?, "
                             "acknowledged_at = ? WHERE id = ?",
                             (flag, moment, ids[0]))


# ---------------------------------------------------------------
# Loopback-only access and cross-site protection
# ---------------------------------------------------------------

@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "::ffff:127.0.0.1"])
def test_loopback_clients_can_list_and_acknowledge(db_path, settings_for,
                                                   host):
    settings_for(db_path)
    ids = insert_alerts(db_path, "dev-a", [ts(T0)])
    http = client_at(host)
    assert http.get(ALERTS).status_code == 200
    response = http.post(ack_path(ids[0]))
    assert response.status_code == 200
    assert response.json()["alert"]["acknowledged"] is True


@pytest.mark.parametrize("host", [
    "192.168.1.20", "10.0.0.5", "8.8.8.8", "0.0.0.0", "127.0.0.2",
    "::2", "fe80::1", "::ffff:192.168.1.20", "testclient", "localhost", ""])
def test_non_loopback_clients_are_refused(local, db_path, host):
    ids = insert_alerts(db_path, "dev-a", [ts(T0)])
    before = dump(db_path)
    http = client_at(host)
    for response in (http.get(ALERTS), http.get(ALERTS, params={
            "device_id": "dev-a"}), http.post(ack_path(ids[0]))):
        assert response.status_code == 403
        assert response.json() == {"detail": backend.ALERTS_LOOPBACK_DETAIL}
    assert dump(db_path) == before


def test_refused_client_receives_no_alert_data(local, lan, db_path):
    insert_alerts(db_path, "secret-room", [ts(T0)])
    for response in (lan.get(ALERTS), lan.post(ack_path(1))):
        assert set(response.json()) == {"detail"}
        for leaked in ("secret-room", "items", "event_id", "Fan", "100"):
            assert leaked not in response.text


def test_refusal_happens_before_validation(lan, db_path):
    insert_alerts(db_path, "dev-a", [ts(T0)])
    for path in (ALERTS + "?limit=0", ALERTS + "?x=1",
                 ALERTS + "?acknowledged=1&acknowledged=2",
                 ALERTS + "?device_id=../x"):
        assert lan.get(path).status_code == 403
    for path in (ack_path("abc"), ack_path(0), ack_path(999),
                 ack_path(1) + "?x=1"):
        assert lan.post(path).status_code == 403


@pytest.mark.parametrize("headers", [
    {"X-Forwarded-For": "127.0.0.1"},
    {"X-Forwarded-For": "::1"},
    {"X-Real-IP": "127.0.0.1"},
    {"Forwarded": "for=127.0.0.1"},
    {"Host": "127.0.0.1:8000"},
    {"Origin": "http://127.0.0.1:5500"},
    {"X-Forwarded-For": "127.0.0.1", "X-Real-IP": "127.0.0.1",
     "Forwarded": "for=127.0.0.1", "Origin": "http://127.0.0.1:5500"},
])
def test_spoofed_headers_cannot_bypass_the_restriction(lan, db_path,
                                                       headers):
    ids = insert_alerts(db_path, "dev-a", [ts(T0)])
    before = dump(db_path)
    assert lan.get(ALERTS, headers=headers).status_code == 403
    assert lan.post(ack_path(ids[0]), headers=headers).status_code == 403
    assert dump(db_path) == before


@pytest.mark.parametrize("origin", [
    "https://evil.example", "http://attacker.test:5500", "null",
    "http://localhost:5500", "http://127.0.0.1:8000",
    "http://127.0.0.1:5501", "https://127.0.0.1:5500",
    "http://127.0.0.1:5500/", "HTTP://127.0.0.1:5500", ""])
def test_cross_site_acknowledgement_is_refused(local, db_path, origin):
    # A web page from another site, open in a browser on this computer,
    # would reach the backend from 127.0.0.1. Browsers add Origin.
    ids = insert_alerts(db_path, "dev-a", [ts(T0)])
    before = dump(db_path)
    response = local.post(ack_path(ids[0]), headers={"Origin": origin})
    assert response.status_code == 403
    assert response.json() == {"detail": backend.CROSS_SITE_DETAIL}
    assert dump(db_path) == before


def test_dashboard_origin_and_local_programs_can_acknowledge(local, db_path):
    ids = insert_alerts(db_path, "dev-a", [ts(T0)] * 2)
    origin = backend.settings.cors_origins[0]
    response = local.post(ack_path(ids[0]), headers={"Origin": origin})
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    # No Origin header: a local program such as PowerShell or curl
    assert local.post(ack_path(ids[1])).status_code == 200


def test_browser_preflight_only_for_dashboard_origin(local):
    origin = backend.settings.cors_origins[0]
    allowed = local.options(ack_path(1), headers={
        "Origin": origin, "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type"})
    assert allowed.status_code == 200
    refused = local.options(ack_path(1), headers={
        "Origin": "https://evil.example",
        "Access-Control-Request-Method": "POST"})
    assert refused.status_code == 400
    assert "access-control-allow-origin" not in refused.headers


def test_listing_from_other_origin_is_not_readable_by_browsers(local,
                                                                 db_path):
    insert_alerts(db_path, "dev-a", [ts(T0)])
    response = local.get(ALERTS, headers={"Origin": "https://evil.example"})
    assert response.status_code == 200          # a read changes nothing
    assert "access-control-allow-origin" not in response.headers


def test_other_endpoints_keep_their_access_rules(lan):
    # Telemetry: decided by the key, not the address (unchanged)
    assert send(lan, payload("sim-lan", 0))["success"] is True
    assert lan.get("/health").status_code == 200
    # History: still loopback-only, with its own unchanged message
    response = lan.get("/api/v1/history/environment",
                       params={"device_id": "sim-lan"})
    assert response.status_code == 403
    assert response.json() == {"detail": backend.LOOPBACK_ONLY_DETAIL}
    assert backend.LOOPBACK_ONLY_DETAIL == (
        "History endpoints are available only from this computer "
        "(127.0.0.1 or ::1).")


def test_refusal_logs_have_no_client_address(lan, caplog):
    with caplog.at_level(logging.WARNING, logger="backend"):
        lan.post(ack_path(1))
        client_at("127.0.0.1").post(
            ack_path(1), headers={"Origin": "https://evil.example"})
    text = "\n".join(r.getMessage() for r in caplog.records
                     if r.name.startswith("backend"))
    assert text.count("HTTP 403") == 2
    assert "192.168.1.20" not in text and "evil.example" not in text


# ---------------------------------------------------------------
# Listing
# ---------------------------------------------------------------

def test_empty_database(local):
    body = local.get(ALERTS).json()
    assert body["success"] is True
    assert body["items"] == []
    assert body["pagination"] == {"limit": 100, "offset": 0, "returned": 0,
                                  "total": 0, "has_more": False}
    assert body["filters"]["device_id"] is None
    assert body["filters"]["acknowledged"] is None
    assert re.fullmatch(TIMESTAMP, body["filters"]["end_time"])


def test_alerts_match_events_reported_by_telemetry(local, db_path):
    reported = seed_faults(local)
    items = local.get(ALERTS).json()["items"]
    assert {i["event_id"]: (i["sequence"], i["appliance_name"],
                            i["power_w"], i["anomaly_score"],
                            i["threshold"]) for i in items} == reported
    with connect(db_path) as conn:
        stored = {row["id"]: dict(row) for row in conn.execute(
            "SELECT * FROM anomaly_events")}
    for item in items:
        assert set(item) == ALERT_KEYS
        row = stored[item["event_id"]]
        assert item["detected_at"] == row["created_at"]
        assert item["severity"] == row["severity"] == "warning"
        assert item["device_id"] == "sim-a"
        assert item["source"] == "simulated"
        assert item["state"] == "ON"
        assert item["status"] == "unacknowledged"
        assert item["acknowledged"] is False
        assert item["acknowledged_at"] is None


def test_alert_ids_match_history_event_ids(local):
    seed_faults(local)
    history = local.get("/api/v1/history/anomalies",
                        params={"device_id": "sim-a"}).json()["items"]
    alerts = local.get(ALERTS, params={"device_id": "sim-a"}).json()["items"]
    assert sorted(i["event_id"] for i in history) == \
        sorted(i["event_id"] for i in alerts)


def test_multiple_devices(local, db_path):
    run_simulator(local, db_path, "C", "sim-a")       # Fan faults
    run_simulator(local, db_path, "D", "sim-b")       # LED faults
    send(local, payload("esp32-a", 0), key=DEVICE_KEY)  # no alert
    everything = get_all(local)
    a = get_all(local, device_id="sim-a")
    b = get_all(local, device_id="sim-b")
    assert a and b
    assert {i["device_id"] for i in a} == {"sim-a"}
    assert {i["device_id"] for i in b} == {"sim-b"}
    assert len(a) + len(b) == len(everything)
    assert {i["event_id"] for i in a}.isdisjoint({i["event_id"] for i in b})
    assert get_all(local, device_id="esp32-a") == []
    with connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM anomaly_events"
                            ).fetchone()[0] == len(everything)


def test_devices_with_identical_timestamps_stay_separate(local, db_path):
    times = [ts(T0 + timedelta(seconds=i)) for i in range(3)]
    ids = {device: insert_alerts(db_path, device, times)
           for device in ("dev-a", "dev-b", "dev-c")}
    for device, event_ids in ids.items():
        body = local.get(ALERTS, params={"device_id": device}).json()
        assert body["pagination"]["total"] == 3
        assert [i["event_id"] for i in body["items"]] == event_ids[::-1]


def test_unknown_and_invalid_devices(local, db_path):
    insert_alerts(db_path, "dev-a", [ts(T0)])
    for device in ("dev-b", "DEV-A", "a" * 64):
        response = local.get(ALERTS, params={"device_id": device})
        assert response.status_code == 404
        assert response.json() == {"detail": "Device not found."}
    for device in ("", "-x", "a" * 65, "../x", "a b", "x;DROP", "é"):
        assert errors_at(local.get(ALERTS, params={"device_id": device}),
                         ("query", "device_id"))


def test_appliance_filter(local, db_path):
    insert_alerts(db_path, "dev-a", [ts(T0 + timedelta(seconds=i))
                                     for i in range(3)],
                  appliances=("Fan", "LED"))
    assert local.get(ALERTS).json()["pagination"]["total"] == 6
    for name in ("Fan", "LED"):
        body = local.get(ALERTS, params={"appliance_name": name}).json()
        assert body["filters"]["appliance_name"] == name
        assert body["pagination"]["total"] == 3
        assert {i["appliance_name"] for i in body["items"]} == {name}


@pytest.mark.parametrize("value", [
    "fan", "LED ", "Heater", "", "FAN", "Fan,LED", "null"])
def test_invalid_appliance_names(local, value):
    assert errors_at(local.get(ALERTS, params={"appliance_name": value}),
                     ("query", "appliance_name"))


def test_acknowledged_filter(local, db_path):
    open_ids = insert_alerts(db_path, "dev-a", [ts(T0)] * 3)
    done_ids = insert_alerts(db_path, "dev-a", [ts(T0)] * 2,
                             acknowledged_at=ts(T0 + timedelta(hours=1)))
    unacked = local.get(ALERTS, params={"acknowledged": "false"}).json()
    acked = local.get(ALERTS, params={"acknowledged": "true"}).json()
    both = local.get(ALERTS).json()
    assert unacked["filters"]["acknowledged"] is False
    assert acked["filters"]["acknowledged"] is True
    assert sorted(i["event_id"] for i in unacked["items"]) == open_ids
    assert sorted(i["event_id"] for i in acked["items"]) == done_ids
    assert both["pagination"]["total"] == 5
    for item in unacked["items"]:
        assert (item["status"], item["acknowledged"],
                item["acknowledged_at"]) == ("unacknowledged", False, None)
    for item in acked["items"]:
        assert (item["status"], item["acknowledged"],
                item["acknowledged_at"]) == (
            "acknowledged", True, "2026-12-12T11:00:00.000Z")


@pytest.mark.parametrize("value", [
    "1", "0", "True", "False", "TRUE", "yes", "no", "on", "t", "f", "",
    " true", "true ", "null"])
def test_invalid_acknowledged_values(local, value):
    assert errors_at(local.get(ALERTS, params={"acknowledged": value}),
                     ("query", "acknowledged"))


def test_combined_filters(local, db_path):
    insert_alerts(db_path, "dev-a", [ts(T0)], appliances=("Fan", "LED"))
    insert_alerts(db_path, "dev-a", [ts(T0)], appliances=("Fan",),
                  acknowledged_at=ts(T0))
    insert_alerts(db_path, "dev-b", [ts(T0)], appliances=("Fan",))
    body = local.get(ALERTS, params={
        "device_id": "dev-a", "appliance_name": "Fan",
        "acknowledged": "false"}).json()
    assert body["pagination"]["total"] == 1
    item = body["items"][0]
    assert (item["device_id"], item["appliance_name"], item["acknowledged"]
            ) == ("dev-a", "Fan", False)


def test_newest_first_with_ties_broken_by_id(local, db_path):
    older = insert_alerts(db_path, "dev-a", [ts(T0 - timedelta(seconds=1))])
    tied = insert_alerts(db_path, "dev-b", [ts(T0)] * 3,
                         appliances=("Fan", "LED"))
    newer = insert_alerts(db_path, "dev-a", [ts(T0 + timedelta(seconds=1))])
    expected = newer + sorted(tied, reverse=True) + older
    assert [i["event_id"] for i in get_all(local)] == expected
    # Same order on every request; pages neither overlap nor skip
    paged = []
    for offset in range(0, len(expected), 3):
        paged += [i["event_id"] for i in local.get(ALERTS, params={
            "limit": 3, "offset": offset,
            "end_time": "2027-01-01T00:00:00Z"}).json()["items"]]
    assert paged == expected


def test_pagination(local, db_path):
    insert_alerts(db_path, "dev-a", [ts(T0 + timedelta(seconds=i))
                                     for i in range(150)])
    first = local.get(ALERTS).json()
    assert first["pagination"] == {"limit": 100, "offset": 0,
                                   "returned": 100, "total": 150,
                                   "has_more": True}
    second = local.get(ALERTS, params={
        "offset": 100, "end_time": first["filters"]["end_time"]}).json()
    assert second["pagination"] == {"limit": 100, "offset": 100,
                                    "returned": 50, "total": 150,
                                    "has_more": False}
    ids = [i["event_id"] for i in first["items"] + second["items"]]
    assert len(set(ids)) == 150
    past = local.get(ALERTS, params={"offset": 1_000_000}).json()
    assert past["items"] == [] and past["pagination"]["total"] == 150
    assert local.get(ALERTS, params={"limit": 1000}).json()[
        "pagination"]["returned"] == 150


@pytest.mark.parametrize("field, value", [
    ("limit", "0"), ("limit", "1001"), ("limit", "-1"), ("limit", "1.0"),
    ("limit", "+5"), ("limit", " 5"), ("limit", "abc"), ("limit", ""),
    ("offset", "-1"), ("offset", "1000001"), ("offset", "1e3"),
    ("start_time", "2026-12-12T10:00:00"), ("start_time", "2026-12-12"),
    ("start_time", "1765533600"), ("end_time", "2026-02-30T00:00:00Z"),
    ("end_time", "2026-12-12T10:00:00.1234Z"),
    ("end_time", "9999-12-31T23:59:59-01:00"),
    ("start_time", "2019-12-31T23:59:59.999Z")])
def test_invalid_query_values(local, field, value):
    assert errors_at(local.get(ALERTS, params={field: value}),
                     ("query", field))


@pytest.mark.parametrize("query", [
    "limit=1&limit=2", "acknowledged=true&acknowledged=false",
    "device_id=a&device_id=b", "appliance_name=Fan&appliance_name=LED",
    "start_time=2026-01-01T00:00:00Z&start_time=2026-01-02T00:00:00Z"])
def test_repeated_parameters_are_rejected(local, query):
    response = local.get(f"{ALERTS}?{query}")
    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "repeated_parameter"


@pytest.mark.parametrize("name", [
    "status", "event_id", "ack", "severity", "order", "Acknowledged"])
def test_unknown_parameters_are_rejected(local, name):
    response = local.get(ALERTS, params={name: "x"})
    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "extra_forbidden"


def test_time_boundaries(local, db_path):
    ms = timedelta(milliseconds=1)
    before, at, after = insert_alerts(
        db_path, "dev-a", [ts(T0 - ms), ts(T0), ts(T0 + ms)])

    def ids(**params):
        return {i["event_id"] for i in
                local.get(ALERTS, params=params).json()["items"]}

    assert ids(start_time="2026-12-12T10:00:00Z") == {at, after}
    assert ids(end_time="2026-12-12T10:00:00Z") == {before}
    assert ids(start_time="2026-12-12T10:00:00Z",
               end_time="2026-12-12T10:00:00.001Z") == {at}
    # Converted to UTC first
    assert ids(start_time="2026-12-12T15:00:00%2B05:00".replace(
        "%2B", "+")) == {at, after}
    for start, end in (("2026-12-12T10:00:00Z", "2026-12-12T10:00:00Z"),
                       ("2026-12-12T11:00:00Z", "2026-12-12T10:00:00Z")):
        assert errors_at(local.get(ALERTS, params={
            "start_time": start, "end_time": end}), ("query", "start_time"))


def test_listing_changes_nothing(local, db_path):
    seed_faults(local)
    insert_alerts(db_path, "dev-b", [ts(T0)], acknowledged_at=ts(T0))
    before = dump(db_path)
    for params in ({}, {"acknowledged": "false"}, {"device_id": "sim-a"},
                   {"appliance_name": "LED", "limit": 1}):
        assert local.get(ALERTS, params=params).status_code == 200
    assert dump(db_path) == before


def test_listing_uses_read_only_connection():
    source = inspect.getsource(alert_service.list_alerts)
    assert "_read_page" in source and "connect(" not in source
    for statement in alert_service.READ_SQL:
        assert statement.strip().upper().startswith("SELECT")


# ---------------------------------------------------------------
# Acknowledgement
# ---------------------------------------------------------------

def test_acknowledge_an_alert(local, db_path):
    reported = seed_faults(local)
    event_id = min(reported)
    stored_before = event_row(db_path, event_id)
    started = ts(datetime.now(timezone.utc))
    response = local.post(ack_path(event_id))
    finished = ts(datetime.now(timezone.utc))
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"success", "already_acknowledged", "alert"}
    assert body["success"] is True
    assert body["already_acknowledged"] is False
    alert = body["alert"]
    assert set(alert) == ALERT_KEYS
    assert alert["event_id"] == event_id
    assert (alert["status"], alert["acknowledged"]) == ("acknowledged", True)
    assert re.fullmatch(TIMESTAMP, alert["acknowledged_at"])
    assert started <= alert["acknowledged_at"] <= finished
    stored = event_row(db_path, event_id)
    assert stored["acknowledged"] == 1
    assert stored["acknowledged_at"] == alert["acknowledged_at"]
    # Nothing else about the alert changed
    for column in ("appliance_reading_id", "anomaly_score", "threshold",
                   "severity", "description", "created_at"):
        assert stored[column] == stored_before[column], column
    # The list now reports the stored status
    listed = {i["event_id"]: i for i in local.get(ALERTS).json()["items"]}
    assert listed[event_id] == alert


def test_acknowledgement_changes_only_one_row_and_two_columns(local,
                                                              db_path):
    # Several alerts of the same device and appliance
    ids = insert_alerts(db_path, "dev-a", [ts(T0 + timedelta(seconds=i))
                                           for i in range(4)],
                        appliances=("Fan", "LED"))
    insert_alerts(db_path, "dev-b", [ts(T0)])
    before = dump(db_path)
    target = ids[2]
    assert local.post(ack_path(target)).status_code == 200
    after = dump(db_path)
    for table in TABLES:
        if table != "anomaly_events":
            assert after[table] == before[table], table
    with connect(db_path) as conn:
        columns = [row["name"] for row in conn.execute(
            "PRAGMA table_info(anomaly_events)")]
    changed = {}
    for old, new in zip(before["anomaly_events"], after["anomaly_events"]):
        for name, a, b in zip(columns, old, new):
            if a != b:
                changed.setdefault(old[0], set()).add(name)
    assert changed == {target: {"acknowledged", "acknowledged_at"}}
    unacked = {i["event_id"] for i in get_all(local, acknowledged="false")}
    assert unacked == (set(ids) | {ids[-1] + 1}) - {target}


def test_repeated_acknowledgement_is_idempotent(local, db_path):
    ids = insert_alerts(db_path, "dev-a", [ts(T0)])
    first = local.post(ack_path(ids[0])).json()
    after_first = dump(db_path)
    for _ in range(3):
        again = local.post(ack_path(ids[0]))
        assert again.status_code == 200
        body = again.json()
        assert body["already_acknowledged"] is True
        assert body["alert"] == first["alert"]      # same original time
    assert dump(db_path) == after_first


def test_alert_acknowledged_before_keeps_its_time(local, db_path):
    ids = insert_alerts(db_path, "dev-a", [ts(T0)],
                        acknowledged_at="2026-12-12T11:00:00.000Z")
    body = local.post(ack_path(ids[0])).json()
    assert body["already_acknowledged"] is True
    assert body["alert"]["acknowledged_at"] == "2026-12-12T11:00:00.000Z"


@pytest.mark.parametrize("value", [
    "0", "-1", "01", "1.0", "+1", "abc", "1e3", " 1", "1 ", "0x1",
    "9223372036854775808", "99999999999999999999", "١", "1;DROP"])
def test_invalid_event_ids(local, db_path, value):
    insert_alerts(db_path, "dev-a", [ts(T0)])
    before = dump(db_path)
    response = local.post(ack_path(value))
    assert errors_at(response, ("path", "event_id")), value
    assert dump(db_path) == before


def test_parse_event_id_unit():
    assert parse_event_id("1") == 1
    assert parse_event_id(str(MAX_EVENT_ID)) == MAX_EVENT_ID
    for value in (None, 1, "", str(MAX_EVENT_ID + 1)):
        with pytest.raises(ValueError):
            parse_event_id(value)


@pytest.mark.parametrize("event_id", ["2", "999", str(MAX_EVENT_ID)])
def test_nonexistent_alert_returns_404(local, db_path, event_id):
    insert_alerts(db_path, "dev-a", [ts(T0)])
    before = dump(db_path)
    response = local.post(ack_path(event_id))
    assert response.status_code == 404
    assert response.json() == {"detail": "Alert not found."}
    assert dump(db_path) == before


def test_acknowledge_rejects_query_parameters(local, db_path):
    ids = insert_alerts(db_path, "dev-a", [ts(T0)])
    for query in ("?acknowledged=false", "?event_id=1", "?x=1&x=2"):
        response = local.post(ack_path(ids[0]) + query)
        assert response.status_code == 422
    assert event_row(db_path, ids[0])["acknowledged"] == 0


def test_wrong_methods(local, db_path):
    ids = insert_alerts(db_path, "dev-a", [ts(T0)])
    assert local.get(ack_path(ids[0])).status_code == 405
    assert local.post(ALERTS).status_code == 405
    assert local.delete(ack_path(ids[0])).status_code == 405
    assert local.put(ack_path(ids[0])).status_code == 405
    assert event_row(db_path, ids[0])["acknowledged"] == 0


def test_concurrent_acknowledgements_are_safe(local, db_path):
    ids = insert_alerts(db_path, "dev-a", [ts(T0)])
    results, barrier = [], threading.Barrier(6)

    def worker():
        barrier.wait()
        results.append(local.post(ack_path(ids[0])).json())

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(r["already_acknowledged"] for r in results) == \
        [False] + [True] * 5
    assert len({r["alert"]["acknowledged_at"] for r in results}) == 1


# ---------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------

def test_acknowledgement_survives_reconnection_and_restart(local, db_path):
    ids = insert_alerts(db_path, "dev-a", [ts(T0)] * 2)
    acknowledged_at = local.post(ack_path(ids[0])).json()["alert"][
        "acknowledged_at"]
    # A new connection sees it
    raw = sqlite3.connect(db_path)
    assert raw.execute("SELECT acknowledged, acknowledged_at FROM "
                       "anomaly_events WHERE id = ?", (ids[0],)
                       ).fetchone() == (1, acknowledged_at)
    raw.close()
    # A restarted application (startup runs initialize_database again on
    # the same file) still reports it; no in-memory state is involved
    backend.anomaly_service.clear_device_history()
    with TestClient(backend.app, client=("127.0.0.1", 50000)) as restarted:
        items = {i["event_id"]: i for i in
                 restarted.get(ALERTS).json()["items"]}
    assert items[ids[0]]["acknowledged"] is True
    assert items[ids[0]]["acknowledged_at"] == acknowledged_at
    assert items[ids[1]]["acknowledged"] is False


def test_no_in_memory_acknowledgement_state():
    source = inspect.getsource(alert_service)
    code = re.sub(r'""".*?"""', "", source, flags=re.S)
    # Module-level state would be an assignment of a dict, set or list
    assert not re.search(r"^[A-Za-z_]+\s*=\s*(\{|\[|set\(|dict\()", code,
                         flags=re.M)


# ---------------------------------------------------------------
# Failures roll back
# ---------------------------------------------------------------

def test_failure_after_update_rolls_back(local, db_path, monkeypatch):
    ids = insert_alerts(db_path, "dev-a", [ts(T0)])
    before = dump(db_path)

    def broken(row):
        raise RuntimeError("failure after the UPDATE")

    monkeypatch.setattr(alert_service, "_alert_item", broken)
    response = local.post(ack_path(ids[0]))
    assert response.status_code == 500
    assert response.json() == {"detail": "Alert acknowledgement failed."}
    assert dump(db_path) == before


def test_database_constraint_failure_rolls_back(local, db_path,
                                                monkeypatch):
    # A real SQLite failure: an invalid time violates the CHECK
    ids = insert_alerts(db_path, "dev-a", [ts(T0)])
    before = dump(db_path)
    monkeypatch.setattr(alert_service, "utc_timestamp",
                        lambda: "not a timestamp")
    response = local.post(ack_path(ids[0]))
    assert response.status_code == 500
    assert response.json() == {"detail": "Alert acknowledgement failed."}
    assert dump(db_path) == before


def test_unexpected_row_count_rolls_back(local, db_path, monkeypatch):
    ids = insert_alerts(db_path, "dev-a", [ts(T0)])
    before = dump(db_path)
    monkeypatch.setattr(alert_service, "ACKNOWLEDGE_SQL",
                        alert_service.ACKNOWLEDGE_SQL + " AND 0")
    response = local.post(ack_path(ids[0]))
    assert response.status_code == 500
    assert dump(db_path) == before


def test_locked_database_returns_503(local, db_path, monkeypatch):
    ids = insert_alerts(db_path, "dev-a", [ts(T0)])
    monkeypatch.setattr(alert_service, "connect",
                        lambda path: connect(path, timeout=0.2))
    holder = sqlite3.connect(db_path, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        response = local.post(ack_path(ids[0]))
        assert response.status_code == 503
        assert response.json() == {"detail": "Database unavailable."}
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert event_row(db_path, ids[0])["acknowledged"] == 0
    assert local.post(ack_path(ids[0])).status_code == 200


def test_missing_database_is_not_created(tmp_path, settings_for):
    missing = tmp_path / "folder" / "missing.db"
    settings_for(missing)
    http = client_at("127.0.0.1")
    for response in (http.get(ALERTS), http.post(ack_path(1))):
        assert response.status_code == 503
        assert response.json() == {"detail": "Database unavailable."}
    assert not missing.parent.exists()


def test_uninitialized_database_returns_503(tmp_path, settings_for):
    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    settings_for(empty)
    http = client_at("127.0.0.1")
    for response in (http.get(ALERTS), http.post(ack_path(1))):
        assert response.status_code == 503
    assert empty.read_bytes() == b""


def test_unexpected_listing_error_returns_generic_500(local, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("internal detail")

    monkeypatch.setattr(alert_service, "list_alerts", broken)
    response = local.get(ALERTS)
    assert response.status_code == 500
    assert response.json() == {"detail": "Alert query failed."}


# ---------------------------------------------------------------
# Code checks: parameterized SQL, one narrow write
# ---------------------------------------------------------------

def test_only_one_narrow_write_statement():
    source = inspect.getsource(alert_service)
    code = re.sub(r'""".*?"""', "", source, flags=re.S)
    code = re.sub(r"#.*", "", code)
    for word in ("INSERT", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER",
                 "VACUUM", "ATTACH", "PRAGMA"):
        assert not re.search(rf"\b{word}\b", code, re.I), word
    statement = " ".join(alert_service.ACKNOWLEDGE_SQL.split())
    assert statement == (
        "UPDATE anomaly_events SET acknowledged = 1, acknowledged_at = "
        ":acknowledged_at WHERE id = :event_id AND acknowledged = 0")
    executed = re.findall(r"\.execute\(\s*([^,)]+)", source)
    assert set(executed) <= {"ALERT_BY_ID_SQL", "ACKNOWLEDGE_SQL"}


def test_alert_queries_use_indexes(db_path):
    insert_alerts(db_path, "dev-a", [ts(T0 + timedelta(seconds=i))
                                     for i in range(30)])
    params = {"device_id": "dev-a", "appliance_name": "Fan",
              "acknowledged": 0, "start_time": "",
              "end_time": "2100-01-01T00:00:00.000Z", "limit": 100,
              "offset": 0, "event_id": 1, "acknowledged_at": "x"}
    with connect(db_path) as conn:
        for statement in (alert_service.ALERT_COUNT_SQL,
                          alert_service.ALERT_PAGE_SQL,
                          alert_service.ALERT_BY_ID_SQL,
                          alert_service.ACKNOWLEDGE_SQL):
            plan = " | ".join(row[3] for row in conn.execute(
                "EXPLAIN QUERY PLAN " + statement, params))
            assert not re.search(r"\bSCAN\b", plan), plan
            assert "TEMP B-TREE" not in plan, plan


# ---------------------------------------------------------------
# Existing APIs unchanged
# ---------------------------------------------------------------

def test_acknowledging_does_not_change_history_or_telemetry(local, db_path):
    seed_faults(local)
    end = "2100-01-01T00:00:00Z"
    history_before = {
        path: local.get(path, params={"device_id": "sim-a",
                                      "end_time": end}).json()
        for path in ("/api/v1/history/environment",
                     "/api/v1/history/occupancy",
                     "/api/v1/history/appliances",
                     "/api/v1/history/anomalies")}
    device_history = backend.anomaly_service.device_history_snapshot("sim-a")
    for item in get_all(local):
        assert local.post(ack_path(item["event_id"])).status_code == 200
    for path, before in history_before.items():
        assert local.get(path, params={"device_id": "sim-a",
                                       "end_time": end}).json() == before
    assert backend.anomaly_service.device_history_snapshot("sim-a") == \
        device_history
    # Telemetry still stores readings and new alerts start unacknowledged
    answer = send(local, payload("sim-a", 6, fan=101.0))
    assert set(answer) == {"success", "device_id", "sequence", "source",
                           "received_at", "device_timestamp", "occupancy",
                           "appliances", "records_persisted"}
    new = answer["appliances"]["Fan"]["anomaly_event_id"]
    if new is not None:
        assert {i["event_id"]: i["acknowledged"] for i in
                get_all(local)}[new] is False


def test_existing_prediction_apis_unchanged(local, db_path):
    ids = insert_alerts(db_path, "dev-a", [ts(T0)])
    local.post(ack_path(ids[0]))
    occupancy = local.post("/api/occupancy/predict", json={
        "temperature": 21.76, "humidity": 31.1333333333333,
        "light": 437.333333333333, "co2": 1029.66666666667,
        "humidity_ratio": 0.00502101089021385})
    assert occupancy.json()["prediction"]["occupancy_probability"] == \
        0.9833333333333333
    energy = local.post("/api/energy/predict", json={
        "energy_current": 60.0, "energy_lag_1": 60.0, "energy_lag_2": 40.0,
        "energy_lag_3": 60.0, "energy_lag_6": 50.0,
        "energy_rolling_mean_3": 53.333333333333336,
        "energy_rolling_mean_6": 53.333333333333336,
        "time_sin": 0.9537169507482268, "time_cos": 0.3007057995042733,
        "next_day_of_week": 5, "next_is_weekend": 1})
    assert energy.json()["prediction"]["predicted_energy"] == \
        55.253328259294484
    for appliance, power, score in (("Fan", 85.0, 0.19430900059564493),
                                    ("LED", 15.0, 0.13115959374338348)):
        demo = local.post("/api/anomaly/demo/predict", json={
            "appliance": appliance, "power_w": power, "state": 1})
        assert demo.json()["prediction"]["anomaly_score"] == score


def test_openapi_documents_alert_endpoints():
    paths = TestClient(backend.app).get("/openapi.json").json()["paths"]
    assert set(paths[ALERTS]) == {"get"}
    assert set(paths[ALERTS + "/{event_id}/acknowledge"]) == {"post"}
    names = {p["name"] for p in paths[ALERTS]["get"]["parameters"]}
    assert names == {"device_id", "appliance_name", "acknowledged",
                     "start_time", "end_time", "limit", "offset"}


def test_readme_documents_alerts():
    from pathlib import Path
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(
        encoding="utf-8")
    assert "/api/v1/alerts/{event_id}/acknowledge" in readme
    assert "reverse proxy" in readme
    assert "repaired" in readme
