"""Task 15C: GET /api/v1/energy/summary and GET /api/v1/energy/history.

Readings are inserted directly with known timestamps, so every expected
value can be worked out by hand: E (Wh) = P (W) * counted s / 3600,
counted = min(gap to the next reading, 60 s). Each test uses its own
temporary database; the development database is never used.
"""

import dataclasses
import inspect
import logging
import os
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import main as backend
from backend.database import connect, initialize_database, utc_timestamp
from backend.services import energy_calculation, energy_monitoring_service
from backend.services.energy_monitoring_service import bucket_bounds
from simulator import main as sim_main

SUMMARY = "/api/v1/energy/summary"
HISTORY = "/api/v1/energy/history"
SIMULATOR_KEY = "test-simulator-key-for-energy-api"
DEVICE_KEY = "test-esp32-key-for-energy-api-001"
# 18:00 UTC is 23:00 in Karachi: local midnight is at 19:00 UTC.
T0 = datetime(2026, 12, 12, 18, 0, tzinfo=timezone.utc)
SIM = "simulated"
ENERGY_KEYS = {"energy_wh", "energy_kwh", "average_power_w",
               "measured_seconds", "unmeasured_seconds", "coverage_percent",
               "energy_wh_by_source"}
SUMMARY_KEYS = ENERGY_KEYS | {
    "readings_in_period", "capped_gaps", "duplicate_readings",
    "missing_sequence_numbers", "sources", "source_label",
    "current_power_w", "latest_reading"}


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def iso(seconds):
    return utc_timestamp(at(seconds))


# ---------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------

@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "energy_api.db"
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


def store(db_path, device_id, rows, device_type="simulator"):
    """rows: (seconds after T0, fan W or None, led W or None[, source]).
    Sequences count up from 0 unless a row gives a 5th value."""
    with connect(db_path) as conn:
        conn.execute("INSERT OR IGNORE INTO devices (device_id, name, "
                     "device_type) VALUES (?, ?, ?)",
                     (device_id, device_id, device_type))
        for index, row in enumerate(rows):
            seconds, fan, led = row[:3]
            source = row[3] if len(row) > 3 else SIM
            sequence = row[4] if len(row) > 4 else index
            moment = iso(seconds)
            reading = conn.execute(
                "INSERT INTO sensor_readings (device_id, sequence, "
                "received_at, source) VALUES (?, ?, ?, ?)",
                (device_id, sequence, moment, source)).lastrowid
            for name, power in (("Fan", fan), ("LED", led)):
                if power is not None:
                    conn.execute(
                        "INSERT INTO appliance_readings (sensor_reading_id, "
                        "appliance_name, state, power_w, received_at) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (reading, name, int(power > 0), power, moment))
        conn.commit()


def summary(http, device="dev-a", start=0, end=180, **extra):
    params = {"device_id": device, **extra}
    if start is not None:
        params["start_time"] = iso(start)
    if end is not None:
        params["end_time"] = iso(end)
    response = http.get(SUMMARY, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def history(http, bucket, device="dev-a", start=0, end=180, **extra):
    params = {"device_id": device, "bucket": bucket, **extra}
    if start is not None:
        params["start_time"] = iso(start)
    if end is not None:
        params["end_time"] = iso(end)
    response = http.get(HISTORY, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def dump(db_path):
    with sqlite3.connect(db_path) as conn:
        return {table: conn.execute(f"SELECT * FROM {table} ORDER BY 1"
                                    ).fetchall()
                for table in ("devices", "sensor_readings",
                              "appliance_readings", "energy_readings",
                              "energy_forecasts")}


def wh(watts, seconds):
    return watts * seconds / 3600


# The hand-calculated example used by several tests (period 0..180 s):
#   s   Fan  LED
#   0   45   12
#   60  45    0
#   150  0   12     (LED 0 W from 60 s is held 60 s; 120..150 unmeasured)
#   180 45   12     (at end: only ends the holds, not in the period)
# Fan: 45*60 + 45*60 + 0*30            = 5400 W s = 1.5 Wh, 150 s measured
# LED: 12*60 + 0*60 + 12*30            = 1080 W s = 0.3 Wh, 150 s measured
EXAMPLE = [(0, 45.0, 12.0), (60, 45.0, 0.0), (150, 0.0, 12.0),
           (180, 45.0, 12.0)]


# ---------------------------------------------------------------
# Summary: values
# ---------------------------------------------------------------

def test_summary_both_appliances_hand_calculated(local, db_path):
    store(db_path, "dev-a", EXAMPLE)
    body = summary(local)
    fan, led = body["appliances"]["Fan"], body["appliances"]["LED"]
    assert set(fan) == SUMMARY_KEYS
    assert fan["energy_wh"] == pytest.approx(1.5)
    assert fan["energy_kwh"] == pytest.approx(0.0015)
    assert fan["measured_seconds"] == 150.0
    assert fan["unmeasured_seconds"] == 30.0
    assert fan["coverage_percent"] == pytest.approx(150 / 180 * 100)
    assert fan["average_power_w"] == pytest.approx(36.0)
    assert fan["capped_gaps"] == 1
    assert fan["readings_in_period"] == 3
    assert led["energy_wh"] == pytest.approx(0.3)
    assert led["energy_kwh"] == pytest.approx(0.0003)
    assert body["combined"]["energy_wh"] == pytest.approx(1.8)
    assert body["combined"]["energy_kwh"] == pytest.approx(0.0018)
    assert body["combined"]["lowest_coverage_percent"] == pytest.approx(
        150 / 180 * 100)
    assert body["max_gap_seconds"] == 60.0
    assert body["period"] == {
        "start_time": iso(0), "end_time": iso(180),
        "start_time_defaulted": False, "end_time_defaulted": False,
        "seconds": 180.0}


def test_combined_equals_fan_plus_led(local, db_path):
    store(db_path, "dev-a", [(0, 101.0, 9.5), (7.25, 44.0, 0.0),
                             (30, 0.0, 12.0), (95, 45.0, 12.0)])
    body = summary(local, end=100)
    fan, led = body["appliances"]["Fan"], body["appliances"]["LED"]
    assert body["combined"]["energy_wh"] == pytest.approx(
        fan["energy_wh"] + led["energy_wh"])
    assert body["combined"]["energy_kwh"] == pytest.approx(
        body["combined"]["energy_wh"] / 1000)
    # Fan: 101*7.25 + 44*22.75 + 0*60 (capped); the reading at 95 s is
    # the last one, so it adds nothing.
    assert fan["energy_wh"] == pytest.approx(
        (101 * 7.25 + 44 * 22.75) / 3600)


def test_fan_only_readings(local, db_path):
    store(db_path, "dev-a", [(0, 45.0, None), (60, 45.0, None)])
    body = summary(local, end=60)
    assert body["appliances"]["Fan"]["energy_wh"] == pytest.approx(0.75)
    led = body["appliances"]["LED"]
    assert led["energy_wh"] == 0.0
    assert led["measured_seconds"] == 0.0
    assert led["coverage_percent"] == 0.0
    assert led["average_power_w"] is None
    assert led["readings_in_period"] == 0
    assert led["current_power_w"] is None and led["latest_reading"] is None
    assert led["source_label"] is None and led["sources"] == []
    assert body["combined"]["energy_wh"] == pytest.approx(0.75)
    assert body["combined"]["lowest_coverage_percent"] == 0.0


def test_led_only_readings(local, db_path):
    # 12 W for 300 s needs readings within 60 s of each other
    store(db_path, "dev-a", [(s, None, 12.0) for s in range(0, 301, 60)])
    body = summary(local, end=300)
    assert body["appliances"]["LED"]["energy_wh"] == pytest.approx(1.0)
    assert body["appliances"]["LED"]["energy_kwh"] == pytest.approx(0.001)
    assert body["appliances"]["Fan"]["energy_wh"] == 0.0


def test_current_power_is_separate_from_period_energy(local, db_path):
    store(db_path, "dev-a", EXAMPLE)
    fan = summary(local, end=170)["appliances"]["Fan"]
    # The latest reading before 170 s is 0 W at 150 s (20 s old)
    assert fan["current_power_w"] == 0.0
    assert fan["latest_reading"] == {
        "received_at": iso(150), "state": "OFF", "power_w": 0.0,
        "source": SIM, "age_seconds": 20.0}
    assert fan["energy_wh"] == pytest.approx(1.5)


def test_current_power_is_unavailable_when_the_reading_is_older_than_g(
        local, db_path):
    store(db_path, "dev-a", [(0, 45.0, 12.0)])
    fan = summary(local, start=0, end=61)["appliances"]["Fan"]
    assert fan["current_power_w"] is None
    assert fan["latest_reading"]["power_w"] == 45.0
    assert fan["latest_reading"]["age_seconds"] == 61.0
    fresh = summary(local, start=0, end=60)["appliances"]["Fan"]
    assert fresh["current_power_w"] == 45.0


def test_readings_at_or_after_end_are_not_used_for_current_power(
        local, db_path):
    store(db_path, "dev-a", EXAMPLE)
    fan = summary(local, end=150)["appliances"]["Fan"]
    assert fan["latest_reading"]["received_at"] == iso(60)
    assert fan["current_power_w"] is None      # 90 s old
    assert fan["readings_in_period"] == 2


def test_last_reading_gets_no_energy(local, db_path):
    store(db_path, "dev-a", [(0, 45.0, 12.0)])
    fan = summary(local, end=60)["appliances"]["Fan"]
    assert fan["energy_wh"] == 0.0
    assert fan["unmeasured_seconds"] == 60.0
    assert fan["coverage_percent"] == 0.0


def test_reading_after_end_only_ends_the_hold(local, db_path):
    # 45 W at 0 s, next reading at 50 s; period ends at 30 s:
    # 45 W is held to 30 s (cut): 45*30/3600. Without the later reading
    # it would be the final reading and get nothing.
    store(db_path, "dev-a", [(0, 45.0, 12.0), (50, 45.0, 12.0)])
    fan = summary(local, end=30)["appliances"]["Fan"]
    assert fan["energy_wh"] == pytest.approx(wh(45, 30))
    assert fan["readings_in_period"] == 1


def test_reading_before_start_is_held_into_the_period(local, db_path):
    # 45 W at 0 s, next at 100 s; period starts at 30 s: held 30..60 s
    store(db_path, "dev-a", [(0, 45.0, 12.0), (100, 45.0, 12.0)])
    fan = summary(local, start=30, end=100)["appliances"]["Fan"]
    assert fan["energy_wh"] == pytest.approx(wh(45, 30))
    assert fan["measured_seconds"] == 30.0
    assert fan["readings_in_period"] == 0
    # A reading more than G before start cannot reach it
    assert summary(local, start=61, end=100)["appliances"]["Fan"][
        "energy_wh"] == 0.0


def test_empty_period(local, db_path):
    store(db_path, "dev-a", EXAMPLE)
    body = summary(local, start=3600, end=7200)
    for appliance in body["appliances"].values():
        assert appliance["energy_wh"] == 0.0
        assert appliance["coverage_percent"] == 0.0
        assert appliance["unmeasured_seconds"] == 3600.0
        assert appliance["average_power_w"] is None
        assert appliance["energy_wh_by_source"] == {}
    assert body["sources"] == [] and body["source_label"] is None
    assert body["combined"]["energy_wh"] == 0.0


def test_device_without_any_readings(local, db_path):
    store(db_path, "dev-empty", [])
    body = summary(local, device="dev-empty")
    assert body["combined"]["energy_wh"] == 0.0
    assert body["appliances"]["Fan"]["latest_reading"] is None


def test_mixed_sources_are_reported_separately(local, db_path):
    # Fan: esp32 36 W for 10 s (0.1 Wh), simulated 72 W for 10 s (0.2 Wh)
    store(db_path, "dev-a", [(0, 36.0, 12.0, "esp32"),
                             (10, 72.0, 12.0, SIM), (20, 0.0, 0.0, SIM)])
    body = summary(local, end=20)
    fan = body["appliances"]["Fan"]
    assert fan["energy_wh_by_source"] == {
        "esp32": pytest.approx(0.1), SIM: pytest.approx(0.2)}
    assert fan["sources"] == ["esp32", SIM]
    assert fan["source_label"] == "mixed"
    assert body["source_label"] == "mixed"
    assert body["combined"]["energy_wh_by_source"]["esp32"] == pytest.approx(
        0.1 + wh(12, 10))


def test_simulated_only_is_labelled_simulated(local, db_path):
    store(db_path, "dev-a", EXAMPLE)
    body = summary(local)
    assert body["sources"] == [SIM]
    assert body["source_label"] == SIM
    assert body["appliances"]["Fan"]["latest_reading"]["source"] == SIM
    assert list(body["combined"]["energy_wh_by_source"]) == [SIM]


def test_esp32_only_is_labelled_esp32(local, db_path):
    store(db_path, "dev-hw", [(0, 45.0, 12.0, "esp32"),
                              (60, 45.0, 12.0, "esp32")], "esp32")
    body = summary(local, device="dev-hw", end=60)
    assert body["source_label"] == "esp32"


def test_gaps_are_capped(local, db_path):
    # 45 W, readings 300 s apart: 60 s counted, 240 s unmeasured
    store(db_path, "dev-a", [(0, 45.0, 0.0), (300, 45.0, 0.0)])
    fan = summary(local, end=300)["appliances"]["Fan"]
    assert fan["energy_wh"] == pytest.approx(0.75)
    assert fan["unmeasured_seconds"] == 240.0
    assert fan["coverage_percent"] == pytest.approx(20.0)
    assert fan["capped_gaps"] == 1


def test_missing_sequence_numbers(local, db_path):
    store(db_path, "dev-a", [(0, 45.0, 12.0, SIM, 1), (10, 45.0, 12.0, SIM, 2),
                             (20, 45.0, 12.0, SIM, 6), (30, 45.0, 12.0, SIM, 7)])
    fan = summary(local, end=30)["appliances"]["Fan"]
    assert fan["missing_sequence_numbers"] == 3
    assert fan["energy_wh"] == pytest.approx(wh(45, 30))
    assert fan["duplicate_readings"] == 0


def test_default_period_is_24_hours_before_the_request(local, db_path):
    store(db_path, "dev-a", [])
    before = datetime.now(timezone.utc)
    body = local.get(SUMMARY, params={"device_id": "dev-a"}).json()
    period = body["period"]
    assert period["start_time_defaulted"] and period["end_time_defaulted"]
    assert period["seconds"] == 86_400.0
    end = datetime.fromisoformat(period["end_time"].replace("Z", "+00:00"))
    assert before - timedelta(milliseconds=1) <= end <= \
        datetime.now(timezone.utc)
    only_end = summary(local, start=None, end=3600)["period"]
    assert only_end["start_time"] == utc_timestamp(at(3600) -
                                                   timedelta(hours=24))
    assert only_end["start_time_defaulted"] is True


def test_offsets_are_converted_to_utc(local, db_path):
    store(db_path, "dev-a", EXAMPLE)
    body = local.get(SUMMARY, params={
        "device_id": "dev-a", "start_time": "2026-12-12T23:00:00+05:00",
        "end_time": "2026-12-12T23:03:00+05:00"}).json()
    assert body["period"]["start_time"] == iso(0)
    assert body["appliances"]["Fan"]["energy_wh"] == pytest.approx(1.5)


def test_simulator_readings_through_telemetry(local, db_path):
    code = sim_main.main(
        ["--scenario", "A", "--interval", "0", "--device-id", "sim-tel"],
        env={"SMART_HOME_SIMULATOR_API_KEY": SIMULATOR_KEY,
             "SMART_HOME_DB_PATH": str(db_path)},
        http=local, out=lambda *args: None, sleep=lambda seconds: None)
    assert code == 0
    body = local.get(SUMMARY, params={"device_id": "sim-tel"}).json()
    assert body["source_label"] == SIM
    fan = body["appliances"]["Fan"]
    assert fan["readings_in_period"] >= 2
    # The readings arrived milliseconds apart, not 2 s apart
    assert fan["measured_seconds"] < 2.0 * (fan["readings_in_period"] - 1)


# ---------------------------------------------------------------
# Summary: validation and errors
# ---------------------------------------------------------------

@pytest.mark.parametrize("params, location", [
    ({}, "device_id"),
    ({"device_id": "bad id!"}, "device_id"),
    ({"device_id": "dev-a", "start_time": "2026-12-12T18:00:00"},
     "start_time"),
    ({"device_id": "dev-a", "end_time": "2026-12-12 18:00:00Z"}, "end_time"),
    ({"device_id": "dev-a", "start_time": "2026-02-30T00:00:00Z"},
     "start_time"),
    ({"device_id": "dev-a", "start_time": "2019-12-31T23:59:59Z"},
     "start_time"),
    ({"device_id": "dev-a", "start_time": "1765562400"}, "start_time"),
    ({"device_id": "dev-a", "start_time": iso(60), "end_time": iso(60)},
     "start_time"),
    ({"device_id": "dev-a", "start_time": iso(60), "end_time": iso(0)},
     "start_time"),
    ({"device_id": "dev-a", "start_time": iso(0),
      "end_time": utc_timestamp(at(0) + timedelta(days=31, seconds=1))},
     "start_time"),
    ({"device_id": "dev-a", "bucket": "1h"}, "bucket"),
    ({"device_id": "dev-a", "limit": "5"}, "limit"),
])
def test_summary_rejects_invalid_queries(local, db_path, params, location):
    store(db_path, "dev-a", EXAMPLE)
    response = local.get(SUMMARY, params=params)
    assert response.status_code == 422
    assert location in [error["loc"][-1]
                        for error in response.json()["detail"]]


def test_period_of_exactly_31_days_is_accepted(local, db_path):
    store(db_path, "dev-a", EXAMPLE)
    body = summary(local, start=0, end=31 * 86_400)
    assert body["period"]["seconds"] == 31 * 86_400


@pytest.mark.parametrize("query", [
    "device_id=dev-a&device_id=dev-b",
    "device_id=dev-a&start_time=2026-12-12T18:00:00Z"
    "&start_time=2026-12-12T18:01:00Z",
])
def test_summary_rejects_repeated_parameters(local, db_path, query):
    store(db_path, "dev-a", EXAMPLE)
    response = local.get(f"{SUMMARY}?{query}")
    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "repeated_parameter"


def test_unknown_device_is_404(local, db_path):
    response = local.get(SUMMARY, params={"device_id": "nobody"})
    assert response.status_code == 404
    assert response.json() == {"detail": "Device not found."}


def test_missing_database_is_503_and_not_created(tmp_path, settings_for):
    missing = tmp_path / "missing" / "energy.db"
    settings_for(missing)
    http = client_at("127.0.0.1")
    for path, params in ((SUMMARY, {"device_id": "dev-a"}),
                         (HISTORY, {"device_id": "dev-a", "bucket": "1h"})):
        response = http.get(path, params=params)
        assert response.status_code == 503
        assert response.json() == {"detail": "Database unavailable."}
    assert not missing.exists() and not missing.parent.exists()


def test_uninitialized_database_is_503(tmp_path, settings_for):
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    settings_for(empty)
    response = client_at("127.0.0.1").get(SUMMARY,
                                          params={"device_id": "dev-a"})
    assert response.status_code == 503
    assert empty.stat().st_size == 0


def test_too_many_readings_is_422(local, db_path, monkeypatch):
    store(db_path, "dev-a", EXAMPLE)
    monkeypatch.setattr(energy_monitoring_service, "MAX_READINGS", 3)
    for path, extra in ((SUMMARY, {}), (HISTORY, {"bucket": "1h"})):
        response = local.get(path, params={
            "device_id": "dev-a", "start_time": iso(0),
            "end_time": iso(200), **extra})
        assert response.status_code == 422
        error = response.json()["detail"][0]
        assert error["type"] == "too_many_readings"
        assert "4 readings" in error["msg"] and "at most 3" in error["msg"]
    monkeypatch.setattr(energy_monitoring_service, "MAX_READINGS", 4)
    assert local.get(SUMMARY, params={"device_id": "dev-a",
                                      "start_time": iso(0),
                                      "end_time": iso(200)}
                     ).status_code == 200


def test_inconsistent_stored_readings_give_a_clear_error(local, db_path,
                                                         caplog):
    # A higher sequence stored at an earlier time (a clock that moved
    # back). The engine refuses; it does not guess a restart.
    store(db_path, "dev-a", [(0, 45.0, 12.0, SIM, 5),
                             (10, 45.0, 12.0, SIM, 3)])
    with caplog.at_level(logging.ERROR):
        response = local.get(SUMMARY, params={
            "device_id": "dev-a", "start_time": iso(0),
            "end_time": iso(20)})
    assert response.status_code == 500
    assert response.json() == {"detail": "Stored readings are inconsistent; "
                                         "energy cannot be calculated."}
    assert "45.0" not in caplog.text


def test_unexpected_error_is_a_generic_500(local, db_path, monkeypatch):
    store(db_path, "dev-a", EXAMPLE)

    def broken(*args, **kwargs):
        raise RuntimeError("secret detail")
    monkeypatch.setattr(energy_monitoring_service, "energy_summary", broken)
    response = local.get(SUMMARY, params={"device_id": "dev-a"})
    assert response.status_code == 500
    assert response.json() == {"detail": "Energy query failed."}


# ---------------------------------------------------------------
# History: buckets
# ---------------------------------------------------------------

def test_15m_buckets_are_utc_aligned_and_split_intervals(local, db_path):
    # 45 W from 14:00 to 16:00 after 18:00 (readings every 60 s), so
    # the 18:15 boundary splits the held power: 60 s before, 60 s after.
    store(db_path, "dev-a", [(840 + 60 * i, 45.0, 0.0) for i in range(3)])
    body = history(local, "15m", start=0, end=1800, appliance_name="Fan")
    assert body["timezone"] == "UTC"
    items = body["items"]
    assert [(i["bucket_start"], i["bucket_end"]) for i in items] == [
        (iso(900), iso(1800)), (iso(0), iso(900))]
    assert items[1]["appliances"]["Fan"]["energy_wh"] == pytest.approx(
        wh(45, 60))
    assert items[0]["appliances"]["Fan"]["energy_wh"] == pytest.approx(
        wh(45, 60))
    assert items[1]["local_date"] is None


def test_15m_buckets_align_to_the_quarter_hour(local, db_path):
    store(db_path, "dev-a", [])
    body = history(local, "15m", start=100, end=2000)
    starts = [i["bucket_start"] for i in body["items"]]
    assert starts == [iso(1800), iso(900), iso(0)]
    assert body["items"][-1]["period_start"] == iso(100)
    assert body["items"][0]["period_end"] == iso(2000)


def test_1h_buckets(local, db_path):
    # Readings every 30 s across 18:59:00 .. 19:01:00; the 19:00 boundary
    # gives 60 s of 100 W on each side.
    store(db_path, "dev-a", [(3540 + 30 * i, 100.0, 10.0) for i in range(5)])
    items = history(local, "1h", start=0, end=7200)["items"]
    assert [i["bucket_start"] for i in items] == [iso(3600), iso(0)]
    assert [i["appliances"]["Fan"]["energy_wh"] for i in items] == [
        pytest.approx(wh(100, 60)), pytest.approx(wh(100, 60))]
    assert [i["combined"]["energy_wh"] for i in items] == [
        pytest.approx(wh(110, 60)), pytest.approx(wh(110, 60))]
    assert all(not i["is_partial"] for i in items)


def test_1d_buckets_split_at_karachi_midnight(local, db_path):
    # 45 W from 18:58 to 19:02 UTC (readings every 60 s). Karachi
    # midnight is 19:00 UTC: 120 s (1.5 Wh) on each local day.
    store(db_path, "dev-a", [(3480 + 60 * i, 45.0, 0.0) for i in range(5)])
    body = history(local, "1d", start=3480, end=3720)
    assert body["timezone"] == "Asia/Karachi"
    newer, older = body["items"]
    assert older["local_date"] == "2026-12-12"
    assert newer["local_date"] == "2026-12-13"
    assert older["bucket_start"] == "2026-12-11T19:00:00.000Z"
    assert older["bucket_end"] == newer["bucket_start"] == \
        "2026-12-12T19:00:00.000Z"
    assert newer["bucket_end"] == "2026-12-13T19:00:00.000Z"
    assert older["appliances"]["Fan"]["energy_wh"] == pytest.approx(1.5)
    assert newer["appliances"]["Fan"]["energy_wh"] == pytest.approx(1.5)
    assert older["period_end"] == newer["period_start"] == iso(3600)


def test_1d_bucket_is_24_hours_today_and_utc_midnight_is_not_a_boundary(
        local, db_path):
    store(db_path, "dev-a", [])
    items = history(local, "1d", start=3600, end=3600 + 86_400)["items"]
    assert len(items) == 1 and not items[0]["is_partial"]
    assert items[0]["local_date"] == "2026-12-13"


@pytest.mark.parametrize("day, hours", [
    (date(2026, 12, 13), 24),
    (date(2008, 6, 1), 23),     # Pakistan daylight saving time (2008)
    (date(2008, 10, 31), 25),
])
def test_local_day_buckets_follow_the_timezone_database(day, hours):
    # Query times must be 2020 or later, so the DST days of 2008 are
    # checked on the bucket function the endpoint uses.
    start = datetime.combine(day, datetime.min.time(),
                             tzinfo=energy_calculation.LOCAL_TIMEZONE)
    start = start.astimezone(timezone.utc)
    if hours == 23:
        start = energy_calculation.local_day_bounds(day)[0]
    bounds = bucket_bounds("1d", start, start + timedelta(hours=1))
    assert len(bounds) == 1
    bucket_start, bucket_end, local_date = bounds[0]
    assert local_date == day
    assert bucket_end - bucket_start == timedelta(hours=hours)


def test_partial_first_and_last_buckets(local, db_path):
    store(db_path, "dev-a", [(s, 36.0, 0.0) for s in range(600, 3901, 60)])
    items = history(local, "15m", start=600, end=3900)["items"]
    # Buckets 0-900 (cut to 600-900), 900, 1800, 2700, 3600 (cut to 3900)
    assert [i["is_partial"] for i in items] == [True, False, False, False,
                                                True]
    first, last = items[-1], items[0]
    assert (first["period_start"], first["period_end"]) == (iso(600),
                                                            iso(900))
    assert (first["bucket_start"], first["bucket_end"]) == (iso(0), iso(900))
    assert (last["period_start"], last["period_end"]) == (iso(3600),
                                                          iso(3900))
    fan = first["appliances"]["Fan"]
    assert fan["measured_seconds"] == 300.0
    assert fan["coverage_percent"] == 100.0
    assert fan["energy_wh"] == pytest.approx(wh(36, 300))
    for item in items:
        assert item["period_start"] >= iso(600)
        assert item["period_end"] <= iso(3900)


def test_bucket_gaps_and_coverage(local, db_path):
    # 45 W at 0 s and 600 s: 60 s counted in the first 15 min bucket
    store(db_path, "dev-a", [(0, 45.0, 0.0), (600, 45.0, 0.0),
                             (660, 45.0, 0.0)])
    item = history(local, "15m", start=0, end=900,
                   appliance_name="Fan")["items"][0]
    fan = item["appliances"]["Fan"]
    assert fan["measured_seconds"] == 120.0
    assert fan["unmeasured_seconds"] == 780.0
    assert fan["coverage_percent"] == pytest.approx(120 / 900 * 100)
    assert fan["average_power_w"] == pytest.approx(45.0)
    assert fan["energy_wh"] == pytest.approx(wh(45, 120))


def test_bucket_totals_match_the_summary(local, db_path):
    rows, t = [], 0.0
    for i in range(400):
        t += (1.5, 2.0, 7.25, 59.0, 75.0, 400.0)[i % 6]
        rows.append((t, (0.0, 45.0, 101.0)[i % 3], (0.0, 12.0)[i % 2]))
    store(db_path, "dev-a", rows)
    end = int(t) + 100
    total = summary(local, start=0, end=end)
    for bucket in ("15m", "1h", "1d"):
        items = history(local, bucket, start=0, end=end,
                        limit=1000)["items"]
        for name in ("Fan", "LED"):
            assert sum(i["appliances"][name]["energy_wh"] for i in items) \
                == pytest.approx(total["appliances"][name]["energy_wh"],
                                 rel=1e-9)
            assert sum(i["appliances"][name]["measured_seconds"]
                       for i in items) == pytest.approx(
                total["appliances"][name]["measured_seconds"], abs=1e-6)
        assert sum(i["combined"]["energy_wh"] for i in items) == \
            pytest.approx(total["combined"]["energy_wh"], rel=1e-9)


# ---------------------------------------------------------------
# History: appliance filter
# ---------------------------------------------------------------

def test_history_without_filter_has_both_and_combined(local, db_path):
    store(db_path, "dev-a", EXAMPLE)
    item = history(local, "1h", start=0, end=180)["items"][0]
    assert set(item["appliances"]) == {"Fan", "LED"}
    assert set(item["appliances"]["Fan"]) == ENERGY_KEYS
    assert item["combined"]["energy_wh"] == pytest.approx(1.8)
    assert item["combined"]["energy_wh"] == pytest.approx(
        item["appliances"]["Fan"]["energy_wh"]
        + item["appliances"]["LED"]["energy_wh"])


@pytest.mark.parametrize("name, energy", [("Fan", 1.5), ("LED", 0.3)])
def test_history_appliance_filter(local, db_path, name, energy):
    store(db_path, "dev-a", EXAMPLE)
    body = history(local, "1h", start=0, end=180, appliance_name=name)
    assert body["filters"] == {"bucket": "1h", "appliance_name": name}
    item = body["items"][0]
    assert list(item["appliances"]) == [name]
    assert item["appliances"][name]["energy_wh"] == pytest.approx(energy)
    assert item["combined"] is None


# ---------------------------------------------------------------
# History: pagination
# ---------------------------------------------------------------

def test_pagination_is_newest_first_and_stable(local, db_path):
    store(db_path, "dev-a", [(60 * i, 45.0, 12.0) for i in range(121)])
    full = history(local, "15m", start=0, end=7200, limit=1000)
    assert full["pagination"] == {"limit": 1000, "offset": 0, "returned": 8,
                                  "total": 8, "has_more": False}
    starts = [i["bucket_start"] for i in full["items"]]
    assert starts == sorted(starts, reverse=True)
    pages = []
    for offset in range(0, 8, 3):
        page = history(local, "15m", start=0, end=7200, limit=3,
                       offset=offset)
        assert page["pagination"]["total"] == 8
        assert page["pagination"]["has_more"] == (offset + 3 < 8)
        pages += page["items"]
    assert pages == full["items"]
    again = history(local, "15m", start=0, end=7200, limit=1000)
    assert again == full


def test_offset_beyond_the_last_bucket_is_an_empty_page(local, db_path):
    store(db_path, "dev-a", EXAMPLE)
    body = history(local, "1h", start=0, end=7200, offset=5)
    assert body["items"] == []
    assert body["pagination"] == {"limit": 100, "offset": 5, "returned": 0,
                                  "total": 2, "has_more": False}
    response = local.get(HISTORY, params={
        "device_id": "nobody", "bucket": "1h", "offset": 5})
    assert response.status_code == 404


def test_largest_limit_and_offset(local, db_path):
    store(db_path, "dev-a", [])
    body = history(local, "15m", start=0, end=31 * 86_400, limit=1000,
                   offset=1_000_000)
    assert body["pagination"]["total"] == 31 * 96
    assert body["items"] == []
    body = history(local, "15m", start=0, end=31 * 86_400, limit=1000)
    assert len(body["items"]) == 1000


def test_buckets_without_readings_are_listed_with_zero_coverage(
        local, db_path):
    store(db_path, "dev-a", [])
    items = history(local, "1h", start=0, end=7200)["items"]
    assert len(items) == 2
    for item in items:
        fan = item["appliances"]["Fan"]
        assert fan["energy_wh"] == 0.0
        assert fan["coverage_percent"] == 0.0
        assert fan["average_power_w"] is None


# ---------------------------------------------------------------
# History: validation
# ---------------------------------------------------------------

@pytest.mark.parametrize("params, location", [
    ({"device_id": "dev-a"}, "bucket"),
    ({"device_id": "dev-a", "bucket": "30m"}, "bucket"),
    ({"device_id": "dev-a", "bucket": "1H"}, "bucket"),
    ({"device_id": "dev-a", "bucket": "1d", "appliance_name": "fan"},
     "appliance_name"),
    ({"device_id": "dev-a", "bucket": "1d", "appliance_name": "Heater"},
     "appliance_name"),
    ({"device_id": "dev-a", "bucket": "1d", "limit": "0"}, "limit"),
    ({"device_id": "dev-a", "bucket": "1d", "limit": "1001"}, "limit"),
    ({"device_id": "dev-a", "bucket": "1d", "limit": "1.0"}, "limit"),
    ({"device_id": "dev-a", "bucket": "1d", "offset": "-1"}, "offset"),
    ({"device_id": "dev-a", "bucket": "1d", "offset": "1000001"}, "offset"),
    ({"device_id": "dev-a", "bucket": "1d", "start_time": "yesterday"},
     "start_time"),
    ({"device_id": "dev-a", "bucket": "1d", "start_time": iso(0),
      "end_time": utc_timestamp(at(0) + timedelta(days=32))}, "start_time"),
    ({"device_id": "dev-a", "bucket": "1d", "sort": "asc"}, "sort"),
    ({"bucket": "1d"}, "device_id"),
])
def test_history_rejects_invalid_queries(local, db_path, params, location):
    store(db_path, "dev-a", EXAMPLE)
    response = local.get(HISTORY, params=params)
    assert response.status_code == 422
    assert location in [error["loc"][-1]
                        for error in response.json()["detail"]]


@pytest.mark.parametrize("query", [
    "device_id=dev-a&bucket=1h&bucket=1d",
    "device_id=dev-a&bucket=1h&appliance_name=Fan&appliance_name=LED",
    "device_id=dev-a&bucket=1h&limit=5&limit=50",
])
def test_history_rejects_repeated_parameters(local, db_path, query):
    store(db_path, "dev-a", EXAMPLE)
    response = local.get(f"{HISTORY}?{query}")
    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "repeated_parameter"


def test_history_unknown_device_is_404(local, db_path):
    response = local.get(HISTORY, params={"device_id": "nobody",
                                          "bucket": "1d"})
    assert response.status_code == 404
    assert response.json() == {"detail": "Device not found."}


# ---------------------------------------------------------------
# Read-only
# ---------------------------------------------------------------

def test_endpoints_do_not_change_the_database(local, db_path):
    store(db_path, "dev-a", EXAMPLE)
    before = dump(db_path)
    mtime = os.stat(db_path).st_mtime_ns
    summary(local)
    for bucket in ("15m", "1h", "1d"):
        history(local, bucket)
    local.get(SUMMARY, params={"device_id": "nobody"})
    assert dump(db_path) == before
    assert os.stat(db_path).st_mtime_ns == mtime


def test_endpoints_use_the_read_only_connection(local, db_path, monkeypatch):
    store(db_path, "dev-a", EXAMPLE)
    import backend.database as database

    def refused(*args, **kwargs):
        raise AssertionError("read-write connection used")
    monkeypatch.setattr(database, "connect", refused)
    monkeypatch.setattr(energy_monitoring_service, "connect", refused,
                        raising=False)
    assert local.get(SUMMARY, params={"device_id": "dev-a"}).status_code \
        == 200
    assert local.get(HISTORY, params={"device_id": "dev-a",
                                      "bucket": "1h"}).status_code == 200


def test_service_sql_only_reads_and_uses_parameters():
    for sql in energy_monitoring_service.ALL_SQL:
        words = sql.upper().split()
        assert words[0] == "SELECT"
        for word in ("INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE",
                     "DROP", "ALTER", "ATTACH", "PRAGMA"):
            assert word not in words
        assert "%" not in sql and "{" not in sql


def test_query_plans_use_indexes(db_path):
    store(db_path, "dev-a", EXAMPLE)
    params = {"device_id": "dev-a", "low": iso(0), "high": iso(180),
              "appliance": "Fan"}
    with sqlite3.connect(db_path) as conn:
        for sql in energy_monitoring_service.ALL_SQL:
            used = {k: v for k, v in params.items() if f":{k}" in sql}
            plan = " | ".join(row[3] for row in conn.execute(
                "EXPLAIN QUERY PLAN " + sql, used))
            assert "SCAN" not in plan, plan
            assert "TEMP B-TREE" not in plan, plan
            if "sensor_readings" in sql:
                assert "ix_sensor_readings_device_received" in plan, plan


# ---------------------------------------------------------------
# The engine is the only calculation
# ---------------------------------------------------------------

def test_service_has_no_energy_formula_of_its_own():
    code = inspect.getsource(energy_monitoring_service).split('"""', 2)[2]
    for text in ("3600", "1000.0", "/ 1000", "* power", "power_w *"):
        assert text not in code, text


def test_energy_comes_from_the_engine(local, db_path, monkeypatch):
    store(db_path, "dev-a", EXAMPLE)
    calls = []
    original = energy_calculation.summarize_energy

    def counted(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)
    monkeypatch.setattr(energy_monitoring_service, "summarize_energy",
                        counted)
    summary(local)
    assert len(calls) == 2          # Fan and LED
    history(local, "15m")
    assert len(calls) == 4          # one 15-minute bucket, two appliances


def test_whole_house_forecast_model_is_not_used(local, db_path, monkeypatch):
    store(db_path, "dev-a", EXAMPLE)

    def refused(*args, **kwargs):
        raise AssertionError("UCI forecasting model used")
    monkeypatch.setattr(backend.energy_service, "predict", refused)
    assert local.get(SUMMARY, params={"device_id": "dev-a"}).status_code \
        == 200
    assert local.get(HISTORY, params={"device_id": "dev-a",
                                      "bucket": "1d"}).status_code == 200


# ---------------------------------------------------------------
# Security: this computer only
# ---------------------------------------------------------------

@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "::ffff:127.0.0.1"])
def test_loopback_clients_are_allowed(db_path, settings_for, host):
    settings_for(db_path)
    store(db_path, "dev-a", EXAMPLE)
    http = client_at(host)
    assert http.get(SUMMARY, params={"device_id": "dev-a"}).status_code == 200
    assert http.get(HISTORY, params={"device_id": "dev-a",
                                     "bucket": "1h"}).status_code == 200


@pytest.mark.parametrize("host", ["192.168.1.20", "10.0.0.5", "172.16.0.1",
                                  "8.8.8.8", "::2", "fe80::1",
                                  "127.0.0.2", "0.0.0.0", "testclient"])
def test_other_clients_are_refused(db_path, settings_for, host):
    settings_for(db_path)
    store(db_path, "dev-a", EXAMPLE)
    http = client_at(host)
    for path in (SUMMARY, HISTORY):
        # Invalid parameters too: the refusal comes first
        response = http.get(path, params={"device_id": "dev-a",
                                          "bucket": "2h"})
        assert response.status_code == 403
        assert response.json() == {"detail": backend.ENERGY_LOOPBACK_DETAIL}


@pytest.mark.parametrize("headers", [
    {"X-Forwarded-For": "127.0.0.1"}, {"X-Real-IP": "127.0.0.1"},
    {"Forwarded": "for=127.0.0.1"}, {"Host": "127.0.0.1"},
    {"Origin": "http://127.0.0.1:5500"},
])
def test_spoofed_headers_do_not_unlock_access(db_path, settings_for,
                                              headers):
    settings_for(db_path)
    store(db_path, "dev-a", EXAMPLE)
    response = client_at("192.168.1.20").get(
        SUMMARY, params={"device_id": "dev-a"}, headers=headers)
    assert response.status_code == 403


def test_refusal_log_has_no_client_address(db_path, settings_for, caplog):
    settings_for(db_path)
    with caplog.at_level(logging.WARNING):
        client_at("192.168.1.77").get(SUMMARY, params={"device_id": "dev-a"})
    assert "192.168.1.77" not in caplog.text
    assert "/api/v1/energy/summary" in caplog.text


# ---------------------------------------------------------------
# Existing endpoints, OpenAPI and README
# ---------------------------------------------------------------

def test_existing_apis_unchanged(local, db_path):
    store(db_path, "dev-a", EXAMPLE)
    before = local.get("/api/v1/history/appliances",
                       params={"device_id": "dev-a",
                               "end_time": iso(3600)}).json()
    summary(local)
    history(local, "1h")
    after = local.get("/api/v1/history/appliances",
                      params={"device_id": "dev-a",
                              "end_time": iso(3600)}).json()
    assert before == after
    assert after["pagination"]["total"] == 8
    assert local.get("/api/v1/alerts").status_code == 200
    assert local.get("/api/v1/devices").json()["pagination"]["total"] == 1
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


def test_telemetry_unchanged_and_energy_reads_it(local, db_path):
    response = local.post("/api/v1/telemetry", headers={
        "X-Device-Key": SIMULATOR_KEY}, json={
        "device_id": "sim-new", "sequence": 0,
        "environment": {"temperature": 21.8, "humidity": 27.0,
                        "light": 455.0, "co2": 950.0},
        "appliances": {"Fan": {"state": 1, "power_w": 45.0},
                       "LED": {"state": 1, "power_w": 12.0}}})
    assert response.status_code == 200
    assert response.json()["records_persisted"]["appliance_readings"] == 2
    body = local.get(SUMMARY, params={"device_id": "sim-new"}).json()
    assert body["appliances"]["Fan"]["readings_in_period"] == 1
    assert body["appliances"]["Fan"]["energy_wh"] == 0.0   # final reading


def test_openapi_documents_energy_endpoints():
    paths = TestClient(backend.app).get("/openapi.json").json()["paths"]
    assert set(paths[SUMMARY]) == {"get"}
    assert set(paths[HISTORY]) == {"get"}
    assert {p["name"] for p in paths[SUMMARY]["get"]["parameters"]} == {
        "device_id", "start_time", "end_time"}
    assert {p["name"] for p in paths[HISTORY]["get"]["parameters"]} == {
        "device_id", "appliance_name", "bucket", "start_time", "end_time",
        "limit", "offset"}


def test_readme_documents_energy_endpoints():
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(
        encoding="utf-8")
    for text in ("/api/v1/energy/summary", "/api/v1/energy/history",
                 "Asia/Karachi", "current_power_w", "is_partial",
                 "not real hardware", "whole-house"):
        assert text in readme, text
