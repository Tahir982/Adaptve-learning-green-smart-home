"""Task 15F-K: the dashboard's modules working together in a real browser.

The other browser tests check one module each against recorded responses.
This one runs the whole dashboard (index.html and js/app.js) in a headless
Chrome or Edge against a real backend: every API request the dashboard
makes is forwarded, unchanged, to this backend (FastAPI's TestClient) on a
temporary database filled by the real simulator through the real
telemetry endpoint (never the development database). The harness only
adds what a running backend cannot do on demand: being stopped
(a network error), holding a response back (slow network, late answers),
and a few failures (the real 503 bodies recorded below with the database
missing, real 404 and 422 answers of the backend to a changed query, and
edited copies of real answers for malformed data).

Scenarios (tests/frontend/integration_harness.js) cover navigation and
module lifecycle, the shared device selection, API failures and recovery,
data consistency across modules and the layout at 1440, 768 and 375 px.
If neither Chrome nor Edge is installed, the browser tests are skipped.
"""

import dataclasses
import shutil
import subprocess
import tempfile
import threading

import pytest

from backend import main as backend
from backend.database import connect, initialize_database
from simulator import main as sim_main
from tests.test_energy_analytics_frontend import (
    RESULT_TIMEOUT_SECONDS, _client, _find_browser, _HarnessHandler, _HarnessServer)

SIMULATOR_KEY = "test-simulator-key-for-integration-01"
ORIGIN = "http://127.0.0.1:5500"     # the backend's default dashboard origin
API_PREFIX = "/__api"                 # the harness server forwards these to the backend

# Simulator scenarios stored per device (A occupied, B unoccupied,
# C Fan high, D LED high, E shutdown).
SEEDED = {"int-room": ["A", "C", "D"], "int-quiet": ["B", "E"], "int-calm": ["A"]}
UNSEEDED = "int-new"                  # registered, no readings yet
DEVICES = sorted([*SEEDED, UNSEEDED])

# Every read-only endpoint the dashboard's modules use.
MODULE_PATHS = [
    "/api/v1/devices",
    "/api/v1/energy/summary",
    "/api/v1/energy/history",
    "/api/v1/energy/recommendations",
    "/api/v1/energy/savings-simulation",
    "/api/v1/history/occupancy",
    "/api/v1/history/environment",
    "/api/v1/history/appliances",
    "/api/v1/alerts",
]

# Scenario names reported by integration_harness.js; every one must run.
SCENARIOS = [
    # Navigation and module lifecycle
    "nav_active_state_and_title_for_every_module",
    "nav_requests_only_for_the_shown_module",
    "nav_return_loads_nothing_again",
    "nav_no_duplicate_listeners_after_many_visits",
    "nav_leaving_during_load_ignores_late_answers",
    # Shared device selection
    "device_change_from_every_module",
    "device_rapid_switching_in_every_module",
    "device_old_answer_cannot_overwrite_new_device",
    "device_removed_while_another_module_failed",
    "device_switch_while_alert_ack_pending",
    # API and asynchronous behaviour
    "api_backend_down_then_recovery_every_module",
    "api_page_opened_with_backend_down",
    "api_error_statuses_every_module",
    "api_partial_failures_stay_in_their_module",
    "api_malformed_answers_every_module",
    "api_rapid_refresh_every_module",
    # Data consistency
    "data_same_device_in_every_request",
    "data_energy_summary_and_history_agree",
    "data_fan_and_led_not_mixed",
    "data_missing_values_are_not_zero_or_unoccupied",
    "data_wording_across_modules",
    # Layout
    "ui_every_module_at_three_widths",
    "ui_mobile_navigation_reaches_every_module",
]


class _ProxyHandler(_HarnessHandler):
    """The shared harness handler, plus /__api/... forwarded to the backend."""

    def _proxy(self, method):
        target = self.path[len(API_PREFIX):]
        with self.server.lock:
            if method == "GET":
                response = self.server.http.get(target)
            else:
                response = self.server.http.post(target, headers={"Origin": ORIGIN})
        self.server.proxied.append((method, target.split("?", 1)[0], response.status_code))
        self.send_response(response.status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(response.content)

    def do_GET(self):
        if self.path.startswith(API_PREFIX + "/"):
            return self._proxy("GET")
        return super().do_GET()

    def do_POST(self):
        if self.path.startswith(API_PREFIX + "/"):
            return self._proxy("POST")
        return super().do_POST()


class _ProxyServer(_HarnessServer):
    def __init__(self, fixtures, http):
        super().__init__(fixtures)
        self.RequestHandlerClass = _ProxyHandler
        self.http = http
        self.lock = threading.Lock()
        self.proxied = []


def _seed(db_path, http):
    env = {"SMART_HOME_SIMULATOR_API_KEY": SIMULATOR_KEY,
           "SMART_HOME_DB_PATH": str(db_path),
           "SMART_HOME_SIMULATOR_INTERVAL": "0"}
    for device_id, scenarios in SEEDED.items():
        for scenario in scenarios:
            code = sim_main.main(["--scenario", scenario, "--device-id", device_id,
                                  "--vary", "--seed", "7"],
                                 env=env, http=http, out=lambda *args: None,
                                 sleep=lambda seconds: None)
            assert code == 0, (device_id, scenario)
    with connect(db_path) as conn:
        conn.execute("INSERT INTO devices (device_id, name, device_type) "
                     "VALUES (?, 'No readings yet', 'simulator')", (UNSEEDED,))
        conn.commit()


def _record_503(http, folder):
    """The real answers of every module endpoint when the database is missing."""
    params = {"device_id": "int-room", "limit": 1}
    answers = {}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(backend, "settings", dataclasses.replace(
            backend.settings, db_path=folder / "missing" / "absent.db"))
        for path in MODULE_PATHS:
            query = {"limit": 1} if path == "/api/v1/devices" else dict(params)
            if path == "/api/v1/energy/history":
                query = {"device_id": "int-room", "bucket": "1h"}
            elif path == "/api/v1/energy/savings-simulation":
                query = {"device_id": "int-room", "duration_minutes": 60}
            elif path in ("/api/v1/energy/summary", "/api/v1/energy/recommendations"):
                query = {"device_id": "int-room"}
            elif path == "/api/v1/history/appliances":
                query = {"device_id": "int-room", "appliance_name": "Fan", "limit": 1}
            response = http.get(path, params=query)
            answers[path] = {"status": response.status_code, "body": response.json()}
    return answers


@pytest.fixture(scope="module")
def integration(tmp_path_factory):
    folder = tmp_path_factory.mktemp("dashboard_integration")
    db_path = folder / "integration.db"
    initialize_database(db_path)
    backend.anomaly_service.reset_history()
    backend.anomaly_service.clear_device_history()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(backend, "settings", dataclasses.replace(
            backend.settings, db_path=db_path, simulator_api_key=SIMULATOR_KEY))
        http = _client()
        _seed(db_path, http)
        fixtures = {
            "devices": DEVICES,
            "seeded": SEEDED,
            "unseeded": UNSEEDED,
            "alerts": {device: http.get("/api/v1/alerts", params={"device_id": device, "limit": 1})
                       .json()["pagination"]["total"] for device in DEVICES},
            "errors503": _record_503(http, folder),
        }
        state = {"fixtures": fixtures, "results": None, "proxied": [], "skipped": None}

        browser = _find_browser()
        if browser is None:
            state["skipped"] = "No Chrome or Edge found; set SMART_HOME_TEST_BROWSER to run these tests."
            yield state
            return

        server = _ProxyServer(fixtures, http)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        profile = tempfile.mkdtemp(prefix="integration_harness_profile_")
        url = f"http://127.0.0.1:{server.server_address[1]}/tests/frontend/integration_harness.html"
        process = subprocess.Popen(
            [browser, "--headless=new", "--disable-gpu", "--no-first-run",
             "--no-default-browser-check", "--disable-extensions",
             "--disable-background-networking", "--disable-sync",
             f"--user-data-dir={profile}", url],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            if not server.received.wait(RESULT_TIMEOUT_SECONDS * 3):
                pytest.fail(f"The browser harness sent no results within {RESULT_TIMEOUT_SECONDS * 3} s.")
            state["results"] = server.results
            state["proxied"] = list(server.proxied)
            yield state
        finally:
            process.terminate()
            try:
                process.wait(15)
            except subprocess.TimeoutExpired:
                process.kill()
            server.shutdown()
            server.server_close()
            shutil.rmtree(profile, ignore_errors=True)
            backend.anomaly_service.reset_history()
            backend.anomaly_service.clear_device_history()


# ---------- The test data ----------

def test_devices_were_filled_through_the_real_telemetry_endpoint(integration):
    alerts = integration["fixtures"]["alerts"]
    # Fan-high and LED-high runs store anomaly events; the others need not.
    assert alerts["int-room"] > 0
    assert alerts[UNSEEDED] == 0


def test_recorded_failures_are_real_503_answers(integration):
    for path, answer in integration["fixtures"]["errors503"].items():
        assert answer == {"status": 503, "body": {"detail": "Database unavailable."}}, path


# ---------- The browser scenarios ----------

@pytest.fixture(scope="module")
def harness_results(integration):
    if integration["skipped"]:
        pytest.skip(integration["skipped"])
    return integration["results"]


def test_harness_ran_every_scenario(harness_results):
    reported = [scenario["name"] for scenario in harness_results["scenarios"]]
    assert reported == SCENARIOS


def test_harness_saw_no_script_errors(harness_results):
    assert harness_results["pageErrors"] == []


def test_every_answer_came_from_the_backend(integration, harness_results):
    proxied = integration["proxied"]
    assert proxied, "no request reached the backend"
    paths = {path for _, path, _ in proxied}
    # Only the dashboard's own endpoints (and the health check, and the
    # acknowledgement of an alert) were used.
    assert all(path in MODULE_PATHS or path == "/health" or
               (path.startswith("/api/v1/alerts/") and path.endswith("/acknowledge"))
               for path in paths), paths
    assert set(MODULE_PATHS) <= paths
    # The harness reports every answer it did not take from the backend.
    made_up = harness_results["madeUp"]
    assert set(made_up) <= {"network", "recorded-503", "edited-real", "changed-query"}, made_up


@pytest.mark.parametrize("name", SCENARIOS)
def test_dashboard_integration(harness_results, name):
    scenario = next((s for s in harness_results["scenarios"] if s["name"] == name), None)
    assert scenario is not None, f"scenario {name} did not run"
    assert scenario["checks"] > 0, f"scenario {name} checked nothing"
    assert scenario["failures"] == [], "\n".join(scenario["failures"])
