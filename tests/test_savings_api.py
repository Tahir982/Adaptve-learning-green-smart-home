"""Task 15F-B: GET /api/v1/energy/savings-simulation.

Readings are stored with fixed timestamps in a temporary database and
the evaluation time is fixed by replacing savings_service.utc_now, so no
test depends on the real clock. Recommendations come from the real Task
15D service; the client can only choose the device and the duration.
"""

import dataclasses
import io
import json
import logging
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import main as backend
from backend import simulate_savings as cli
from backend.database import connect, initialize_database, utc_timestamp
from backend.services import (
    recommendation_service, savings_service, savings_simulation,
    telemetry_service)

PATH = "/api/v1/energy/savings-simulation"
T0 = datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc)   # latest reading
NOW = T0 + timedelta(seconds=5)


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def readings(occupied=0.02, light=455.0, fan=(1, 45.0), led=(1, 12.0)):
    return [{"t": t, "seq": i, "occupied": occupied, "light": light,
             "fan": fan, "led": led}
            for i, t in enumerate(range(-660, 1, 30))]


def store(db_path, device_id, rows):
    with connect(db_path) as conn:
        conn.execute("INSERT OR IGNORE INTO devices (device_id, name, "
                     "device_type) VALUES (?, ?, 'simulator')",
                     (device_id, device_id))
        for row in rows:
            moment = utc_timestamp(at(row["t"]))
            reading_id = conn.execute(
                "INSERT INTO sensor_readings (device_id, sequence, "
                "temperature, humidity, light, co2, received_at, source) "
                "VALUES (?, ?, 21.8, 27.0, ?, 450.0, ?, 'simulated')",
                (device_id, row["seq"], row["light"], moment)).lastrowid
            status = "Occupied" if row["occupied"] >= 0.6 else "Unoccupied"
            conn.execute(
                "INSERT INTO occupancy_predictions (sensor_reading_id, "
                "predicted_status, occupancy_probability, threshold, "
                "model_name, created_at) VALUES (?, ?, ?, 0.6, 'test', ?)",
                (reading_id, status, row["occupied"], moment))
            for name, key in (("Fan", "fan"), ("LED", "led")):
                state, power = row[key]
                conn.execute(
                    "INSERT INTO appliance_readings (sensor_reading_id, "
                    "appliance_name, state, power_w, received_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (reading_id, name, state, power, moment))
        conn.commit()


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "savings_api.db"
    initialize_database(path)
    return path


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(savings_service, "utc_now", lambda: NOW)


@pytest.fixture
def settings_for(monkeypatch):
    def apply(path):
        monkeypatch.setattr(backend, "settings", dataclasses.replace(
            backend.settings, db_path=path))
    return apply


def client_at(host):
    return TestClient(backend.app, raise_server_exceptions=False,
                      client=(host, 50000))


@pytest.fixture
def local(db_path, settings_for):
    settings_for(db_path)
    return client_at("127.0.0.1")


def get(http, device="dev", **params):
    response = http.get(PATH, params={"device_id": device, **params})
    assert response.status_code == 200, response.text
    return response.json()


def statuses(body):
    return {a["appliance_name"]: a["status"] for a in body["appliances"]}


def dump(db_path):
    with sqlite3.connect(db_path) as conn:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY 1")]
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()
                for t in tables}


def assert_fixed_labels(body):
    assert body["success"] is True
    assert body["automatic_control"] is False
    assert body["stored"] is False
    assert body["savings_type"] == "simulated_potential"
    assert body["simulation_type"] == "hypothetical"
    assert body["source_label"] == "simulated"
    assert body["assumptions"] == list(savings_simulation.ASSUMPTIONS)


# ---------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------

def test_fan_recommended(local, db_path):
    # P(unoccupied) 0.90: enough for the Fan (0.80), not the LED (0.95)
    store(db_path, "dev", readings(occupied=0.10))
    body = get(local)
    assert_fixed_labels(body)
    assert body["device_id"] == "dev"
    assert body["recommendations_evaluated_at"] == utc_timestamp(NOW)
    assert body["status"] == "simulated"
    assert body["duration_minutes"] == 60
    assert body["start"] == "2026-12-12T15:00:00Z"
    assert body["end"] == "2026-12-12T16:00:00Z"
    assert statuses(body) == {
        "Fan": "simulated", "LED": "baseline_only_no_valid_recommendation"}
    fan, led = body["appliances"]
    assert fan["rule_id"] == "R1_FAN_UNOCCUPIED"
    assert fan["baseline"] == {"energy_wh": 45.0, "energy_kwh": 0.045}
    assert fan["optimized"] == {"energy_wh": 0.0, "energy_kwh": 0.0}
    assert fan["potential_savings"] == {"energy_wh": 45.0,
                                        "energy_kwh": 0.045}
    assert fan["recommendation_source_label"] == "simulated"
    assert led["optimized"] is None and led["potential_savings"] is None
    assert led["unavailable_reason"] == ["confidence_below_threshold"]
    totals = body["totals"]
    assert totals["baseline"]["energy_wh"] == pytest.approx(57.0)
    assert totals["optimized"]["energy_wh"] == pytest.approx(12.0)
    assert totals["potential_savings"]["energy_wh"] == pytest.approx(45.0)
    assert totals["appliances_switched_off_hypothetically"] == ["Fan"]
    assert body["not_simulated"] == []


def test_led_recommended(local, db_path):
    store(db_path, "dev", readings(fan=(0, 0.0)))
    body = get(local, duration_minutes="90")
    assert statuses(body) == {"Fan": "not_applicable_appliance_off",
                              "LED": "simulated"}
    led = body["appliances"][1]
    assert led["rule_id"] == "R2_LED_UNOCCUPIED"
    assert led["potential_savings"]["energy_wh"] == pytest.approx(18.0)
    assert body["totals"]["potential_savings"]["energy_wh"] == \
        pytest.approx(18.0)
    assert body["totals"]["appliances_switched_off_hypothetically"] == [
        "LED"]


def test_both_recommended(local, db_path):
    store(db_path, "dev", readings())
    body = get(local, duration_minutes="120")
    assert statuses(body) == {"Fan": "simulated", "LED": "simulated"}
    totals = body["totals"]
    assert totals["baseline"]["energy_wh"] == pytest.approx(114.0)
    assert totals["optimized"]["energy_wh"] == 0.0
    assert totals["potential_savings"]["energy_kwh"] == pytest.approx(0.114)
    assert totals["percentage_reduction"] == pytest.approx(100.0)


def test_default_duration_is_60(local, db_path):
    store(db_path, "dev", readings())
    body = get(local)
    assert body["duration_minutes"] == 60
    assert body["appliances"][0]["duration_seconds"] == 3600.0


@pytest.mark.parametrize("minutes, fan_wh", [("1", 0.75), ("1440", 1080.0),
                                             ("060", 45.0)])
def test_duration_limits(local, db_path, minutes, fan_wh):
    store(db_path, "dev", readings())
    body = get(local, duration_minutes=minutes)
    assert body["duration_minutes"] == int(minutes)
    assert body["appliances"][0]["baseline"]["energy_wh"] == \
        pytest.approx(fan_wh)


def test_no_valid_recommendation_is_baseline_only(local, db_path):
    store(db_path, "dev", readings(occupied=0.9))
    body = get(local)
    assert_fixed_labels(body)
    assert body["status"] == "baseline_only_no_valid_recommendation"
    assert all(a["optimized"] is None for a in body["appliances"])
    assert body["appliances"][0]["unavailable_reason"] == ["room_occupied"]
    totals = body["totals"]
    assert totals["baseline"] == totals["optimized"]
    assert totals["potential_savings"]["energy_wh"] == 0.0
    assert totals["appliances_switched_off_hypothetically"] == []


def test_appliances_already_off(local, db_path):
    store(db_path, "dev", readings(light=0.0, fan=(0, 0.0), led=(0, 0.0)))
    body = get(local)
    assert body["status"] == "not_applicable_appliance_off"
    assert body["totals"] is None
    assert all(a["baseline"] is None for a in body["appliances"])


def test_stale_readings_not_simulated(local, db_path, monkeypatch):
    store(db_path, "dev", readings())
    monkeypatch.setattr(savings_service, "utc_now", lambda: at(3600))
    body = get(local, duration_minutes="30")
    assert_fixed_labels(body)
    assert body["status"] == "not_simulated"
    assert body["duration_minutes"] == 30
    assert body["start"] is None and body["end"] is None
    assert body["appliances"] == [] and body["totals"] is None
    assert [n["appliance_name"] for n in body["not_simulated"]] == [
        "Fan", "LED"]
    assert body["not_simulated"][0]["recommendation_reasons"] == [
        "telemetry_stale"]


def test_device_without_readings(local, db_path):
    store(db_path, "dev", [])
    body = get(local)
    assert body["status"] == "not_simulated"
    assert body["not_simulated"][0]["recommendation_reasons"] == [
        "no_readings"]


def test_stored_power_outside_simulation_limits(local, db_path):
    store(db_path, "dev", readings(fan=(1, 6000.0)))
    response = local.get(PATH, params={"device_id": "dev"})
    assert response.status_code == 422
    error = response.json()["detail"][0]
    assert error["type"] == "simulation_not_possible"
    assert "power_w cannot be greater than 5000" in error["msg"]


# ---------------------------------------------------------------
# Same implementation as simulate() and the command line
# ---------------------------------------------------------------

@pytest.mark.parametrize("rows", [readings(), readings(occupied=0.10),
                                  readings(fan=(0, 0.0))])
def test_endpoint_equals_simulate(local, db_path, rows):
    store(db_path, "dev", rows)
    result = recommendation_service.recommendations(db_path, "dev", NOW)
    recommended = {r["appliance_name"]: r for r in result["recommendations"]}
    reasons = {s["appliance_name"]: [r["code"] for r in s["reasons"]]
               for s in result["suppressed"]}
    items = []
    for name, (state, power) in (("Fan", rows[-1]["fan"]),
                                 ("LED", rows[-1]["led"])):
        item = {"appliance": name, "state": "ON" if state else "OFF",
                "power_w": power}
        if name in recommended:
            item["recommendation"] = recommended[name]
        else:
            item["unavailable_reason"] = reasons[name]
        items.append(item)
    expected = savings_service.json_ready(
        savings_simulation.simulate(items, 45))
    body = get(local, duration_minutes="45")
    for key, value in expected.items():
        assert body[key] == value, key


def run_cli(db_path, monkeypatch, *args):
    monkeypatch.setattr(cli, "utc_now", lambda: NOW)
    monkeypatch.setattr(cli, "load_settings", lambda: dataclasses.replace(
        backend.settings, db_path=db_path))
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(list(args), out=out, err=err)
    return code, out.getvalue()


@pytest.mark.parametrize("rows", [readings(), readings(occupied=0.10),
                                  readings(occupied=0.9),
                                  readings(light=0.0, fan=(0, 0.0),
                                           led=(0, 0.0))])
def test_endpoint_equals_command_line(local, db_path, monkeypatch, rows):
    store(db_path, "dev", rows)
    code, out = run_cli(db_path, monkeypatch, "--device-id", "dev",
                        "--duration", "75")
    assert code == 0
    body = get(local, duration_minutes="75")
    assert {k: v for k, v in body.items() if k != "success"} == \
        json.loads(out)


def test_not_simulated_matches_command_line_fields(local, db_path,
                                                   monkeypatch):
    store(db_path, "dev", readings())
    monkeypatch.setattr(savings_service, "utc_now", lambda: at(3600))
    monkeypatch.setattr(cli, "utc_now", lambda: at(3600))
    monkeypatch.setattr(cli, "load_settings", lambda: dataclasses.replace(
        backend.settings, db_path=db_path))
    out = io.StringIO()
    assert cli.main(["--device-id", "dev"], out=out,
                    err=io.StringIO()) == 0
    printed = json.loads(out.getvalue())
    body = get(local)
    # Every command-line field is identical; the endpoint adds the
    # fixed labels and the duration for the not-simulated case
    for key, value in printed.items():
        assert body[key] == value, key
    assert set(body) - set(printed) == {
        "success", "savings_type", "source_label", "duration_minutes",
        "start", "end", "assumptions"}


def test_command_line_and_endpoint_share_the_service(local, db_path,
                                                     monkeypatch):
    store(db_path, "dev", readings())
    calls = []
    real = savings_service.simulation_report

    def spy(*args, **kwargs):
        calls.append(args[1:3])
        return real(*args, **kwargs)
    monkeypatch.setattr(savings_service, "simulation_report", spy)
    get(local, duration_minutes="30")
    assert run_cli(db_path, monkeypatch, "--device-id", "dev",
                   "--duration", "30")[0] == 0
    assert calls == [("dev", 30), ("dev", 30)]


# ---------------------------------------------------------------
# Query validation
# ---------------------------------------------------------------

@pytest.mark.parametrize("value", [
    "0", "1441", "-1", "1.5", "60.0", "1e2", "abc", "true", "True", "false",
    "", " 60", "60 ", "+60", "0x10", "6_0", "99999999999999999999"])
def test_invalid_duration(local, db_path, value):
    store(db_path, "dev", readings())
    response = local.get(PATH, params={"device_id": "dev",
                                       "duration_minutes": value})
    assert response.status_code == 422
    assert [e["loc"][-1] for e in response.json()["detail"]] == [
        "duration_minutes"]


@pytest.mark.parametrize("params, field", [
    ({}, "device_id"),
    ({"device_id": "bad id!"}, "device_id"),
    ({"device_id": ""}, "device_id"),
    ({"device_id": "dev", "power_w": "45"}, "power_w"),
    ({"device_id": "dev", "state": "ON"}, "state"),
    ({"device_id": "dev", "recommendation": "{}"}, "recommendation"),
    ({"device_id": "dev", "appliance": "Fan"}, "appliance"),
    ({"device_id": "dev", "now": "2026-12-12T15:00:00Z"}, "now"),
    ({"device_id": "dev", "duration": "60"}, "duration"),
])
def test_invalid_and_unknown_parameters(local, db_path, params, field):
    store(db_path, "dev", readings())
    response = local.get(PATH, params=params)
    assert response.status_code == 422
    assert field in [e["loc"][-1] for e in response.json()["detail"]]


@pytest.mark.parametrize("query", [
    "device_id=dev&device_id=other",
    "device_id=dev&duration_minutes=60&duration_minutes=30",
])
def test_repeated_parameters(local, db_path, query):
    store(db_path, "dev", readings())
    response = local.get(f"{PATH}?{query}")
    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "repeated_parameter"


def test_post_is_not_allowed(local, db_path):
    store(db_path, "dev", readings())
    response = local.post(PATH, params={"device_id": "dev"}, json={
        "recommendation": {}, "power_w": 45, "state": "ON"})
    assert response.status_code == 405


# ---------------------------------------------------------------
# Errors
# ---------------------------------------------------------------

def test_unknown_device(local, db_path):
    response = local.get(PATH, params={"device_id": "nobody"})
    assert response.status_code == 404
    assert response.json() == {"detail": "Device not found."}


def test_missing_database(tmp_path, settings_for):
    missing = tmp_path / "missing" / "x.db"
    settings_for(missing)
    response = client_at("127.0.0.1").get(PATH, params={"device_id": "a"})
    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable."}
    assert not missing.parent.exists()


def test_uninitialized_database(tmp_path, settings_for):
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    settings_for(empty)
    response = client_at("127.0.0.1").get(PATH, params={"device_id": "a"})
    assert response.status_code == 503
    assert empty.stat().st_size == 0


def test_unexpected_error_is_generic(local, db_path, monkeypatch, caplog):
    store(db_path, "dev", readings())

    def broken(*args, **kwargs):
        raise RuntimeError("secret C:\\internal\\path detail")
    monkeypatch.setattr(savings_service, "simulation_report", broken)
    with caplog.at_level(logging.ERROR):
        response = local.get(PATH, params={"device_id": "dev"})
    assert response.status_code == 500
    assert response.json() == {"detail": "Savings simulation failed."}
    assert "secret" not in response.text and "internal" not in response.text
    assert "RuntimeError" not in response.text


# ---------------------------------------------------------------
# Read-only: no database writes, no telemetry
# ---------------------------------------------------------------

def test_database_unchanged(local, db_path):
    store(db_path, "dev", readings())
    before = dump(db_path)
    mtime = os.stat(db_path).st_mtime_ns
    for minutes in ("1", "60", "1440"):
        get(local, duration_minutes=minutes)
    local.get(PATH, params={"device_id": "nobody"})
    local.get(PATH, params={"device_id": "dev", "duration_minutes": "0"})
    assert dump(db_path) == before
    assert os.stat(db_path).st_mtime_ns == mtime


def test_only_read_only_connections(local, db_path, monkeypatch):
    store(db_path, "dev", readings())
    import backend.database as database

    def refused(*args, **kwargs):
        raise AssertionError("read-write connection used")
    monkeypatch.setattr(database, "connect", refused)
    assert get(local)["status"] == "simulated"


def test_no_telemetry_and_no_network(local, db_path, monkeypatch):
    store(db_path, "dev", readings())

    def refused(*args, **kwargs):
        raise AssertionError("telemetry or network used")
    monkeypatch.setattr(telemetry_service.TelemetryService, "process",
                        refused)
    monkeypatch.setattr(telemetry_service.TelemetryService, "_store",
                        refused)
    # Real network transports (TestClient uses its own in-process one)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refused)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request",
                        refused)
    assert get(local)["status"] == "simulated"


def test_service_has_no_write_or_control_code():
    import inspect
    code = inspect.getsource(savings_service).split('"""', 2)[2].lower()
    for word in ("insert", "update ", "delete", "commit", "connect(",
                 "execute(", "httpx", "requests", "relay", "telemetry",
                 "simulator"):
        assert word not in code, word


# ---------------------------------------------------------------
# Security
# ---------------------------------------------------------------

@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "::ffff:127.0.0.1"])
def test_loopback_allowed(db_path, settings_for, host):
    settings_for(db_path)
    store(db_path, "dev", readings())
    assert client_at(host).get(PATH, params={
        "device_id": "dev"}).status_code == 200


@pytest.mark.parametrize("host", ["192.168.1.20", "10.0.0.5", "8.8.8.8",
                                  "::2", "fe80::1", "127.0.0.2",
                                  "testclient"])
def test_lan_and_other_clients_refused(db_path, settings_for, host):
    settings_for(db_path)
    store(db_path, "dev", readings())
    # Refused before the query is checked
    response = client_at(host).get(PATH, params={"device_id": "bad id!",
                                                 "duration_minutes": "0"})
    assert response.status_code == 403
    assert response.json() == {"detail": backend.ENERGY_LOOPBACK_DETAIL}


@pytest.mark.parametrize("headers", [
    {"X-Forwarded-For": "127.0.0.1"}, {"X-Real-IP": "127.0.0.1"},
    {"Forwarded": "for=127.0.0.1"}, {"Host": "127.0.0.1"},
    {"Origin": "http://127.0.0.1:5500"},
])
def test_spoofed_headers_do_not_bypass(db_path, settings_for, headers):
    settings_for(db_path)
    store(db_path, "dev", readings())
    response = client_at("192.168.1.20").get(
        PATH, params={"device_id": "dev"}, headers=headers)
    assert response.status_code == 403


def test_refusal_log_has_no_address(db_path, settings_for, caplog):
    settings_for(db_path)
    with caplog.at_level(logging.WARNING):
        client_at("192.168.1.77").get(PATH, params={"device_id": "dev"})
    assert "192.168.1.77" not in caplog.text


def test_dashboard_origin_gets_cors_header(local, db_path):
    store(db_path, "dev", readings())
    response = local.get(PATH, params={"device_id": "dev"},
                         headers={"Origin": "http://127.0.0.1:5500"})
    assert response.headers["access-control-allow-origin"] == \
        "http://127.0.0.1:5500"


# ---------------------------------------------------------------
# Existing endpoints, OpenAPI, README
# ---------------------------------------------------------------

def test_existing_endpoints_unchanged(local, db_path, monkeypatch):
    store(db_path, "dev", readings())
    monkeypatch.setattr(recommendation_service, "utc_now", lambda: NOW)
    params = {"device_id": "dev", "start_time": utc_timestamp(at(-700)),
              "end_time": utc_timestamp(at(1))}

    def snapshot():
        return [local.get("/api/v1/energy/summary", params=params).json(),
                local.get("/api/v1/energy/history",
                          params={**params, "bucket": "15m"}).json(),
                local.get("/api/v1/energy/recommendations",
                          params={"device_id": "dev"}).json(),
                local.get("/api/v1/history/appliances", params=params).json(),
                local.get("/api/v1/alerts", params={
                    "end_time": utc_timestamp(at(1))}).json(),
                local.get("/api/v1/devices").json()]
    before = snapshot()
    assert all(item["success"] is True for item in before)
    for _ in range(2):
        get(local)
    assert snapshot() == before
    assert before[0]["appliances"]["Fan"]["energy_wh"] == pytest.approx(
        45 * 660 / 3600)


def test_openapi_has_exactly_one_new_route():
    paths = TestClient(backend.app).get("/openapi.json").json()["paths"]
    assert set(paths[PATH]) == {"get"}
    operation = paths[PATH]["get"]
    assert {p["name"] for p in operation["parameters"]} == {
        "device_id", "duration_minutes"}
    assert "requestBody" not in operation
    assert [p for p in paths if "saving" in p or "simulat" in p] == [PATH]


def test_openapi_declares_fixed_labels():
    schema = TestClient(backend.app).get("/openapi.json").json()
    props = schema["components"]["schemas"]["SavingsSimulationResponse"][
        "properties"]
    assert props["automatic_control"]["const"] is False
    assert props["stored"]["const"] is False
    assert props["savings_type"]["const"] == "simulated_potential"


def test_readme_documents_the_endpoint():
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(
        encoding="utf-8")
    for text in ("GET /api/v1/energy/savings-simulation",
                 "duration_minutes", "savings_service.py"):
        assert text in readme, text
