"""Tasks 15F-D to 15F-G: Energy Analytics in a real browser (device
selection and requests, figures, hourly chart, recommendations and the
savings simulation).

The dashboard's own index.html and js/app.js run in a headless Chrome or
Edge. Only window.fetch is replaced (tests/frontend/fetch_stub.js), so
the dashboard never reaches a backend. Every response the stub returns
is a real response of this backend, produced here with FastAPI's
TestClient against a temporary database (never the development
database): device lists, summaries, histories, recommendations, savings
simulations, and the real 403, 404, 422 and 503 error bodies.

The scenarios are in tests/frontend/energy_harness.js. If neither Chrome
nor Edge is installed, these tests are skipped (set
SMART_HOME_TEST_BROWSER to a browser executable to choose one).
"""

import dataclasses
import http.server
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import main as backend
from backend.database import connect, initialize_database, utc_timestamp
from backend.services import (
    energy_monitoring_service, recommendation_service, savings_service)

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "dashboard" / "frontend"
HARNESS_DIR = ROOT / "tests" / "frontend"
APP_PAGE = "/dashboard/frontend/__harness_index.html"
APP_SCRIPT_TAG = '<script src="js/app.js"></script>'
STUB_SCRIPT_TAG = '<script src="/tests/frontend/fetch_stub.js"></script>'
RESULT_TIMEOUT_SECONDS = 90

# Scenario names reported by energy_harness.js; every one must run.
SCENARIOS = [
    "overview_default_sends_no_energy_requests",
    "overview_navigation_sends_no_energy_requests",
    "device_list_success",
    "device_names_are_shown_as_text",
    "empty_device_list",
    "malformed_device_responses",
    "saved_device_valid",
    "saved_device_invalid",
    "saved_device_id_rejected_before_use",
    "storage_holds_only_the_device_id",
    "device_selection_change",
    "energy_requests_success",
    "device_without_readings",
    "device_with_stale_telemetry",
    "summary_request_fails",
    "history_request_fails",
    "recommendations_request_fails",
    "malformed_energy_response",
    "response_for_another_device_rejected",
    "http_403_access_denied",
    "http_404_device_not_found",
    "http_422_invalid_request",
    "http_422_too_many_readings",
    "http_503_database_unavailable",
    "unexpected_http_status",
    "backend_unreachable",
    "devices_request_fails",
    "manual_refresh",
    "refresh_failure_keeps_last_update_as_stale",
    "no_refetch_when_returning_to_view",
    "no_automatic_polling",
    "duplicate_refresh_prevented",
    "stale_response_ignored_after_device_change",
    "navigation_away_aborts_pending_requests",
    "navigation_during_device_discovery",
    "failed_load_waits_for_manual_refresh",
    "overview_demo_requests_unchanged",
    # Task 15F-E: figures and Fan/LED comparison
    "kpis_from_real_summary",
    "fan_and_led_energy_values",
    "combined_energy_in_kwh",
    "current_power_requires_both_appliances",
    "null_current_power",
    "stale_readings",
    "zero_energy",
    "missing_appliance_data",
    "source_labels",
    "partial_coverage",
    "malformed_summary",
    "failed_refresh_keeps_figures_marked_outdated",
    "summary_shown_when_another_request_fails",
    "device_change_while_pending",
    "no_fabricated_zero_values",
    "tiny_values_not_rounded_to_zero",
    "no_horizontal_overflow",
    # Task 15F-F: hourly energy chart
    "history_valid_hourly_chart",
    "history_fan_led_and_combined_values",
    "history_stacked_total_on_scale",
    "history_units_and_large_values",
    "history_all_zero_measured",
    "history_small_values_visible",
    "history_missing_appliance",
    "history_zero_measured_seconds",
    "history_gap_hours_exact",
    "history_partial_coverage",
    "history_partial_first_and_last_buckets",
    "history_time_labels_and_timezone",
    "history_source_labels",
    "history_empty_states",
    "history_stale_telemetry",
    "history_coverage_rounding_from_backend",
    "history_invalid_timestamps",
    "history_malformed_energy_values",
    "history_missing_fields",
    "history_refresh_updates_chart",
    "history_device_change",
    "history_not_requested_on_overview",
    "history_no_polling",
    "history_duplicate_requests_prevented",
    "history_late_response_ignored",
    "history_navigation_while_pending",
    "history_http_errors",
    "history_failed_refresh_keeps_chart",
    "history_new_device_never_shows_old_chart",
    "history_shown_when_summary_fails",
    "history_accessibility",
    "history_responsive_no_overflow",
    # Task 15F-G: recommendations and simulated savings
    "advice_fan_recommendation",
    "advice_led_recommendation",
    "advice_both_appliances_recommended",
    "advice_no_recommendation_multiple_reasons",
    "advice_stale_and_missing_telemetry",
    "advice_malformed_responses",
    "advice_api_errors",
    "advice_device_change_while_pending",
    "advice_failed_refresh_keeps_previous",
    "savings_fan_simulation",
    "savings_led_simulation",
    "savings_combined_fan_and_led",
    "savings_no_valid_recommendation",
    "savings_not_simulated_null_times",
    "savings_malformed_responses",
    "savings_api_errors",
    "savings_duration_control",
    "savings_invalid_duration_never_sent",
    "savings_device_change_while_pending",
    "savings_failed_refresh_and_failed_length",
    "savings_leaving_view_stops_simulation",
    "panels_one_request_set_per_refresh",
    "panels_wording_and_accessibility",
    "panels_responsive_no_overflow",
]


# ---------------------------------------------------------------
# Real backend responses (temporary database)
# ---------------------------------------------------------------

ON_BOTH = (("Fan", 1, 45.0), ("LED", 1, 12.0))


def _store_readings(db_path, device_id, name, moments, appliances=ON_BOTH,
                    source="simulated", first_sequence=0, register=True,
                    light=455.0, occupancy=("Unoccupied", 0.02)):
    """Store readings as telemetry would: a sensor reading, its occupancy
    result (status, P(occupied)) and one row per appliance given as
    (name, state, power_w)."""
    with connect(db_path) as conn:
        if register:
            conn.execute("INSERT INTO devices (device_id, name, device_type) "
                         "VALUES (?, ?, 'simulator')", (device_id, name))
        for sequence, moment in enumerate(moments, start=first_sequence):
            stamp = utc_timestamp(moment)
            reading_id = conn.execute(
                "INSERT INTO sensor_readings (device_id, sequence, "
                "temperature, humidity, light, co2, received_at, source) "
                "VALUES (?, ?, 21.8, 27.0, ?, 450.0, ?, ?)",
                (device_id, sequence, light, stamp, source)).lastrowid
            conn.execute(
                "INSERT INTO occupancy_predictions (sensor_reading_id, "
                "predicted_status, occupancy_probability, threshold, "
                "model_name, created_at) VALUES (?, ?, ?, 0.6, 'test', ?)",
                (reading_id, occupancy[0], occupancy[1], stamp))
            for appliance, state, power in appliances:
                conn.execute(
                    "INSERT INTO appliance_readings (sensor_reading_id, "
                    "appliance_name, state, power_w, received_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (reading_id, appliance, state, power, stamp))
        conn.commit()


def _client(host="127.0.0.1"):
    return TestClient(backend.app, raise_server_exceptions=False,
                      client=(host, 50000))


def _response(http, path, params, status=200):
    response = http.get(path, params=params)
    assert response.status_code == status, (path, params, response.text)
    return {"status": response.status_code, "body": response.json()}


SAVINGS_PATH = "/api/v1/energy/savings-simulation"


def _energy(http, device_id, period=None):
    """period: optional explicit {"start_time", "end_time"} for the summary
    and history (the API's own parameters); default: the last 24 hours.
    The savings simulation uses the API's default length (60 minutes)."""
    period = period or {}
    return {
        "savings-simulation": _response(http, SAVINGS_PATH, {"device_id": device_id}),
        "summary": _response(http, "/api/v1/energy/summary",
                             {"device_id": device_id, **period}),
        "history": _response(http, "/api/v1/energy/history",
                             {"device_id": device_id, "bucket": "1h", **period}),
        "recommendations": _response(http, "/api/v1/energy/recommendations",
                                     {"device_id": device_id}),
    }


@pytest.fixture(scope="module")
def api_fixtures(tmp_path_factory):
    folder = tmp_path_factory.mktemp("energy_frontend")
    db_path = folder / "energy_frontend.db"
    initialize_database(db_path)

    now = datetime.now(timezone.utc)
    # Every 30 s up to 2 s ago: "fresh" means newer than 30 s.
    recent = [now - timedelta(seconds=2 + s) for s in range(600, -1, -30)]
    old = [moment - timedelta(hours=3) for moment in recent]
    _store_readings(db_path, "sim-room-01", "Simulated room", recent)
    _store_readings(db_path, "sim-room-02",
                    'Room <b>two</b> <img src="x" onerror="window.__xss=1">',
                    old)
    with connect(db_path) as conn:
        conn.execute("INSERT INTO devices (device_id, name, device_type) "
                     "VALUES ('sim-empty-01', 'Empty device', 'simulator')")
        conn.commit()

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(backend, "settings", dataclasses.replace(
            backend.settings, db_path=db_path))
        # Recommendations and simulations are evaluated at the time the
        # readings were written for, so "recent" stays recent however long
        # building the fixtures takes.
        patch.setattr(recommendation_service, "utc_now", lambda: now)
        patch.setattr(savings_service, "utc_now", lambda: now)
        http = _client()
        fixtures = {
            "devices": _response(http, "/api/v1/devices", {"limit": 1000}),
            "energy": {device: _energy(http, device) for device in
                       ("sim-room-01", "sim-room-02", "sim-empty-01")},
            "summary_devices": {},
            "errors": {
                "403": _response(_client("192.168.1.20"),
                                 "/api/v1/energy/summary",
                                 {"device_id": "sim-room-01"}, 403),
                "404": _response(http, "/api/v1/energy/summary",
                                 {"device_id": "no-such-device"}, 404),
                "422": _response(http, "/api/v1/energy/summary",
                                 {"device_id": "bad id!"}, 422),
            },
        }
        # Task 15F-E: devices for the figures and the Fan/LED comparison,
        # added after the device list above was read.
        for device_id, summary in _summary_devices(db_path, now, http).items():
            fixtures["summary_devices"][device_id] = summary
        # Task 15F-G: devices for the recommendations and the simulation.
        for device_id, energy in _advice_devices(db_path, now, http).items():
            fixtures["summary_devices"][device_id] = energy
        fixtures["savings_lengths"] = {
            device: {str(minutes): _response(http, SAVINGS_PATH, {
                "device_id": device, "duration_minutes": minutes})
                for minutes in (15, 1440)}
            for device in ("sim-room-01", "sim-room-02", "sim-led-off")}
        fixtures["errors"]["422_simulation"] = _response(
            http, SAVINGS_PATH, {"device_id": "sim-overpower-01"}, 422)
        fixtures["devices_all"] = _response(http, "/api/v1/devices", {"limit": 1000})

        # The Overview anomaly demo's two fixed readings (see app.js).
        fixtures["anomaly_demo"] = {}
        for appliance, power in (("Fan", 85.0), ("LED", 15.0)):
            response = http.post("/api/anomaly/demo/predict", json={
                "appliance": appliance, "power_w": power, "state": 1})
            assert response.status_code == 200, response.text
            fixtures["anomaly_demo"][appliance] = response.json()

        patch.setattr(energy_monitoring_service, "MAX_READINGS", 5)
        fixtures["errors"]["422_too_many"] = _response(
            http, "/api/v1/energy/summary", {"device_id": "sim-room-01"}, 422)

        patch.setattr(backend, "settings", dataclasses.replace(
            backend.settings, db_path=folder / "missing" / "absent.db"))
        fixtures["errors"]["503"] = _response(
            http, "/api/v1/energy/summary", {"device_id": "sim-room-01"}, 503)
    return fixtures


def _summary_devices(db_path, now, http):
    recent = [now - timedelta(seconds=2 + s) for s in range(600, -1, -30)]
    old = [moment - timedelta(hours=3) for moment in recent]
    # Every 60 s (the backend's maximum gap) for a little over 24 hours.
    full_day = [now - timedelta(seconds=2 + 60 * k) for k in range(1441, -1, -1)]
    half = len(recent) // 2

    _store_readings(db_path, "sim-full-day", "Full day", full_day)
    _store_readings(db_path, "sim-fan-only", "Fan only", recent,
                    appliances=(("Fan", 1, 45.0),))
    _store_readings(db_path, "sim-led-off", "LED off", recent,
                    appliances=(("Fan", 1, 45.0), ("LED", 0, 0.0)))
    _store_readings(db_path, "sim-led-stale", "LED stale", old)
    _store_readings(db_path, "sim-led-stale", None, recent, register=False,
                    appliances=(("Fan", 1, 45.0),), first_sequence=len(old))
    _store_readings(db_path, "sim-esp32-01", "ESP32 room", recent, source="esp32")
    _store_readings(db_path, "sim-mixed-01", "Mixed room", recent[:half])
    _store_readings(db_path, "sim-mixed-01", None, recent[half:], register=False,
                    source="esp32", first_sequence=half)

    # Two readings 1 s apart at 0.1 W: energy and coverage far below the
    # displayed precision, but not zero.
    _store_readings(db_path, "sim-tiny-01", "Tiny load",
                    [now - timedelta(seconds=3), now - timedelta(seconds=2)],
                    appliances=(("Fan", 1, 0.1), ("LED", 1, 0.1)))

    # Task 15F-F: both appliances measured at 0 W for 3 hours (measured
    # zero).
    off_hours = [now - timedelta(seconds=2 + 60 * k) for k in range(180, -1, -1)]
    _store_readings(db_path, "sim-all-off", "All off", off_hours,
                    appliances=(("Fan", 0, 0.0), ("LED", 0, 0.0)))
    # Fan-only readings on a fixed UTC day, aligned to whole UTC hours, so
    # the hours are the same whenever the tests run (see GAPS_*).
    _store_readings(db_path, "sim-gaps-01", "Gaps", _gap_readings(),
                    appliances=(("Fan", 1, 45.0),))

    devices = ["sim-full-day", "sim-fan-only", "sim-led-off", "sim-led-stale",
               "sim-esp32-01", "sim-mixed-01", "sim-tiny-01", "sim-all-off"]
    result = {device: _energy(http, device) for device in devices}
    result["sim-gaps-01"] = _energy(http, "sim-gaps-01", {
        "start_time": utc_timestamp(GAPS_START),
        "end_time": utc_timestamp(GAPS_START + timedelta(hours=24))})
    return result


def _advice_devices(db_path, now, http):
    """Task 15F-G: readings every 30 s for 10 minutes up to 2 s before now
    (the evaluation time), light 455 lux, P(occupied) 0.02 unless stated.
    sim-led-off (Fan ON, LED OFF: Fan recommended), sim-fan-only (no LED
    reading) and sim-room-01 (both ON: both recommended) come from the
    devices above."""
    recent = [now - timedelta(seconds=2 + s) for s in range(600, -1, -30)]
    # LED ON, Fan OFF: the LED rule (stricter, needs P(unoccupied) 0.95).
    _store_readings(db_path, "sim-led-rec", "LED only on", recent,
                    appliances=(("Fan", 0, 0.0), ("LED", 1, 12.0)))
    # Both ON, but only 5 minutes of readings, a dark room and a doubtful
    # prediction: several reasons suppress both rules.
    _store_readings(db_path, "sim-unsure-01", "Unsure room", recent[10:],
                    light=120.0, occupancy=("Unoccupied", 0.35))
    # A stored Fan power the simulation refuses (over 5000 W): HTTP 422.
    _store_readings(db_path, "sim-overpower-01", "Over limit", recent,
                    appliances=(("Fan", 1, 6000.0), ("LED", 0, 0.0)))
    return {device: _energy(http, device)
            for device in ("sim-led-rec", "sim-unsure-01")}


# sim-gaps-01: a fixed UTC day, requested with that exact period (24 whole
# UTC hours, none cut). Readings every 60 s (the backend's maximum gap);
# each is held until the next, the last of a block for 60 s: hour 2 is
# measured from :00 to the next :00 (fully), hours in GAPS_HALF from :10
# to :40 (30 of 60 minutes), and other hours not at all. The device's
# very last reading is never held, so a closing reading sits at the end
# of the period (exclusive): it adds nothing inside the period.
GAPS_START = datetime(2026, 1, 15, tzinfo=timezone.utc)
GAPS_FULL = 2
GAPS_HALF = (5, 9, 13, 17)


def _gap_readings():
    hour = timedelta(hours=1)
    full = [GAPS_START + GAPS_FULL * hour + timedelta(minutes=m) for m in range(60)]
    half = [GAPS_START + h * hour + timedelta(minutes=10 + m)
            for h in GAPS_HALF for m in range(30)]
    closing = [GAPS_START + timedelta(hours=24)]
    return sorted(full + half + closing)


def test_summary_fixtures_cover_the_cases(api_fixtures):
    """The real responses behind the Task 15F-E browser scenarios."""
    summary = {device: energy["summary"]["body"]
               for device, energy in api_fixtures["summary_devices"].items()}
    full = summary["sim-full-day"]
    assert full["combined"]["energy_wh"] >= 1000        # shown in kWh
    assert full["combined"]["lowest_coverage_percent"] > 99
    fan_only = summary["sim-fan-only"]["appliances"]
    assert fan_only["LED"]["measured_seconds"] == 0       # not measured
    assert fan_only["LED"]["energy_wh"] == 0              # API's 0 means no data here
    assert fan_only["LED"]["current_power_w"] is None
    led_off = summary["sim-led-off"]["appliances"]["LED"]
    assert led_off["measured_seconds"] > 0 and led_off["energy_wh"] == 0
    assert led_off["current_power_w"] == 0
    stale = summary["sim-led-stale"]["appliances"]
    assert stale["Fan"]["current_power_w"] == 45 and stale["LED"]["current_power_w"] is None
    tiny = summary["sim-tiny-01"]
    assert 0 < tiny["combined"]["energy_wh"] < 0.05
    assert 0 < tiny["combined"]["lowest_coverage_percent"] < 0.05
    assert summary["sim-esp32-01"]["source_label"] == "esp32"
    assert summary["sim-mixed-01"]["source_label"] == "mixed"
    room_2 = api_fixtures["energy"]["sim-room-02"]["summary"]["body"]["appliances"]
    assert room_2["Fan"]["current_power_w"] is None and room_2["LED"]["current_power_w"] is None


def test_history_fixtures_cover_the_cases(api_fixtures):
    """The real hourly responses behind the Task 15F-F browser scenarios."""
    history = {device: energy["history"]["body"]
               for device, energy in {**api_fixtures["energy"],
                                      **api_fixtures["summary_devices"]}.items()}
    full = history["sim-full-day"]
    assert full["timezone"] == "UTC" and full["filters"]["bucket"] == "1h"
    assert full["pagination"]["has_more"] is False
    items = full["items"]                                 # newest first
    assert len(items) == 25
    assert items[0]["is_partial"] and items[-1]["is_partial"]
    assert not any(item["is_partial"] for item in items[1:-1])
    middle = items[5]["appliances"]
    assert middle["Fan"]["energy_wh"] == pytest.approx(45.0)
    assert middle["LED"]["energy_wh"] == pytest.approx(12.0)
    assert middle["Fan"]["coverage_percent"] == pytest.approx(100.0)
    assert items[0]["appliances"]["Fan"]["unmeasured_seconds"] > 0  # partly measured

    off = [item for item in history["sim-all-off"]["items"]
           if item["appliances"]["Fan"]["measured_seconds"] > 0]
    assert off and all(item["combined"]["energy_wh"] == 0 for item in off)
    gaps = history["sim-gaps-01"]["items"]
    assert all(item["appliances"]["LED"]["measured_seconds"] == 0 for item in gaps)
    empty = history["sim-empty-01"]["items"]
    assert empty and all(item["combined"]["energy_wh"] == 0
                         and item["appliances"]["Fan"]["measured_seconds"] == 0
                         for item in empty)
    tiny = [item for item in history["sim-tiny-01"]["items"]
            if item["combined"]["energy_wh"] > 0]
    assert tiny and all(item["combined"]["energy_wh"] < 0.05 for item in tiny)


def test_gaps_fixture_is_deterministic(api_fixtures):
    """sim-gaps-01 gives exactly the intended hours, whatever the time or
    time zone of the run: one fully measured hour, four half-measured hours
    and 19 hours without readings."""
    body = api_fixtures["summary_devices"]["sim-gaps-01"]["history"]["body"]
    assert body["period"]["start_time"] == "2026-01-15T00:00:00.000Z"
    assert body["period"]["end_time"] == "2026-01-16T00:00:00.000Z"
    items = list(reversed(body["items"]))                 # oldest first
    assert len(items) == 24
    assert not any(item["is_partial"] for item in items)
    for index, item in enumerate(items):
        fan = item["appliances"]["Fan"]
        assert item["bucket_start"] == utc_timestamp(GAPS_START + timedelta(hours=index))
        assert item["appliances"]["LED"]["measured_seconds"] == 0
        if index == GAPS_FULL:
            assert fan["measured_seconds"] == pytest.approx(3600)
            assert fan["unmeasured_seconds"] == pytest.approx(0)
            assert fan["energy_wh"] == pytest.approx(45.0)
            assert fan["coverage_percent"] == pytest.approx(100.0)
        elif index in GAPS_HALF:
            assert fan["measured_seconds"] == pytest.approx(1800)
            assert fan["energy_wh"] == pytest.approx(22.5)
            assert fan["coverage_percent"] == pytest.approx(50.0)
        else:
            assert fan["measured_seconds"] == 0
            assert fan["energy_wh"] == 0
            assert fan["energy_wh_by_source"] == {}
        assert item["combined"]["energy_wh"] == pytest.approx(fan["energy_wh"])
    summary = api_fixtures["summary_devices"]["sim-gaps-01"]["summary"]["body"]
    assert summary["appliances"]["Fan"]["measured_seconds"] == pytest.approx(3600 + 4 * 1800)


def test_advice_fixtures_cover_the_cases(api_fixtures):
    """The real responses behind the Task 15F-G browser scenarios."""
    devices = {**api_fixtures["energy"], **api_fixtures["summary_devices"]}

    def recommended(device):
        body = devices[device]["recommendations"]["body"]
        return sorted(item["appliance_name"] for item in body["recommendations"])

    def savings(device):
        return devices[device]["savings-simulation"]["body"]

    assert recommended("sim-led-off") == ["Fan"]
    assert recommended("sim-led-rec") == ["LED"]
    assert recommended("sim-room-01") == ["Fan", "LED"]
    assert recommended("sim-unsure-01") == []
    unsure = devices["sim-unsure-01"]["recommendations"]["body"]
    assert unsure["telemetry_status"] == "fresh"
    for item in unsure["suppressed"]:
        codes = [reason["code"] for reason in item["reasons"]]
        assert {"confidence_below_threshold", "dark_room_occupancy_unreliable",
                "insufficient_duration"} <= set(codes), codes
        assert item["evidence"] is not None
    led = devices["sim-led-rec"]["recommendations"]["body"]["recommendations"][0]
    assert led["rule_id"] == "R2_LED_UNOCCUPIED"
    assert led["required_unoccupied_probability"] == 0.95
    assert len(led["limitations"]) == 2

    fan = savings("sim-led-off")
    assert fan["status"] == "simulated"
    assert fan["totals"]["potential_savings"]["energy_wh"] == pytest.approx(45.0)
    assert {a["appliance_name"]: a["status"] for a in fan["appliances"]} == {
        "Fan": "simulated", "LED": "not_applicable_appliance_off"}
    assert savings("sim-led-rec")["totals"]["potential_savings"]["energy_wh"] == pytest.approx(12.0)
    both = savings("sim-room-01")
    assert both["totals"]["appliances_switched_off_hypothetically"] == ["Fan", "LED"]
    assert both["totals"]["potential_savings"]["energy_wh"] == pytest.approx(57.0)
    # No valid recommendation: both left ON, the API's saving is 0 Wh.
    kept = savings("sim-unsure-01")
    assert kept["status"] == "baseline_only_no_valid_recommendation"
    assert kept["totals"]["potential_savings"]["energy_wh"] == 0
    assert all(a["potential_savings"] is None for a in kept["appliances"])
    # Stale or no telemetry: nothing simulated, no times, no totals.
    for device in ("sim-room-02", "sim-empty-01"):
        body = savings(device)
        assert body["status"] == "not_simulated"
        assert (body["start"], body["end"], body["totals"]) == (None, None, None)
        assert [n["appliance_name"] for n in body["not_simulated"]] == ["Fan", "LED"]
    # Other lengths, and the API default.
    lengths = api_fixtures["savings_lengths"]["sim-room-01"]
    assert lengths["15"]["body"]["duration_minutes"] == 15
    assert lengths["1440"]["body"]["totals"]["potential_savings"]["energy_wh"] == pytest.approx(57.0 * 24)
    assert both["duration_minutes"] == 60
    detail = api_fixtures["errors"]["422_simulation"]["body"]["detail"][0]
    assert detail["type"] == "simulation_not_possible"
    for body in (both, kept, savings("sim-room-02")):
        assert (body["savings_type"], body["automatic_control"], body["stored"]) == (
            "simulated_potential", False, False)


def test_fixtures_are_real_backend_responses(api_fixtures):
    devices = api_fixtures["devices"]["body"]
    assert [d["device_id"] for d in devices["items"]] == [
        "sim-empty-01", "sim-room-01", "sim-room-02"]
    fresh = api_fixtures["energy"]["sim-room-01"]
    assert fresh["summary"]["body"]["appliances"]["Fan"]["readings_in_period"] == 21
    assert fresh["recommendations"]["body"]["telemetry_status"] == "fresh"
    assert api_fixtures["energy"]["sim-room-02"]["recommendations"]["body"][
        "telemetry_status"] == "stale"
    empty = api_fixtures["energy"]["sim-empty-01"]["summary"]["body"]
    assert empty["appliances"]["Fan"]["readings_in_period"] == 0
    too_many = api_fixtures["errors"]["422_too_many"]["body"]["detail"][0]
    assert too_many["type"] == "too_many_readings"


# ---------------------------------------------------------------
# Static checks of app.js (no browser needed)
# ---------------------------------------------------------------

@pytest.fixture(scope="module")
def energy_js():
    source = (FRONTEND / "js" / "app.js").read_text(encoding="utf-8")
    start = source.index("// 10. ENERGY ANALYTICS")
    # Updated in Task 15F-H: section 11 is now the Occupancy view.
    return source[start:source.index("// 11. OCCUPANCY", start)]


def test_device_id_rule_matches_backend(energy_js):
    from backend.api.telemetry_schemas import DEVICE_ID_PATTERN
    assert f"const DEVICE_ID_PATTERN = /{DEVICE_ID_PATTERN}/;" in energy_js


def test_only_the_four_read_only_endpoints(energy_js):
    # Updated in Task 15F-G: a fifth read-only GET endpoint, the savings
    # simulation (the four earlier ones are unchanged).
    paths = sorted(set(re.findall(r'"(/api/[^"?]*)"', energy_js)))
    assert paths == ["/api/v1/devices", "/api/v1/energy/history",
                     "/api/v1/energy/recommendations",
                     "/api/v1/energy/savings-simulation", "/api/v1/energy/summary"]
    assert 'method: "GET"' in energy_js
    for forbidden in ("POST", "7d", "innerHTML", "setTimeout", "setInterval"):
        assert forbidden not in energy_js
    # Request parameters: no period override, so the default 24 hours.
    params = re.findall(r'\[\s*"/api/[^"]+",\s*(\{[^}]*\})', energy_js)
    assert params == ["{ device_id: deviceId, duration_minutes: minutes }",
                      "{ device_id: deviceId }",
                      "{ device_id: deviceId, bucket: ENERGY_HISTORY_BUCKET }",
                      "{ device_id: deviceId }"]
    assert '"/api/v1/devices", { limit: DEVICE_LIST_LIMIT }' in energy_js
    assert not re.search(r"(start_time|end_time)\s*:", energy_js)


def test_savings_request_sends_only_device_and_length(energy_js):
    """Task 15F-G: never a recommendation, power value, state, confidence
    or calculation from the browser; only the offered lengths, the API's
    default first."""
    from backend.api.savings_schemas import DEFAULT_DURATION_MINUTES
    from backend.services.savings_simulation import (
        MAX_DURATION_MINUTES, MIN_DURATION_MINUTES)
    assert energy_js.count('"/api/v1/energy/savings-simulation"') == 1
    assert ('["/api/v1/energy/savings-simulation", { device_id: deviceId, '
            'duration_minutes: minutes },') in energy_js
    assert f"const SAVINGS_DEFAULT_MINUTES = {DEFAULT_DURATION_MINUTES};" in energy_js
    lengths = re.search(r"const SAVINGS_DURATIONS = \[([^\]]*)\];", energy_js).group(1)
    lengths = [int(value) for value in lengths.split(",")]
    assert DEFAULT_DURATION_MINUTES in lengths
    assert all(MIN_DURATION_MINUTES <= value <= MAX_DURATION_MINUTES for value in lengths)
    # The definition, then every call: the [path, params, check] entries
    # above (twice) and the device list; nothing else is requested.
    calls = re.findall(r"fetchEnergyApi\(([^)]*)\)", energy_js)
    assert calls == ["path, params, signal", "path, params, signal",
                     '"/api/v1/devices", { limit: DEVICE_LIST_LIMIT }, signal',
                     "path, params, request.controller ? request.controller.signal : undefined"]


def test_recommendation_rules_are_not_evaluated_in_the_browser(energy_js):
    """Task 15F-G: the thresholds live in the backend only; the browser
    never compares a confidence or coverage with a threshold."""
    for threshold in ("0.8", "0.95", "400", "600"):
        assert not re.search(rf"[<>]=?\s*{re.escape(threshold)}\b", energy_js), threshold
    assert "required_unoccupied_probability <" not in energy_js
    assert "lowest_unoccupied_probability >" not in energy_js


def test_history_uses_hourly_buckets_over_default_24_hours(energy_js):
    assert 'const ENERGY_HISTORY_BUCKET = "1h";' in energy_js
    assert "{ device_id: deviceId, bucket: ENERGY_HISTORY_BUCKET }" in energy_js


def test_only_the_device_id_is_stored(energy_js):
    assert energy_js.count("localStorage.setItem(") == 1
    assert "localStorage.setItem(ENERGY_DEVICE_STORAGE_KEY, deviceId)" in energy_js
    assert "sessionStorage" not in energy_js and "document.cookie" not in energy_js


# ---------------------------------------------------------------
# Headless browser
# ---------------------------------------------------------------

def _find_browser():
    candidates = [os.environ.get("SMART_HOME_TEST_BROWSER")]
    for base in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"),
                 os.environ.get("LOCALAPPDATA")):
        if base:
            candidates.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
            candidates.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome", "msedge"):
        candidates.append(shutil.which(name))
    return next((c for c in candidates if c and os.path.isfile(c)), None)


class _HarnessServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, fixtures):
        super().__init__(("127.0.0.1", 0), _HarnessHandler)
        self.fixtures = json.dumps(fixtures).encode("utf-8")
        self.results = None
        self.received = threading.Event()


class _HarnessHandler(http.server.BaseHTTPRequestHandler):
    # Serves only the dashboard, the harness and the fixtures.
    TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}

    def log_message(self, *args):
        pass

    def _send(self, body, content_type, status=200):
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == APP_PAGE:
            page = (FRONTEND / "index.html").read_text(encoding="utf-8")
            assert page.count(APP_SCRIPT_TAG) == 1
            page = page.replace(APP_SCRIPT_TAG, STUB_SCRIPT_TAG + "\n    " + APP_SCRIPT_TAG)
            return self._send(page.encode("utf-8"), "text/html")
        if path == "/__fixtures.json":
            return self._send(self.server.fixtures, "application/json")
        for prefix, folder in (("/dashboard/frontend/", FRONTEND), ("/tests/frontend/", HARNESS_DIR)):
            if path.startswith(prefix):
                target = (folder / path[len(prefix):]).resolve()
                if folder.resolve() in target.parents and target.is_file():
                    content_type = self.TYPES.get(target.suffix, "application/octet-stream")
                    return self._send(target.read_bytes(), content_type)
        self._send(b"Not found", "text/plain", 404)

    def do_POST(self):
        if self.path != "/__results":
            return self._send(b"Not found", "text/plain", 404)
        length = int(self.headers.get("Content-Length", 0))
        self.server.results = json.loads(self.rfile.read(length).decode("utf-8"))
        self._send(b"{}", "application/json")
        self.server.received.set()


@pytest.fixture(scope="module")
def harness_results(api_fixtures):
    browser = _find_browser()
    if browser is None:
        pytest.skip("No Chrome or Edge found; set SMART_HOME_TEST_BROWSER to run these tests.")

    server = _HarnessServer(api_fixtures)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    profile = tempfile.mkdtemp(prefix="energy_harness_profile_")
    url = f"http://127.0.0.1:{server.server_address[1]}/tests/frontend/energy_harness.html"
    process = subprocess.Popen(
        [browser, "--headless=new", "--disable-gpu", "--no-first-run",
         "--no-default-browser-check", "--disable-extensions",
         "--disable-background-networking", "--disable-sync",
         f"--user-data-dir={profile}", url],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if not server.received.wait(RESULT_TIMEOUT_SECONDS):
            pytest.fail(f"The browser harness sent no results within {RESULT_TIMEOUT_SECONDS} s.")
        return server.results
    finally:
        process.terminate()
        try:
            process.wait(15)
        except subprocess.TimeoutExpired:
            process.kill()
        server.shutdown()
        server.server_close()
        shutil.rmtree(profile, ignore_errors=True)


def test_harness_ran_every_scenario(harness_results):
    reported = [scenario["name"] for scenario in harness_results["scenarios"]]
    assert reported == SCENARIOS


def test_harness_saw_no_script_errors(harness_results):
    assert harness_results["pageErrors"] == []


@pytest.mark.parametrize("name", SCENARIOS)
def test_energy_analytics_behaviour(harness_results, name):
    scenario = next((s for s in harness_results["scenarios"] if s["name"] == name), None)
    assert scenario is not None, f"scenario {name} did not run"
    assert scenario["checks"] > 0, f"scenario {name} checked nothing"
    assert scenario["failures"] == [], "\n".join(scenario["failures"])
