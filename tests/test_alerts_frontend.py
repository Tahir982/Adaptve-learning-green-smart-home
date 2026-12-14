"""Task 15F-J: the Anomaly Alerts view in a real browser (the stored alert
list, its backend filters and pages, the device's stored counts and the
acknowledgement action).

The dashboard's own index.html and js/app.js run in a headless Chrome or
Edge, as in tests/test_energy_analytics_frontend.py (whose harness server
and browser launcher are reused). Only window.fetch is replaced
(tests/frontend/fetch_stub.js). Every response the fake backend returns is
a real response of this backend, produced here with FastAPI's TestClient
against a temporary database (never the development database): alert
pages for every filter, the counts, acknowledgements (first and repeated)
and the real 403, 404, 422 and 503 error bodies. Alerts are stored
directly in that database with the columns telemetry writes; malformed
variants are made in the browser by editing copies of real responses.

The scenarios are in tests/frontend/alerts_harness.js. If neither Chrome
nor Edge is installed, the browser tests are skipped.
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
from backend.database import SEVERITIES, connect, initialize_database, utc_timestamp
from tests.test_energy_analytics_frontend import (
    FRONTEND, RESULT_TIMEOUT_SECONDS, _client, _find_browser, _HarnessServer, _response)

ALERTS_PATH = "/api/v1/alerts"
PAGE_SIZE = 50                      # what the dashboard requests
APPLIANCE_FILTERS = {"all": None, "Fan": "Fan", "LED": "LED"}
STATUS_FILTERS = {"all": None, "true": "true", "false": "false"}
ORIGIN = "http://127.0.0.1:5500"    # the backend's default dashboard origin

# Scenario names reported by alerts_harness.js; every one must run.
SCENARIOS = [
    # Navigation
    "al_navigation_link_enabled",
    "al_other_views_send_no_alert_requests",
    # Alert list
    "list_fan_alert",
    "list_led_alert",
    "list_multiple_alerts",
    "list_mixed_severities",
    "list_acknowledged_and_unacknowledged",
    "list_empty_device",
    "list_no_matching_filter",
    "list_missing_optional_values",
    "list_malformed_responses",
    "list_source_display",
    "list_score_and_threshold",
    "list_counts_labelled",
    # Filters
    "filter_appliances",
    "filter_statuses",
    "filter_device_specific",
    "filter_change_while_pending",
    "filter_late_response_ignored",
    # Acknowledgement
    "ack_success",
    "ack_already_acknowledged",
    "ack_not_found",
    "ack_validation_failure",
    "ack_backend_unavailable",
    "ack_forbidden",
    "ack_malformed_reply",
    "ack_double_click",
    "ack_failure_keeps_other_rows",
    "ack_under_unacknowledged_filter",
    "ack_no_unacknowledge_action",
    # Pagination
    "page_first_and_next",
    "page_empty_next",
    "page_reset_on_filter_change",
    "page_reset_on_device_change",
    "page_duplicate_ids",
    "page_old_response_ignored",
    "page_failure_keeps_rows",
    "page_after_ack_under_filter",
    # State
    "state_shared_device_selection",
    "state_device_change_while_loading",
    "state_device_change_while_ack_pending",
    "state_leaving_view_cancels",
    "state_manual_refresh",
    "state_failed_refresh_keeps_rows",
    "state_api_errors",
    "state_no_polling",
    # Wording and layout
    "ui_no_safety_or_hardware_claims",
    "ui_responsive_no_overflow",
]

ENV = (21.8, 27.0, 455.0, 950.0)


def _store_alerts(db_path, device_id, rows, now, register=True):
    """Store each row as telemetry does: a sensor reading, its occupancy
    prediction, the appliance reading and the anomaly event.

    rows: dicts with appliance, state, power, score, threshold, severity,
    ack (seconds after detection, or None), age (seconds before now),
    source and sequence (None allowed)."""
    with connect(db_path) as conn:
        if register:
            conn.execute("INSERT INTO devices (device_id, name, device_type) VALUES (?, ?, 'simulator')",
                         (device_id, device_id))
        for row in rows:
            moment = now - timedelta(seconds=row["age"])
            stamp = utc_timestamp(moment)
            reading_id = conn.execute(
                "INSERT INTO sensor_readings (device_id, sequence, temperature, humidity, light, co2, "
                "received_at, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (device_id, row["sequence"], *ENV, stamp, row["source"])).lastrowid
            conn.execute(
                "INSERT INTO occupancy_predictions (sensor_reading_id, predicted_status, "
                "occupancy_probability, threshold, model_name, created_at) "
                "VALUES (?, 'Occupied', 0.9, 0.6, 'test', ?)", (reading_id, stamp))
            appliance_id = conn.execute(
                "INSERT INTO appliance_readings (sensor_reading_id, appliance_name, state, power_w, "
                "received_at) VALUES (?, ?, ?, ?, ?)",
                (reading_id, row["appliance"], 1 if row["state"] == "ON" else 0, row["power"], stamp)).lastrowid
            acked = row["ack"] is not None
            conn.execute(
                "INSERT INTO anomaly_events (appliance_reading_id, anomaly_score, threshold, severity, "
                "description, acknowledged, created_at, acknowledged_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (appliance_id, row["score"], row["threshold"], row["severity"], "test event",
                 1 if acked else 0, stamp,
                 utc_timestamp(moment + timedelta(seconds=row["ack"])) if acked else None))
        conn.commit()


def _row(appliance, age, **values):
    base = {"appliance": appliance, "age": age, "state": "ON",
            "power": 82.5 if appliance == "Fan" else 21.4,
            "score": 0.2212 if appliance == "Fan" else 0.1875,
            "threshold": 0.1439 if appliance == "Fan" else 0.1202,
            "severity": "warning", "ack": None, "source": "simulated", "sequence": age}
    base.update(values)
    return base


DEVICES = ["al-ack", "al-empty", "al-fan", "al-led", "al-many", "al-mixed", "al-none"]


def _alert_pages(http, device_id, offsets):
    """Every filter's first page (no end time, as the dashboard sends it),
    and with that end time the later pages and the one-item count pages."""
    first = _response(http, ALERTS_PATH, {"device_id": device_id, "limit": PAGE_SIZE, "offset": 0})
    end = first["body"]["filters"]["end_time"]
    pages = {}
    for a_key, appliance in APPLIANCE_FILTERS.items():
        for s_key, acknowledged in STATUS_FILTERS.items():
            params = {"device_id": device_id}
            if appliance:
                params["appliance_name"] = appliance
            if acknowledged:
                params["acknowledged"] = acknowledged
            for limit, offset in [(1, 0)] + [(PAGE_SIZE, offset) for offset in offsets]:
                pages[f"{a_key}|{s_key}|{limit}|{offset}"] = _response(
                    http, ALERTS_PATH, {**params, "end_time": end, "limit": limit, "offset": offset})
    return {"end_time": end, "pages": pages}


@pytest.fixture(scope="module")
def api_fixtures(tmp_path_factory):
    folder = tmp_path_factory.mktemp("alerts_frontend")
    db_path = folder / "alerts_frontend.db"
    initialize_database(db_path)
    now = datetime.now(timezone.utc)

    _store_alerts(db_path, "al-fan", [_row("Fan", 900), _row("Fan", 300, power=95.25, score=0.3104)], now)
    _store_alerts(db_path, "al-led", [_row("LED", 800), _row("LED", 200, state="OFF", power=6.8, score=0.4021)], now)
    # Every severity the database accepts, both appliances, both statuses,
    # simulated and ESP32 sources, and one reading without a sequence.
    _store_alerts(db_path, "al-mixed", [
        _row("Fan", 3600, severity="info", ack=60),
        _row("LED", 3000, severity="warning"),
        _row("Fan", 2400, severity="error", source="esp32", ack=120),
        _row("LED", 1800, severity="critical", source="esp32"),
        _row("Fan", 1200, severity="warning", sequence=None),
        _row("LED", 600, severity="warning", ack=30),
    ], now)
    # 120 alerts, newest first: Fan/LED alternate, every third acknowledged.
    _store_alerts(db_path, "al-many", [
        _row("Fan" if i % 2 == 0 else "LED", 10 + (119 - i) * 30, ack=(15 if i % 3 == 0 else None), sequence=i)
        for i in range(120)
    ], now)
    _store_alerts(db_path, "al-ack", [_row("Fan", 500), _row("LED", 400), _row("Fan", 100)], now)
    # Readings without any alert, and a device without readings.
    with connect(db_path) as conn:
        conn.execute("INSERT INTO devices (device_id, name, device_type) VALUES ('al-none', 'No alerts', 'simulator')")
        conn.execute("INSERT INTO sensor_readings (device_id, sequence, temperature, humidity, light, co2, "
                     "received_at, source) VALUES ('al-none', 1, 21.8, 27.0, 455.0, 950.0, ?, 'simulated')",
                     (utc_timestamp(now - timedelta(seconds=60)),))
        conn.execute("INSERT INTO devices (device_id, name, device_type) VALUES ('al-empty', 'No readings', 'simulator')")
        conn.commit()

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(backend, "settings", dataclasses.replace(backend.settings, db_path=db_path))
        http = _client()
        fixtures = {
            "devices": _response(http, "/api/v1/devices", {"limit": 1000}),
            "alerts": {device: _alert_pages(http, device, [0, 50, 100] if device == "al-many" else [0])
                       for device in DEVICES},
            "acks": {},
            "errors": {},
        }
        post = lambda event_id, status=200, **kw: _posted(http, event_id, status, **kw)  # noqa: E731
        acks = fixtures["acks"]

        # Acknowledgements (after every list above was read, as unacknowledged).
        ids = lambda device: [item["event_id"] for item in  # noqa: E731
                              fixtures["alerts"][device]["pages"]["all|false|50|0"]["body"]["items"]]
        for event_id in ids("al-ack") + ids("al-mixed"):
            acks[str(event_id)] = post(event_id)
            acks[f"{event_id}-again"] = post(event_id)
        # al-many: acknowledge the newest unacknowledged alert, then read
        # the Unacknowledged filter's second page as it now is (the next
        # page after one listed alert left the filter starts at offset 49).
        newest_open = ids("al-many")[0]
        acks[str(newest_open)] = post(newest_open)
        end = fixtures["alerts"]["al-many"]["end_time"]
        fixtures["alerts"]["al-many"]["after_ack"] = _response(http, ALERTS_PATH, {
            "device_id": "al-many", "acknowledged": "false", "end_time": end, "limit": PAGE_SIZE, "offset": 49})

        errors = fixtures["errors"]
        params = {"device_id": "al-fan", "limit": PAGE_SIZE, "offset": 0}
        errors["alerts_403"] = _response(_client("192.168.1.20"), ALERTS_PATH, params, 403)
        errors["alerts_404"] = _response(http, ALERTS_PATH, {**params, "device_id": "no-such-device"}, 404)
        errors["alerts_422"] = _response(http, ALERTS_PATH, {**params, "acknowledged": "yes"}, 422)
        errors["ack_404"] = post(999999, 404)
        errors["ack_422"] = post("0", 422)
        errors["ack_403_origin"] = post(ids("al-fan")[0], 403, origin="http://evil.example")
        errors["ack_403_remote"] = _posted(_client("192.168.1.20"), ids("al-fan")[0], 403)
        patch.setattr(backend, "settings", dataclasses.replace(
            backend.settings, db_path=folder / "missing" / "absent.db"))
        errors["alerts_503"] = _response(http, ALERTS_PATH, params, 503)
        errors["ack_503"] = post(ids("al-fan")[0], 503)
    return fixtures


def _posted(http, event_id, status=200, origin=ORIGIN):
    response = http.post(f"{ALERTS_PATH}/{event_id}/acknowledge", headers={"Origin": origin})
    assert response.status_code == status, (event_id, response.text)
    return {"status": response.status_code, "body": response.json()}


def _page(api_fixtures, device, key):
    return api_fixtures["alerts"][device]["pages"][key]["body"]


def test_fixtures_are_real_backend_responses(api_fixtures):
    devices = [item["device_id"] for item in api_fixtures["devices"]["body"]["items"]]
    assert devices == DEVICES
    page = _page(api_fixtures, "al-mixed", "all|all|50|0")
    assert set(page) == {"success", "filters", "pagination", "items"}
    assert set(page["pagination"]) == {"limit", "offset", "returned", "total", "has_more"}
    assert set(page["items"][0]) == {
        "event_id", "device_id", "appliance_name", "detected_at", "reading_id", "sequence", "source",
        "state", "power_w", "anomaly_score", "threshold", "severity", "status", "acknowledged",
        "acknowledged_at"}
    assert page["filters"]["end_time"] == api_fixtures["alerts"]["al-mixed"]["end_time"]
    times = [item["detected_at"] for item in page["items"]]
    assert times == sorted(times, reverse=True)                       # newest first
    assert sorted({item["severity"] for item in page["items"]}) == sorted(SEVERITIES)
    assert {item["source"] for item in page["items"]} == {"simulated", "esp32"}
    assert any(item["sequence"] is None for item in page["items"])
    assert all(item["anomaly_score"] >= item["threshold"] for item in page["items"])


def test_fixtures_cover_filters_pages_and_acknowledgements(api_fixtures):
    many = api_fixtures["alerts"]["al-many"]["pages"]
    assert many["all|all|50|0"]["body"]["pagination"] == {
        "limit": 50, "offset": 0, "returned": 50, "total": 120, "has_more": True}
    assert many["all|all|50|100"]["body"]["pagination"]["has_more"] is False
    assert many["all|false|1|0"]["body"]["pagination"]["total"] == 80
    assert many["Fan|all|1|0"]["body"]["pagination"]["total"] == 60
    assert all(item["appliance_name"] == "LED" for item in many["LED|all|50|0"]["body"]["items"])
    assert all(item["acknowledged"] for item in many["all|true|50|0"]["body"]["items"])
    assert _page(api_fixtures, "al-none", "all|all|50|0")["items"] == []
    first = api_fixtures["acks"][str(_page(api_fixtures, "al-ack", "all|all|50|0")["items"][0]["event_id"])]
    event_id = first["body"]["alert"]["event_id"]
    again = api_fixtures["acks"][f"{event_id}-again"]
    assert first["body"]["already_acknowledged"] is False
    assert again["body"]["already_acknowledged"] is True
    assert again["body"]["alert"]["acknowledged_at"] == first["body"]["alert"]["acknowledged_at"]
    after = api_fixtures["alerts"]["al-many"]["after_ack"]["body"]
    assert after["items"][0]["event_id"] == many["all|false|50|50"]["body"]["items"][0]["event_id"]
    errors = api_fixtures["errors"]
    assert errors["ack_404"]["body"]["detail"] == "Alert not found."
    assert errors["ack_403_origin"]["body"]["detail"] == backend.CROSS_SITE_DETAIL
    assert errors["ack_403_remote"]["body"]["detail"] == backend.ALERTS_LOOPBACK_DETAIL
    assert errors["alerts_503"]["body"]["detail"] == "Database unavailable."
    assert errors["ack_422"]["body"]["detail"][0]["loc"] == ["path", "event_id"]


# ---------------------------------------------------------------
# Static checks of app.js and index.html (no browser needed)
# ---------------------------------------------------------------

@pytest.fixture(scope="module")
def alerts_js():
    source = (FRONTEND / "js" / "app.js").read_text(encoding="utf-8")
    start = source.index("// 13. ANOMALY ALERTS")
    return source[start:source.index("// 14. INITIALIZE APPLICATION", start)]


@pytest.fixture(scope="module")
def alerts_html():
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    return html[html.index('id="alertsView"'):html.index("END ANOMALY ALERTS VIEW")]


def test_only_the_existing_alert_endpoints(alerts_js):
    paths = sorted(set(re.findall(r'"(/api/[^"?]*)"', alerts_js)))
    assert paths == ["/api/v1/alerts", "/api/v1/devices"]
    assert alerts_js.count("fetch(") == 1                     # the acknowledgement
    assert "/api/v1/alerts/${encodeURIComponent(eventId)}/acknowledge" in alerts_js
    assert alerts_js.count('method: "POST"') == 1
    for forbidden in ("body:", "headers:", "DELETE", "PUT", "PATCH", "unacknowledge(", "innerHTML",
                      "setTimeout", "setInterval", "localStorage", "sessionStorage", "document.cookie",
                      "/api/v1/history/anomalies", "/api/anomaly", "decision_function", "Math.random"):
        assert forbidden not in alerts_js, forbidden


def test_constants_follow_the_backend(alerts_js):
    from backend.api.history_schemas import MAX_LIMIT
    page = int(re.search(r"const ALERT_PAGE_SIZE = (\d+);", alerts_js).group(1))
    assert 1 <= page <= MAX_LIMIT
    severities = re.search(r"const ALERT_SEVERITIES = \[([^\]]*)\];", alerts_js).group(1)
    assert [s.strip().strip('"') for s in severities.split(",")] == list(SEVERITIES)
    assert f'const ALERT_CROSS_SITE_DETAIL = "{backend.CROSS_SITE_DETAIL}";' in alerts_js


def test_severity_and_score_are_not_recalculated(alerts_js):
    # Severity is shown as stored; the score and threshold are compared
    # only to say what the stored values show, never to classify.
    assert not re.search(r"record\.severity\s*=[^=]", alerts_js)
    assert 'severity.textContent = record.severity === null ? "Severity not recorded" : record.severity;' in alerts_js
    assert "score * 100" not in alerts_js and "threshold * 100" not in alerts_js
    assert not re.search(r"(score|threshold)[^;\n]*%", alerts_js)


def test_one_shared_device_selector(alerts_html):
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    assert len(re.findall(r"<select\b[^>]*\bid=\"analyticsDevice\"", html)) == 1
    assert "<select" not in alerts_html
    assert 'id="alertsToolbar"' in alerts_html


def test_view_has_no_control_or_safety_claims(alerts_html):
    text = re.sub(r"<[^>]+>", " ", alerts_html)
    assert not re.search(r"(?i)\b(safe|healthy|all clear|no faults?|fault-free|live alert|real[- ]time)\b", text)
    # No control for anything the API does not offer (the footnote states
    # that acknowledging does not repair, switch or delete anything).
    labels = re.findall(r'<span class="btn-label">([^<]*)</span>', alerts_html)
    assert labels == ["Refresh", "Load more"]  # Acknowledge buttons are added per row
    assert not re.search(r"(?i)\bunacknowledge\b|\bdismiss|turn (on|off)", text)
    assert "it does not repair, switch or delete anything" in re.sub(r"\s+", " ", text)
    assert alerts_html.count("<button") == 2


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
    profile = tempfile.mkdtemp(prefix="alerts_harness_profile_")
    url = f"http://127.0.0.1:{server.server_address[1]}/tests/frontend/alerts_harness.html"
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
def test_alerts_behaviour(harness_results, name):
    scenario = next((s for s in harness_results["scenarios"] if s["name"] == name), None)
    assert scenario is not None, f"scenario {name} did not run"
    assert scenario["checks"] > 0, f"scenario {name} checked nothing"
    assert scenario["failures"] == [], "\n".join(scenario["failures"])
