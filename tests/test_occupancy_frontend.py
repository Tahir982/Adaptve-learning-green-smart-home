"""Task 15F-H: the Occupancy view in a real browser (latest recorded
prediction, environmental conditions, occupancy history chart, device
selection and request handling).

The dashboard's own index.html and js/app.js run in a headless Chrome or
Edge, as in tests/test_energy_analytics_frontend.py (whose harness server
and browser launcher are reused). Only window.fetch is replaced
(tests/frontend/fetch_stub.js). Every response the fake backend returns is
a real response of this backend, produced here with FastAPI's TestClient
against a temporary database (never the development database): device
lists, occupancy and environment histories, and the real 403, 404, 422
and 503 error bodies. Malformed variants are made in the browser by
editing copies of those real responses.

The scenarios are in tests/frontend/occupancy_harness.js. If neither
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

OCCUPANCY_PATH = "/api/v1/history/occupancy"
ENVIRONMENT_PATH = "/api/v1/history/environment"
HISTORY_LIMIT = 1000     # what the dashboard requests (the backend's maximum)
ENVIRONMENT_LIMIT = 1

# Scenario names reported by occupancy_harness.js; every one must run.
SCENARIOS = [
    # Navigation and the Overview
    "occ_overview_sends_no_occupancy_requests",
    "occ_navigation_link_enabled",
    # Latest recorded prediction
    "occ_latest_occupied",
    "occ_latest_unoccupied",
    "occ_probability_formatting",
    "occ_missing_probability",
    "occ_missing_history",
    "occ_stale_latest",
    "occ_source_labels",
    "occ_malformed_responses",
    # Environmental conditions
    "env_complete_reading",
    "env_missing_fields",
    "env_null_values",
    "env_units_and_formatting",
    "env_missing_history",
    "env_stale_and_different_times",
    "env_invalid_values_rejected",
    # History chart
    "hist_multiple_records",
    "hist_mixed_states",
    "hist_probability_boundaries",
    "hist_sparse_records",
    "hist_gaps_never_unoccupied",
    "hist_repeated_timestamps",
    "hist_malformed_records",
    "hist_newest_1000_only",
    "hist_nothing_in_last_24_hours",
    "hist_device_isolation",
    "hist_accessibility",
    "hist_resize_redraws_without_requests",
    # Requests and state
    "req_exact_requests",
    "req_device_change_while_pending",
    "req_late_old_device_response_ignored",
    "req_history_fails_environment_succeeds",
    "req_environment_fails_history_succeeds",
    "req_failed_refresh_keeps_previous",
    "req_leaving_view_cancels",
    "req_no_polling",
    "req_no_duplicate_requests",
    "req_api_errors",
    "req_device_shared_with_energy",
    # Wording and layout
    "ui_no_live_or_hardware_claims",
    "ui_responsive_no_overflow",
]


# ---------------------------------------------------------------
# Real backend responses (temporary database)
# ---------------------------------------------------------------

ENV = {"temperature": 21.8, "humidity": 31.1, "light": 437.3, "co2": 1029.7}


def _store(db_path, device_id, name, moments, status_of, source="simulated",
           env=ENV, register=True, first_sequence=0, device_clock=False):
    """Store readings as telemetry would: a sensor reading and its
    occupancy prediction (threshold 0.6). status_of(index, moment) gives
    (status, P(occupied))."""
    with connect(db_path) as conn:
        if register:
            conn.execute("INSERT INTO devices (device_id, name, device_type) "
                         "VALUES (?, ?, ?)", (device_id, name,
                                              "esp32" if source == "esp32" else "simulator"))
        for index, moment in enumerate(moments):
            stamp = utc_timestamp(moment)
            clock = utc_timestamp(moment - timedelta(seconds=1)) if device_clock else None
            reading_id = conn.execute(
                "INSERT INTO sensor_readings (device_id, sequence, temperature, "
                "humidity, light, co2, device_timestamp, received_at, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (device_id, first_sequence + index, env["temperature"], env["humidity"],
                 env["light"], env["co2"], clock, stamp,
                 source(index) if callable(source) else source)).lastrowid
            status, probability = status_of(index, moment)
            conn.execute(
                "INSERT INTO occupancy_predictions (sensor_reading_id, "
                "predicted_status, occupancy_probability, threshold, "
                "model_name, created_at) VALUES (?, ?, ?, 0.6, 'test', ?)",
                (reading_id, status, probability, stamp))
        conn.commit()


def _every(now, seconds_apart, oldest_seconds_ago, newest_seconds_ago=2):
    count = int((oldest_seconds_ago - newest_seconds_ago) / seconds_apart)
    return [now - timedelta(seconds=oldest_seconds_ago - k * seconds_apart)
            for k in range(count + 1)]


def _occupancy(http, device_id):
    return {
        "occupancy": _response(http, OCCUPANCY_PATH,
                               {"device_id": device_id, "limit": HISTORY_LIMIT}),
        "environment": _response(http, ENVIRONMENT_PATH,
                                 {"device_id": device_id, "limit": ENVIRONMENT_LIMIT}),
    }


def _mixed_states(index, moment):
    # Blocks of 30 records: occupied, unoccupied, then the boundaries.
    block = index // 30
    if block % 3 == 0:
        return "Occupied", 0.86
    if block % 3 == 1:
        return "Unoccupied", 0.12
    return [("Unoccupied", 0.0), ("Occupied", 0.6), ("Occupied", 1.0)][index % 3]


DEVICES = ["occ-dup-time", "occ-empty", "occ-many", "occ-mixed", "occ-nulls",
           "occ-off", "occ-old-only", "occ-on", "occ-sparse", "occ-stale"]


@pytest.fixture(scope="module")
def api_fixtures(tmp_path_factory):
    folder = tmp_path_factory.mktemp("occupancy_frontend")
    db_path = folder / "occupancy_frontend.db"
    initialize_database(db_path)
    now = datetime.now(timezone.utc)

    occupied = lambda i, m: ("Occupied", 0.91)       # noqa: E731
    unoccupied = lambda i, m: ("Unoccupied", 0.07)   # noqa: E731
    # Fresh: every 20 s for an hour, up to 2 s before now.
    _store(db_path, "occ-on", "Office", _every(now, 20, 3600), occupied, device_clock=True)
    _store(db_path, "occ-off", "Store room", _every(now, 20, 3600), unoccupied)
    # Only readings three hours old.
    _store(db_path, "occ-stale", "Three hours old",
           _every(now, 20, 3 * 3600 + 1200, 3 * 3600), occupied)
    # Mixed states and the probability boundaries over two hours, with a
    # 10-minute gap; simulated, then readings labelled esp32.
    mixed = _every(now, 20, 2 * 3600, 45 * 60) + _every(now, 20, 35 * 60)
    _store(db_path, "occ-mixed", "Mixed day", mixed, _mixed_states,
           source=lambda i: "simulated" if i < len(mixed) // 2 else "esp32")
    # Dataset readings without temperature and light.
    _store(db_path, "occ-nulls", "Missing sensors", _every(now, 30, 900), unoccupied,
           source="dataset", env={"temperature": None, "humidity": 44.5,
                                  "light": None, "co2": 612.0})
    # Four readings hours apart and one 40 s ago.
    _store(db_path, "occ-sparse", "Sparse",
           [now - timedelta(hours=h) for h in (20, 14, 9, 4)] + [now - timedelta(seconds=40)],
           lambda i, m: ("Occupied", 0.75) if i % 2 else ("Unoccupied", 0.3))
    # Two readings at the same received time; the later one (higher id)
    # is Occupied, everything before it Unoccupied.
    same = now - timedelta(seconds=5)
    dup_times = _every(now, 20, 600, 25) + [same, same]
    _store(db_path, "occ-dup-time", "Same time", dup_times,
           lambda i, m: ("Occupied", 0.8) if i == len(dup_times) - 1 else ("Unoccupied", 0.2))
    # More readings than one page: the newest 1,000 of 1,200.
    _store(db_path, "occ-many", "Busy", _every(now, 2, 2400), occupied)
    # Readings only 30 hours old: nothing in the chart's 24 hours.
    _store(db_path, "occ-old-only", "Old only",
           _every(now, 60, 30 * 3600 + 1200, 30 * 3600), unoccupied)
    with connect(db_path) as conn:
        conn.execute("INSERT INTO devices (device_id, name, device_type) "
                     "VALUES ('occ-empty', 'No readings', 'simulator')")
        conn.commit()

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(backend, "settings", dataclasses.replace(
            backend.settings, db_path=db_path))
        http = _client()
        fixtures = {
            "devices": _response(http, "/api/v1/devices", {"limit": 1000}),
            "history": {device: _occupancy(http, device) for device in DEVICES},
            # Energy responses for the shared-device scenario.
            "energy": {device: _energy(http, device) for device in ("occ-on", "occ-off")},
            "errors": {},
        }
        errors = fixtures["errors"]
        for name, path in (("occupancy", OCCUPANCY_PATH), ("environment", ENVIRONMENT_PATH)):
            params = {"device_id": "occ-on", "limit": 1}
            errors[f"{name}_403"] = _response(_client("192.168.1.20"), path, params, 403)
            errors[f"{name}_404"] = _response(http, path, {"device_id": "no-such-device", "limit": 1}, 404)
            errors[f"{name}_422"] = _response(http, path, {"device_id": "bad id!", "limit": 1}, 422)
        patch.setattr(backend, "settings", dataclasses.replace(
            backend.settings, db_path=folder / "missing" / "absent.db"))
        for name, path in (("occupancy", OCCUPANCY_PATH), ("environment", ENVIRONMENT_PATH)):
            errors[f"{name}_503"] = _response(http, path, {"device_id": "occ-on", "limit": 1}, 503)
    return fixtures


def _body(api_fixtures, device, name):
    return api_fixtures["history"][device][name]["body"]


def _age(body, item):
    end = datetime.fromisoformat(body["filters"]["end_time"].replace("Z", "+00:00"))
    received = datetime.fromisoformat(item["received_at"].replace("Z", "+00:00"))
    return (end - received).total_seconds()


def test_fixtures_are_real_backend_responses(api_fixtures):
    devices = [item["device_id"] for item in api_fixtures["devices"]["body"]["items"]]
    assert devices == DEVICES
    on = _body(api_fixtures, "occ-on", "occupancy")
    assert on["device_id"] == "occ-on" and on["filters"]["start_time"] is None
    assert on["pagination"]["limit"] == HISTORY_LIMIT and on["pagination"]["has_more"] is False
    latest = on["items"][0]
    assert (latest["status"], latest["probability"], latest["threshold"]) == ("Occupied", 0.91, 0.6)
    assert _age(on, latest) <= 60                                  # recent
    times = [item["received_at"] for item in on["items"]]
    assert times == sorted(times, reverse=True)                    # newest first
    env = _body(api_fixtures, "occ-on", "environment")
    assert len(env["items"]) == 1 and env["items"][0]["temperature"] == 21.8
    assert env["items"][0]["device_timestamp"] is not None
    assert _body(api_fixtures, "occ-off", "occupancy")["items"][0]["status"] == "Unoccupied"


def test_fixtures_cover_the_cases(api_fixtures):
    stale = _body(api_fixtures, "occ-stale", "occupancy")
    assert _age(stale, stale["items"][0]) > 3 * 3600 - 60
    empty = _body(api_fixtures, "occ-empty", "occupancy")
    assert empty["items"] == [] and empty["pagination"]["total"] == 0
    assert _body(api_fixtures, "occ-empty", "environment")["items"] == []
    nulls = _body(api_fixtures, "occ-nulls", "environment")["items"][0]
    assert (nulls["temperature"], nulls["light"], nulls["source"]) == (None, None, "dataset")
    mixed = _body(api_fixtures, "occ-mixed", "occupancy")["items"]
    assert {item["source"] for item in mixed} == {"simulated", "esp32"}
    assert {item["status"] for item in mixed} == {"Occupied", "Unoccupied"}
    assert {0.0, 0.6, 1.0} <= {item["probability"] for item in mixed}
    boundary = next(item for item in mixed if item["probability"] == 0.6)
    assert boundary["status"] == "Occupied"                        # p >= threshold
    many = _body(api_fixtures, "occ-many", "occupancy")
    assert many["pagination"]["has_more"] is True and len(many["items"]) == 1000
    assert many["pagination"]["total"] == 1200
    dup = _body(api_fixtures, "occ-dup-time", "occupancy")["items"]
    assert dup[0]["received_at"] == dup[1]["received_at"]
    assert (dup[0]["status"], dup[1]["status"]) == ("Occupied", "Unoccupied")
    assert dup[0]["reading_id"] > dup[1]["reading_id"]
    old = _body(api_fixtures, "occ-old-only", "occupancy")
    assert old["items"] and _age(old, old["items"][0]) > 24 * 3600
    errors = api_fixtures["errors"]
    assert errors["occupancy_404"]["body"]["detail"] == "Device not found."
    assert errors["environment_503"]["body"]["detail"] == "Database unavailable."
    assert errors["occupancy_403"]["status"] == 403
    assert errors["occupancy_422"]["body"]["detail"][0]["loc"] == ["query", "device_id"]


# ---------------------------------------------------------------
# Static checks of app.js (no browser needed)
# ---------------------------------------------------------------

@pytest.fixture(scope="module")
def occupancy_js():
    source = (FRONTEND / "js" / "app.js").read_text(encoding="utf-8")
    start = source.index("// 11. OCCUPANCY")
    return source[start:source.index("// 12. APPLIANCES", start)]  # Updated in Task 15F-I


def test_only_read_only_history_endpoints(occupancy_js):
    paths = sorted(set(re.findall(r'"(/api/[^"?]*)"', occupancy_js)))
    assert paths == ["/api/v1/devices", "/api/v1/history/environment",
                     "/api/v1/history/occupancy"]
    for forbidden in ("POST", "PUT", "DELETE", "innerHTML", "setTimeout", "setInterval",
                      "localStorage", "sessionStorage", "document.cookie",
                      "start_time:", "end_time:", "offset:"):
        assert forbidden not in occupancy_js, forbidden
    params = re.findall(r'\[\s*"/api/[^"]+",\s*(\{[^}]*\})', occupancy_js)
    assert params == ["{ device_id: deviceId, limit: OCCUPANCY_HISTORY_LIMIT }",
                      "{ device_id: deviceId, limit: ENVIRONMENT_LIMIT }"]
    calls = re.findall(r"fetchEnergyApi\(([^)]*)\)", occupancy_js)
    assert calls == ["path, params, signal",
                     '"/api/v1/devices", { limit: DEVICE_LIST_LIMIT }, signal']


def test_page_sizes_are_within_the_backend_limits(occupancy_js):
    from backend.api.history_schemas import MAX_LIMIT
    assert f"const OCCUPANCY_HISTORY_LIMIT = {MAX_LIMIT};" in occupancy_js
    assert "const ENVIRONMENT_LIMIT = 1;" in occupancy_js


def test_no_threshold_or_model_logic_in_the_browser(occupancy_js):
    # The status, probability and threshold come from each record; the
    # model's 0.60 threshold is never written into the browser code.
    assert not re.search(r"\b0?\.6(0)?\b", occupancy_js)
    assert "humidity_ratio" not in occupancy_js
    assert "/api/occupancy" not in occupancy_js   # the model endpoint is not called


def test_one_shared_device_selector():
    # The Occupancy view reuses the Energy Analytics Device field
    # (moved between the two toolbars by app.js); it has none of its own.
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    assert len(re.findall(r"<select\b[^>]*\bid=\"analyticsDevice\"", html)) == 1
    assert "occupancyDevice" not in html
    view = html[html.index('id="occupancyView"'):html.index("END OCCUPANCY VIEW")]
    assert "<select" not in view


def test_humidity_ratio_is_not_in_the_environment_history():
    # The page says the humidity ratio is not shown because the history API
    # does not return it; that must stay true of the real schema and SQL.
    from backend.api.history_schemas import EnvironmentItem
    from backend.services import history_service
    assert not any("ratio" in name.lower() for name in EnvironmentItem.model_fields)
    assert "ratio" not in history_service.ENVIRONMENT_PAGE_SQL.lower()
    html = re.sub(r"\s+", " ", (FRONTEND / "index.html").read_text(encoding="utf-8"))
    assert ("humidity ratio given to the model is calculated by the backend when a "
            "reading arrives and is not stored, so it is not shown here.") in html


def test_recent_rule_matches_the_backend_gap(occupancy_js):
    from backend.services.energy_calculation import DEFAULT_MAX_GAP_SECONDS
    assert f"const OCCUPANCY_RECENT_SECONDS = {int(DEFAULT_MAX_GAP_SECONDS)};" in occupancy_js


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
    profile = tempfile.mkdtemp(prefix="occupancy_harness_profile_")
    url = f"http://127.0.0.1:{server.server_address[1]}/tests/frontend/occupancy_harness.html"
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
def test_occupancy_behaviour(harness_results, name):
    scenario = next((s for s in harness_results["scenarios"] if s["name"] == name), None)
    assert scenario is not None, f"scenario {name} did not run"
    assert scenario["checks"] > 0, f"scenario {name} checked nothing"
    assert scenario["failures"] == [], "\n".join(scenario["failures"])
