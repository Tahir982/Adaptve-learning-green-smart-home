"""Task 15F-D: Energy Analytics device selection and requests, tested in
a real browser.

The dashboard's own index.html and js/app.js run in a headless Chrome or
Edge. Only window.fetch is replaced (tests/frontend/fetch_stub.js), so
the dashboard never reaches a backend. Every response the stub returns
is a real response of this backend, produced here with FastAPI's
TestClient against a temporary database (never the development
database): device lists, summaries, histories, recommendations, and the
real 403, 404, 422 and 503 error bodies.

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
from backend.services import energy_monitoring_service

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
]


# ---------------------------------------------------------------
# Real backend responses (temporary database)
# ---------------------------------------------------------------

def _store_readings(db_path, device_id, name, moments):
    with connect(db_path) as conn:
        conn.execute("INSERT INTO devices (device_id, name, device_type) "
                     "VALUES (?, ?, 'simulator')", (device_id, name))
        for sequence, moment in enumerate(moments):
            stamp = utc_timestamp(moment)
            reading_id = conn.execute(
                "INSERT INTO sensor_readings (device_id, sequence, "
                "temperature, humidity, light, co2, received_at, source) "
                "VALUES (?, ?, 21.8, 27.0, 455.0, 450.0, ?, 'simulated')",
                (device_id, sequence, stamp)).lastrowid
            conn.execute(
                "INSERT INTO occupancy_predictions (sensor_reading_id, "
                "predicted_status, occupancy_probability, threshold, "
                "model_name, created_at) VALUES (?, 'Unoccupied', 0.02, 0.6, "
                "'test', ?)", (reading_id, stamp))
            for appliance, power in (("Fan", 45.0), ("LED", 12.0)):
                conn.execute(
                    "INSERT INTO appliance_readings (sensor_reading_id, "
                    "appliance_name, state, power_w, received_at) "
                    "VALUES (?, ?, 1, ?, ?)",
                    (reading_id, appliance, power, stamp))
        conn.commit()


def _client(host="127.0.0.1"):
    return TestClient(backend.app, raise_server_exceptions=False,
                      client=(host, 50000))


def _response(http, path, params, status=200):
    response = http.get(path, params=params)
    assert response.status_code == status, (path, params, response.text)
    return {"status": response.status_code, "body": response.json()}


def _energy(http, device_id):
    return {
        "summary": _response(http, "/api/v1/energy/summary",
                             {"device_id": device_id}),
        "history": _response(http, "/api/v1/energy/history",
                             {"device_id": device_id, "bucket": "1h"}),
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
        http = _client()
        fixtures = {
            "devices": _response(http, "/api/v1/devices", {"limit": 1000}),
            "energy": {device: _energy(http, device) for device in
                       ("sim-room-01", "sim-room-02", "sim-empty-01")},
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
    return source[start:source.index("// 11. INITIALIZE APPLICATION", start)]


def test_device_id_rule_matches_backend(energy_js):
    from backend.api.telemetry_schemas import DEVICE_ID_PATTERN
    assert f"const DEVICE_ID_PATTERN = /{DEVICE_ID_PATTERN}/;" in energy_js


def test_only_the_four_read_only_endpoints(energy_js):
    paths = sorted(set(re.findall(r'"(/api/[^"?]*)"', energy_js)))
    assert paths == ["/api/v1/devices", "/api/v1/energy/history",
                     "/api/v1/energy/recommendations", "/api/v1/energy/summary"]
    assert 'method: "GET"' in energy_js
    for forbidden in ("POST", "savings-simulation", "7d", "innerHTML",
                      "setTimeout", "setInterval"):
        assert forbidden not in energy_js
    # Request parameters: no period override, so the default 24 hours.
    params = re.findall(r'\[\s*"/api/[^"]+",\s*(\{[^}]*\})', energy_js)
    assert params == ["{ device_id: deviceId }",
                      "{ device_id: deviceId, bucket: ENERGY_HISTORY_BUCKET }",
                      "{ device_id: deviceId }"]
    assert '"/api/v1/devices", { limit: DEVICE_LIST_LIMIT }' in energy_js
    assert not re.search(r"(start_time|end_time)\s*:", energy_js)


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
