"""Task 15F-I: the Appliances view in a real browser (latest recorded Fan
and LED readings, their 24-hour energy, the state and power history
charts, the shared device selection and request handling).

The dashboard's own index.html and js/app.js run in a headless Chrome or
Edge, as in tests/test_energy_analytics_frontend.py (whose harness server
and browser launcher are reused). Only window.fetch is replaced
(tests/frontend/fetch_stub.js). Every response the fake backend returns is
a real response of this backend, produced here with FastAPI's TestClient
against a temporary database (never the development database): device
lists, appliance histories, energy summaries and the real 403, 404, 422
and 503 error bodies. Malformed variants (for example a reading without a
power value, which the database itself cannot hold) are made in the
browser by editing copies of those real responses.

The scenarios are in tests/frontend/appliances_harness.js. If neither
Chrome nor Edge is installed, the browser tests are skipped.
"""

import dataclasses
import re
import shutil
import subprocess
import tempfile
import threading
from datetime import datetime, timedelta, timezone

import pytest

from backend import main as backend
from backend.database import connect, initialize_database, utc_timestamp
from tests.test_energy_analytics_frontend import (
    FRONTEND, RESULT_TIMEOUT_SECONDS, _client, _energy, _find_browser,
    _HarnessServer, _response)

APPLIANCE_PATH = "/api/v1/history/appliances"
SUMMARY_PATH = "/api/v1/energy/summary"
OCCUPANCY_PATH = "/api/v1/history/occupancy"
ENVIRONMENT_PATH = "/api/v1/history/environment"
HISTORY_LIMIT = 1000     # what the dashboard requests (the backend's maximum)

# Scenario names reported by appliances_harness.js; every one must run.
SCENARIOS = [
    # Navigation
    "ap_navigation_link_enabled",
    "ap_overview_sends_no_appliance_requests",
    # Latest recorded readings
    "ov_both_on",
    "ov_both_off_zero_power",
    "ov_fan_on_led_off",
    "ov_fan_off_led_on",
    "ov_off_with_power_and_on_with_zero",
    "ov_missing_power",
    "ov_missing_state",
    "ov_null_values",
    "ov_stale_readings",
    "ov_source_labels",
    "ov_energy_line",
    "ov_malformed_responses",
    # History charts
    "hist_multiple_readings",
    "hist_transitions_and_changing_power",
    "hist_zero_power_differs_from_missing",
    "hist_gaps_never_off",
    "hist_duplicate_timestamps",
    "hist_sparse_readings",
    "hist_empty_histories",
    "hist_mixed_sources",
    "hist_newest_1000_only",
    "hist_no_interpolation",
    "hist_shared_time_axis",
    "hist_nothing_in_last_24_hours",
    "hist_accessibility",
    "hist_resize_redraws_without_requests",
    # Requests and state
    "req_exact_requests",
    "req_shared_device_selection",
    "req_device_change_while_pending",
    "req_late_old_device_response_ignored",
    "req_leaving_view_cancels",
    "req_one_appliance_fails",
    "req_energy_fails_alone",
    "req_failed_refresh_keeps_previous",
    "req_api_errors",
    "req_no_polling",
    "req_no_duplicate_requests",
    # Wording and layout
    "ui_no_live_or_hardware_claims",
    "ui_responsive_no_overflow",
]

ENV = (21.8, 27.0, 455.0, 950.0)


def _store(db_path, device_id, name, moments, appliances_of, source="simulated",
           register=True):
    """Store readings as telemetry would: a sensor reading, its occupancy
    prediction and its Fan and LED rows. appliances_of(index) gives
    {"Fan": (state, power) or None, "LED": ...}; None stores no row."""
    with connect(db_path) as conn:
        if register:
            conn.execute("INSERT INTO devices (device_id, name, device_type) VALUES (?, ?, ?)",
                         (device_id, name, "esp32" if source == "esp32" else "simulator"))
        for index, moment in enumerate(moments):
            stamp = utc_timestamp(moment)
            reading_source = source(index) if callable(source) else source
            reading_id = conn.execute(
                "INSERT INTO sensor_readings (device_id, sequence, temperature, humidity, "
                "light, co2, received_at, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (device_id, index, *ENV, stamp, reading_source)).lastrowid
            conn.execute(
                "INSERT INTO occupancy_predictions (sensor_reading_id, predicted_status, "
                "occupancy_probability, threshold, model_name, created_at) "
                "VALUES (?, 'Occupied', 0.9, 0.6, 'test', ?)", (reading_id, stamp))
            for appliance, value in appliances_of(index).items():
                if value is None:
                    continue
                state, power = value
                conn.execute(
                    "INSERT INTO appliance_readings (sensor_reading_id, appliance_name, state, "
                    "power_w, received_at) VALUES (?, ?, ?, ?, ?)",
                    (reading_id, appliance, 1 if state == "ON" else 0, power, stamp))
        conn.commit()


def _every(now, seconds_apart, oldest_seconds_ago, newest_seconds_ago=2):
    count = int((oldest_seconds_ago - newest_seconds_ago) / seconds_apart)
    return [now - timedelta(seconds=oldest_seconds_ago - k * seconds_apart)
            for k in range(count + 1)]


def _both(fan, led):
    return lambda i: {"Fan": fan(i) if callable(fan) else fan,
                      "LED": led(i) if callable(led) else led}


def _transitions(index):
    # Fan: blocks of 15 readings, ON with changing power, then OFF at 0 W.
    # LED: blocks of 10, OFF then ON.
    fan = ("ON", 44.0 + (index % 4)) if (index // 15) % 2 == 0 else ("OFF", 0.0)
    led = ("OFF", 0.0) if (index // 10) % 2 == 0 else ("ON", 12.0)
    return {"Fan": fan, "LED": led}


DEVICES = ["ap-dup-time", "ap-empty", "ap-fan-on", "ap-fan-only", "ap-led-on",
           "ap-many", "ap-off", "ap-off-power", "ap-old-only", "ap-on",
           "ap-sparse", "ap-stale", "ap-transitions"]


def _histories(http, device_id):
    return {
        name: _response(http, APPLIANCE_PATH, {"device_id": device_id, "appliance_name": name,
                                               "limit": HISTORY_LIMIT})
        for name in ("Fan", "LED")
    } | {"summary": _response(http, SUMMARY_PATH, {"device_id": device_id})}


@pytest.fixture(scope="module")
def api_fixtures(tmp_path_factory):
    folder = tmp_path_factory.mktemp("appliances_frontend")
    db_path = folder / "appliances_frontend.db"
    initialize_database(db_path)
    now = datetime.now(timezone.utc)
    hour = _every(now, 20, 3600)

    _store(db_path, "ap-on", "Both on", hour,
           _both(lambda i: ("ON", 45.0 + (i % 3) * 0.5), lambda i: ("ON", 12.0 + (i % 2) * 0.2)))
    _store(db_path, "ap-off", "Both off", hour, _both(("OFF", 0.0), ("OFF", 0.0)))
    _store(db_path, "ap-fan-on", "Fan on, LED off", hour, _both(("ON", 45.2), ("OFF", 0.0)))
    _store(db_path, "ap-led-on", "Fan off, LED on", hour, _both(("OFF", 0.0), ("ON", 12.1)))
    # The latest Fan reading is OFF with power; the latest LED reading ON at 0 W.
    _store(db_path, "ap-off-power", "Odd readings", _every(now, 20, 600),
           _both(("OFF", 3.2), ("ON", 0.0)))
    # Three hours old.
    _store(db_path, "ap-stale", "Three hours old", _every(now, 20, 3 * 3600 + 1200, 3 * 3600),
           _both(("ON", 45.0), ("ON", 12.0)))
    # Transitions over two hours with a 10-minute gap; simulated, then esp32.
    mixed = _every(now, 20, 2 * 3600, 45 * 60) + _every(now, 20, 35 * 60)
    _store(db_path, "ap-transitions", "Transitions", mixed, _transitions,
           source=lambda i: "simulated" if i < len(mixed) // 2 else "esp32")
    # Four readings hours apart and one 40 s ago.
    _store(db_path, "ap-sparse", "Sparse",
           [now - timedelta(hours=h) for h in (20, 14, 9, 4)] + [now - timedelta(seconds=40)],
           lambda i: {"Fan": ("ON", 45.0) if i % 2 else ("OFF", 0.0),
                      "LED": ("OFF", 0.0) if i % 2 else ("ON", 12.0)})
    # Two readings at the same received time; the later one (higher id) is ON.
    same = now - timedelta(seconds=5)
    dup_times = _every(now, 20, 600, 25) + [same, same]
    last = len(dup_times) - 1
    _store(db_path, "ap-dup-time", "Same time", dup_times,
           lambda i: {"Fan": ("ON", 45.0) if i == last else ("OFF", 0.0),
                      "LED": ("ON", 12.0) if i == last else ("OFF", 0.0)})
    # More readings than one page: the newest 1,000 of 1,200 of each.
    _store(db_path, "ap-many", "Busy", _every(now, 2, 2400), _both(("ON", 45.0), ("ON", 12.0)))
    # Fan rows only: the LED has no history.
    _store(db_path, "ap-fan-only", "Fan only", _every(now, 30, 900), _both(("ON", 45.0), None))
    # Only 30 hours old: nothing in the charts' 24 hours.
    _store(db_path, "ap-old-only", "Old only", _every(now, 60, 30 * 3600 + 1200, 30 * 3600),
           _both(("OFF", 0.0), ("ON", 12.0)))
    with connect(db_path) as conn:
        conn.execute("INSERT INTO devices (device_id, name, device_type) "
                     "VALUES ('ap-empty', 'No readings', 'simulator')")
        conn.commit()

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(backend, "settings", dataclasses.replace(backend.settings, db_path=db_path))
        http = _client()
        fixtures = {
            "devices": _response(http, "/api/v1/devices", {"limit": 1000}),
            "history": {device: _histories(http, device) for device in DEVICES},
            # Other views' responses for the shared-device scenario.
            "energy": {device: _energy(http, device) for device in ("ap-on", "ap-off")},
            "occupancy": {device: {
                "occupancy": _response(http, OCCUPANCY_PATH, {"device_id": device, "limit": 1000}),
                "environment": _response(http, ENVIRONMENT_PATH, {"device_id": device, "limit": 1}),
            } for device in ("ap-on", "ap-off")},
            "errors": {},
        }
        errors = fixtures["errors"]
        params = {"device_id": "ap-on", "appliance_name": "Fan", "limit": 1}
        errors["appliances_403"] = _response(_client("192.168.1.20"), APPLIANCE_PATH, params, 403)
        errors["appliances_404"] = _response(http, APPLIANCE_PATH, {**params, "device_id": "no-such-device"}, 404)
        errors["appliances_422"] = _response(http, APPLIANCE_PATH, {**params, "device_id": "bad id!"}, 422)
        errors["summary_403"] = _response(_client("192.168.1.20"), SUMMARY_PATH, {"device_id": "ap-on"}, 403)
        errors["summary_404"] = _response(http, SUMMARY_PATH, {"device_id": "no-such-device"}, 404)
        errors["summary_422"] = _response(http, SUMMARY_PATH, {"device_id": "bad id!"}, 422)
        patch.setattr(backend, "settings", dataclasses.replace(
            backend.settings, db_path=folder / "missing" / "absent.db"))
        errors["appliances_503"] = _response(http, APPLIANCE_PATH, params, 503)
        errors["summary_503"] = _response(http, SUMMARY_PATH, {"device_id": "ap-on"}, 503)
    return fixtures


def _body(api_fixtures, device, name):
    return api_fixtures["history"][device][name]["body"]


def test_fixtures_are_real_backend_responses(api_fixtures):
    devices = [item["device_id"] for item in api_fixtures["devices"]["body"]["items"]]
    assert devices == DEVICES
    fan = _body(api_fixtures, "ap-on", "Fan")
    assert fan["device_id"] == "ap-on" and fan["filters"]["appliance_name"] == "Fan"
    assert fan["filters"]["start_time"] is None
    assert fan["pagination"]["limit"] == HISTORY_LIMIT and fan["pagination"]["has_more"] is False
    latest = fan["items"][0]
    assert set(latest) == {"appliance_reading_id", "reading_id", "sequence", "received_at",
                           "source", "appliance_name", "state", "power_w"}
    assert (latest["appliance_name"], latest["state"], latest["source"]) == ("Fan", "ON", "simulated")
    times = [item["received_at"] for item in fan["items"]]
    assert times == sorted(times, reverse=True)                   # newest first
    assert all(item["appliance_name"] == "LED" for item in _body(api_fixtures, "ap-on", "LED")["items"])
    summary = _body(api_fixtures, "ap-on", "summary")
    assert summary["appliances"]["Fan"]["energy_wh"] > 0
    assert summary["appliances"]["Fan"]["source_label"] == "simulated"


def test_fixtures_cover_the_cases(api_fixtures):
    odd = _body(api_fixtures, "ap-off-power", "Fan")["items"][0]
    assert (odd["state"], odd["power_w"]) == ("OFF", 3.2)
    on_zero = _body(api_fixtures, "ap-off-power", "LED")["items"][0]
    assert (on_zero["state"], on_zero["power_w"]) == ("ON", 0.0)
    off = _body(api_fixtures, "ap-off", "Fan")["items"][0]
    assert (off["state"], off["power_w"]) == ("OFF", 0.0)
    mixed = _body(api_fixtures, "ap-transitions", "Fan")["items"]
    assert {item["source"] for item in mixed} == {"simulated", "esp32"}
    assert {item["state"] for item in mixed} == {"ON", "OFF"}
    dup = _body(api_fixtures, "ap-dup-time", "Fan")["items"]
    assert dup[0]["received_at"] == dup[1]["received_at"]
    assert (dup[0]["state"], dup[1]["state"]) == ("ON", "OFF")
    assert dup[0]["reading_id"] > dup[1]["reading_id"]
    many = _body(api_fixtures, "ap-many", "LED")
    assert many["pagination"]["has_more"] is True and len(many["items"]) == 1000
    assert many["pagination"]["total"] == 1200
    assert _body(api_fixtures, "ap-fan-only", "LED")["items"] == []
    assert _body(api_fixtures, "ap-empty", "Fan")["pagination"]["total"] == 0
    errors = api_fixtures["errors"]
    assert errors["appliances_404"]["body"]["detail"] == "Device not found."
    assert errors["appliances_503"]["body"]["detail"] == "Database unavailable."
    assert errors["appliances_422"]["body"]["detail"][0]["loc"] == ["query", "device_id"]


# ---------------------------------------------------------------
# Static checks of app.js and index.html (no browser needed)
# ---------------------------------------------------------------

@pytest.fixture(scope="module")
def appliances_js():
    source = (FRONTEND / "js" / "app.js").read_text(encoding="utf-8")
    start = source.index("// 12. APPLIANCES")
    return source[start:source.index("// 13. ANOMALY ALERTS", start)]  # Updated in Task 15F-J


def test_only_read_only_endpoints(appliances_js):
    paths = sorted(set(re.findall(r'"(/api/[^"?]*)"', appliances_js)))
    assert paths == ["/api/v1/devices", "/api/v1/energy/summary", "/api/v1/history/appliances"]
    for forbidden in ("POST", "PUT", "DELETE", "innerHTML", "setTimeout", "setInterval",
                      "localStorage", "sessionStorage", "document.cookie", "analyticsDevice",
                      "start_time:", "end_time:", "offset:", "/api/v1/alerts",
                      "/api/v1/history/anomalies", "/api/anomaly"):
        assert forbidden not in appliances_js, forbidden
    params = re.findall(r'\[\s*"/api/[^"]+",\s*(\{[^}]*\})', appliances_js)
    assert params == [
        '{ device_id: deviceId, appliance_name: "Fan", limit: APPLIANCE_HISTORY_LIMIT }',
        '{ device_id: deviceId, appliance_name: "LED", limit: APPLIANCE_HISTORY_LIMIT }',
        "{ device_id: deviceId }",
    ]


def test_page_size_and_recent_rule_follow_the_backend(appliances_js):
    from backend.api.history_schemas import MAX_LIMIT
    assert f"const APPLIANCE_HISTORY_LIMIT = {MAX_LIMIT};" in appliances_js
    # The 60 s rule is section 11's, which test_occupancy_frontend ties to
    # energy_calculation.DEFAULT_MAX_GAP_SECONDS.
    assert "const APPLIANCE_RECENT_SECONDS = OCCUPANCY_RECENT_SECONDS;" in appliances_js
    assert "const APPLIANCE_HOLD_MS = OCCUPANCY_HOLD_MS;" in appliances_js


def test_no_top_level_name_is_declared_twice():
    # app.js is a classic script: a second top-level function with the same
    # name silently replaces the first (found while writing this view, when
    # an Appliances helper replaced Energy Analytics' describeSource).
    source = (FRONTEND / "js" / "app.js").read_text(encoding="utf-8")
    names = re.findall(r"^(?:async\s+)?function\s+(\w+)|^(?:const|let|var|class)\s+(\w+)", source, re.M)
    names = [a or b for a, b in names]
    assert sorted({n for n in names if names.count(n) > 1}) == []


def test_one_shared_device_selector():
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    assert len(re.findall(r"<select\b[^>]*\bid=\"analyticsDevice\"", html)) == 1
    view = html[html.index('id="appliancesView"'):html.index("END APPLIANCES VIEW")]
    assert "<select" not in view
    assert 'id="appliancesToolbar"' in view


def test_view_has_no_control_or_anomaly_features():
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    view = html[html.index('id="appliancesView"'):html.index("END APPLIANCES VIEW")]
    assert view.count("<button") == 1 and 'id="appliancesRefresh"' in view
    assert not re.search(r"(?i)switch (it |them )?(on|off)|turn (on|off)|toggle|anomaly (score|detected|alert)", view)


# ---------------------------------------------------------------
# Headless browser
# ---------------------------------------------------------------

@pytest.fixture(scope="module")
def harness_results(api_fixtures):
    browser = _find_browser()
    if browser is None:
        pytest.skip("No Chrome or Edge found; set SMART_HOME_TEST_BROWSER to run these tests.")

    server = _HarnessServer(api_fixtures)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    profile = tempfile.mkdtemp(prefix="appliances_harness_profile_")
    url = f"http://127.0.0.1:{server.server_address[1]}/tests/frontend/appliances_harness.html"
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
def test_appliances_behaviour(harness_results, name):
    scenario = next((s for s in harness_results["scenarios"] if s["name"] == name), None)
    assert scenario is not None, f"scenario {name} did not run"
    assert scenario["checks"] > 0, f"scenario {name} checked nothing"
    assert scenario["failures"] == [], "\n".join(scenario["failures"])
