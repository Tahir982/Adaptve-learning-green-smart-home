"""Task 4 tests: the dashboard anomaly demo must not touch live history.

"Live" here means the shared in-memory history used by
/api/anomaly/predict. No ESP32 hardware is involved; these tests only
show the demo path is isolated from that shared state.
"""

import copy
import re

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.services.anomaly_service import BASE_DIR

LIVE_URL = "/api/anomaly/predict"
DEMO_URL = "/api/anomaly/demo/predict"
APP_JS = BASE_DIR / "dashboard" / "frontend" / "js" / "app.js"

# Readings sent by runAnomalyDemo() in app.js
DEMO_READINGS = [("Fan", 85.0, 1), ("LED", 15.0, 1)]

# Recorded before Task 4 using the old flow (reset, then live predict)
OLD_DEMO_SCORES = {
    "Fan": (0.19430900059564493, "Anomaly"),
    "LED": (0.13115959374338348, "Normal"),
}


@pytest.fixture(scope="module")
def client():
    return TestClient(main.app)


@pytest.fixture(autouse=True)
def clean_history():
    main.anomaly_service.reset_history()
    yield
    main.anomaly_service.reset_history()


def send(client, url, appliance, power_w, state):
    return client.post(
        url, json={"appliance": appliance, "power_w": power_w, "state": state}
    )


def seed_live_history(client):
    for power in (44.0, 46.0, 45.0):
        assert send(client, LIVE_URL, "Fan", power, 1).status_code == 200
    for power in (12.0, 12.2):
        assert send(client, LIVE_URL, "LED", power, 1).status_code == 200


def history_snapshot():
    snapshot = copy.deepcopy(main.anomaly_service.history)
    for appliance_history in snapshot.values():
        appliance_history["recent_on_power"] = list(
            appliance_history["recent_on_power"]
        )
    return snapshot


def run_dashboard_demo(client):
    """Same requests as runAnomalyDemo() in app.js."""
    return [
        send(client, DEMO_URL, *reading).json()["prediction"]
        for reading in DEMO_READINGS
    ]


# ---------------------------------------------------------------
# Demo does not erase or change live history
# ---------------------------------------------------------------

def test_demo_does_not_change_existing_live_history(client):
    seed_live_history(client)
    before = history_snapshot()
    assert before["Fan"]["recent_on_power"] == [44.0, 46.0, 45.0]

    for _ in range(3):
        run_dashboard_demo(client)

    assert history_snapshot() == before


def test_demo_does_not_create_history_when_live_is_empty(client):
    run_dashboard_demo(client)
    for appliance_history in main.anomaly_service.history.values():
        assert appliance_history["previous_power"] is None
        assert list(appliance_history["recent_on_power"]) == []


def test_demo_never_calls_reset_or_live_predict(client, monkeypatch):
    calls = []
    service = main.anomaly_service
    monkeypatch.setattr(
        service, "reset_history", lambda *a, **k: calls.append("reset")
    )
    monkeypatch.setattr(
        service, "predict", lambda *a, **k: calls.append("predict")
    )
    run_dashboard_demo(client)
    assert calls == []


def test_live_prediction_after_demo_continues_from_live_history(client):
    seed_live_history(client)
    run_dashboard_demo(client)

    features = send(client, LIVE_URL, "Fan", 45.0, 1).json()["prediction"][
        "features"
    ]
    assert features["power_lag_1"] == 45.0  # last live reading, not 85 W
    assert features["rolling_mean_5_on"] == pytest.approx(45.0)


def test_interleaved_demo_and_live_equal_live_only(client):
    live_readings = [44.0, 46.0, 45.0, 0.0, 45.5, 44.5]
    states = [1, 1, 1, 0, 1, 1]

    expected = []
    for power, state in zip(live_readings, states):
        expected.append(send(client, LIVE_URL, "Fan", power, state).json())
    expected_history = history_snapshot()

    main.anomaly_service.reset_history()

    actual = []
    for power, state in zip(live_readings, states):
        run_dashboard_demo(client)
        actual.append(send(client, LIVE_URL, "Fan", power, state).json())

    assert actual == expected
    assert history_snapshot() == expected_history


# ---------------------------------------------------------------
# Demo output preserved
# ---------------------------------------------------------------

def test_demo_results_identical_to_previous_dashboard_behaviour(client):
    fan, led = run_dashboard_demo(client)
    for prediction in (fan, led):
        score, status = OLD_DEMO_SCORES[prediction["appliance"]]
        assert prediction["anomaly_score"] == score
        assert prediction["status"] == status


def test_demo_response_equals_reset_then_live_predict(client):
    seed_live_history(client)
    demo = [send(client, DEMO_URL, *r).json() for r in DEMO_READINGS]

    main.anomaly_service.reset_history()
    old_flow = [send(client, LIVE_URL, *r).json() for r in DEMO_READINGS]

    assert demo == old_flow


def test_demo_result_does_not_depend_on_live_history(client):
    empty = run_dashboard_demo(client)
    seed_live_history(client)
    seeded = run_dashboard_demo(client)
    assert seeded == empty


# ---------------------------------------------------------------
# Live prediction still updates history
# ---------------------------------------------------------------

def test_live_prediction_still_updates_history(client):
    assert send(client, LIVE_URL, "Fan", 45.0, 1).status_code == 200
    assert send(client, LIVE_URL, "Fan", 0.0, 0).status_code == 200

    fan = main.anomaly_service.history["Fan"]
    assert fan["previous_power"] == 0.0
    assert fan["previous_state"] == 0
    assert list(fan["recent_on_power"]) == [45.0, None]
    assert main.anomaly_service.history["LED"]["previous_power"] is None


# ---------------------------------------------------------------
# Invalid requests: same validation, no history change
# ---------------------------------------------------------------

@pytest.mark.parametrize(
    "raw_body, expected_status",
    [
        ('{"appliance": "Fan", "power_w": NaN, "state": 1}', 422),
        ('{"appliance": "Fan", "power_w": -1, "state": 1}', 422),
        ('{"appliance": "Fan", "power_w": 1e308, "state": 1}', 400),
        ('{"appliance": "LED", "power_w": 150, "state": 1}', 400),
        ('{"appliance": "Heater", "power_w": 45, "state": 1}', 400),
        ('{"appliance": "Fan", "power_w": 45, "state": 2}', 422),
    ],
)
@pytest.mark.parametrize("url", [LIVE_URL, DEMO_URL])
def test_invalid_requests_rejected_without_history_change(
    client, url, raw_body, expected_status
):
    seed_live_history(client)
    before = history_snapshot()

    response = client.post(
        url, content=raw_body, headers={"Content-Type": "application/json"}
    )

    assert response.status_code == expected_status
    assert history_snapshot() == before


# ---------------------------------------------------------------
# Manual reset endpoint still exists (not used by the dashboard)
# ---------------------------------------------------------------

def test_reset_endpoint_still_available(client):
    seed_live_history(client)
    assert client.post("/api/anomaly/reset").status_code == 200
    assert main.anomaly_service.history["Fan"]["previous_power"] is None


# ---------------------------------------------------------------
# Dashboard code: demo flow no longer resets shared history
# ---------------------------------------------------------------

@pytest.fixture(scope="module")
def app_js():
    return APP_JS.read_text(encoding="utf-8")


def _function_body(source, name):
    match = re.search(
        r"(async\s+)?function\s+" + name + r"\s*\([^)]*\)\s*\{", source
    )
    assert match, f"{name} not found in app.js"
    depth, index = 1, match.end()
    while depth:
        depth += {"{": 1, "}": -1}.get(source[index], 0)
        index += 1
    return source[match.end():index - 1]


def test_dashboard_never_calls_reset_endpoint(app_js):
    assert "/api/anomaly/reset" not in app_js
    assert "resetAnomalyHistory" not in app_js


def test_dashboard_demo_flow_uses_isolated_endpoint(app_js):
    demo_body = _function_body(app_js, "runAnomalyDemo")
    assert "reset" not in demo_body.lower()
    assert "predictAppliance" in demo_body

    request_body = _function_body(app_js, "predictAppliance")
    assert "/api/anomaly/demo/predict" in request_body
    assert '"/api/anomaly/predict"' not in request_body
    assert "`${API_BASE_URL}/api/anomaly/predict`" not in request_body


def test_dashboard_demo_readings_unchanged(app_js):
    demo_body = _function_body(app_js, "runAnomalyDemo")
    compact = re.sub(r"\s+", "", demo_body)
    assert 'predictAppliance("Fan",85.0,1)' in compact
    assert 'predictAppliance("LED",15.0,1)' in compact
