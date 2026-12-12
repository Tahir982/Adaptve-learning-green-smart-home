"""Task 1 tests: anomaly input validation and history protection.

These tests use simulated/dataset readings only. They do not
exercise or imply any live ESP32 hardware integration.
"""

import copy
import math

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.services.anomaly_service import (
    AnomalyDetectionService,
    BASE_DIR,
    DEFAULT_MAX_POWER_W,
    FEATURES,
)

PREDICTIONS_CSV = (
    BASE_DIR
    / "ai_models"
    / "appliance_anomaly_detection"
    / "data"
    / "independent_state_aware_predictions.csv"
)

URL = "/api/anomaly/predict"


@pytest.fixture(scope="module")
def client():
    return TestClient(main.app)


@pytest.fixture(autouse=True)
def clean_history():
    main.anomaly_service.reset_history()
    yield
    main.anomaly_service.reset_history()


def post(client, appliance, power_w, state):
    return client.post(
        URL,
        json={"appliance": appliance, "power_w": power_w, "state": state},
    )


def post_raw(client, raw_json):
    # Raw body so non-standard JSON tokens (NaN, Infinity) reach the API.
    return client.post(
        URL,
        content=raw_json,
        headers={"Content-Type": "application/json"},
    )


def history_snapshot():
    snapshot = copy.deepcopy(main.anomaly_service.history)
    for appliance_history in snapshot.values():
        appliance_history["recent_on_power"] = list(
            appliance_history["recent_on_power"]
        )
    return snapshot


# ---------------------------------------------------------------
# Normal values
# ---------------------------------------------------------------

@pytest.mark.parametrize("appliance, power", [("Fan", 45.0), ("LED", 12.0)])
def test_steady_normal_reading_is_normal(client, appliance, power):
    for _ in range(6):
        response = post(client, appliance, power, 1)
        assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["prediction"]["status"] == "Normal"
    assert body["prediction"]["is_anomaly"] is False


@pytest.mark.parametrize("appliance", ["Fan", "LED"])
def test_off_state_zero_power_is_accepted(client, appliance):
    response = post(client, appliance, 0.0, 0)
    assert response.status_code == 200


@pytest.mark.parametrize(
    "appliance, normal, high",
    [("Fan", 45.0, 100.0), ("LED", 12.0, 35.0)],
)
def test_high_consumption_anomaly_is_still_scored(
    client, appliance, normal, high
):
    # The simulated high-consumption anomaly levels must stay below the
    # plausibility limit so the model can still detect them.
    for _ in range(5):
        post(client, appliance, normal, 1)
    response = post(client, appliance, high, 1)
    assert response.status_code == 200
    assert response.json()["prediction"]["is_anomaly"] is True


# ---------------------------------------------------------------
# Invalid and extreme values
# ---------------------------------------------------------------

@pytest.mark.parametrize(
    "raw_power",
    ["NaN", "Infinity", "-Infinity", "-1", "-0.001", '"abc"', "null"],
)
def test_invalid_power_is_rejected(client, raw_power):
    response = post_raw(
        client,
        '{"appliance": "Fan", "power_w": %s, "state": 1}' % raw_power,
    )
    assert response.status_code == 422


@pytest.mark.parametrize(
    "raw_power, echoed", [("NaN", "nan"), ("Infinity", "inf")]
)
def test_non_finite_error_response_is_valid_json(client, raw_power, echoed):
    # FastAPI's default handler crashed while echoing NaN back to the client.
    response = post_raw(
        client,
        '{"appliance": "Fan", "power_w": %s, "state": 1}' % raw_power,
    )
    assert response.status_code == 422
    error = response.json()["detail"][0]
    assert error["type"] == "finite_number"
    assert error["loc"] == ["body", "power_w"]
    assert error["input"] == echoed


@pytest.mark.parametrize(
    "appliance, power",
    [
        ("Fan", 1e308),
        ("LED", 1e308),
        ("Fan", DEFAULT_MAX_POWER_W["Fan"] + 0.001),
        ("LED", DEFAULT_MAX_POWER_W["LED"] + 0.001),
        ("LED", 150.0),  # plausible for the Fan, not for the LED
    ],
)
def test_power_above_limit_is_rejected(client, appliance, power):
    response = post(client, appliance, power, 1)
    assert response.status_code == 400
    assert "exceeds the plausible maximum" in response.json()["detail"]


@pytest.mark.parametrize("appliance", ["Fan", "LED"])
def test_power_exactly_at_limit_is_accepted(client, appliance):
    response = post(client, appliance, DEFAULT_MAX_POWER_W[appliance], 1)
    assert response.status_code == 200


# ---------------------------------------------------------------
# History protection and recovery
# ---------------------------------------------------------------

INVALID_REQUESTS = [
    '{"appliance": "Fan", "power_w": NaN, "state": 1}',
    '{"appliance": "Fan", "power_w": Infinity, "state": 1}',
    '{"appliance": "Fan", "power_w": -5, "state": 1}',
    '{"appliance": "Fan", "power_w": 1e308, "state": 1}',
    '{"appliance": "Fan", "power_w": 999, "state": 1}',
    '{"appliance": "Fan", "power_w": 45, "state": 2}',
    '{"appliance": "Heater", "power_w": 45, "state": 1}',
]


def test_rejected_readings_do_not_modify_history(client):
    for power in (44.0, 46.0, 45.5):
        assert post(client, "Fan", power, 1).status_code == 200
    assert post(client, "LED", 12.0, 1).status_code == 200

    before = history_snapshot()

    for raw in INVALID_REQUESTS:
        response = post_raw(client, raw)
        assert response.status_code in (400, 422), raw
        assert history_snapshot() == before, raw


def test_rejection_on_empty_history_keeps_it_empty(client):
    before = history_snapshot()
    assert post(client, "Fan", 1e308, 1).status_code == 400
    assert history_snapshot() == before
    assert main.anomaly_service.history["Fan"]["previous_power"] is None


def test_valid_reading_after_rejection_is_unaffected(client):
    """A valid reading after a rejected one must produce exactly the same
    result as if the rejected reading had never been sent."""
    warm_up = [44.0, 46.0, 45.0, 45.5]

    # Sequence without any invalid reading
    for power in warm_up:
        post(client, "Fan", power, 1)
    expected = post(client, "Fan", 45.0, 1).json()

    main.anomaly_service.reset_history()

    # Same sequence with invalid readings injected before the last one
    for power in warm_up:
        post(client, "Fan", power, 1)
    assert post(client, "Fan", 1e308, 1).status_code == 400
    assert post_raw(
        client, '{"appliance": "Fan", "power_w": NaN, "state": 1}'
    ).status_code == 422
    actual = post(client, "Fan", 45.0, 1).json()

    assert actual == expected
    assert actual["prediction"]["status"] == "Normal"


def test_audit_contamination_case_is_fixed(client):
    # Audit finding C4: 1e308 W was accepted and the next normal 45 W
    # reading was flagged as an anomaly.
    assert post(client, "Fan", 1e308, 1).status_code == 400
    response = post(client, "Fan", 45.0, 1)
    assert response.status_code == 200
    features = response.json()["prediction"]["features"]
    assert features["power_lag_1"] == 45.0
    assert features["rolling_mean_5_on"] == 45.0


# ---------------------------------------------------------------
# Configurable limit
# ---------------------------------------------------------------

def test_custom_power_limits_are_enforced():
    service = AnomalyDetectionService(max_power_w={"Fan": 50.0, "LED": 20.0})
    assert service.predict("Fan", 50.0, 1)["status"] in ("Normal", "Anomaly")
    with pytest.raises(ValueError):
        service.predict("Fan", 50.1, 1)
    with pytest.raises(ValueError):
        service.predict("LED", 20.1, 1)
    assert service.history["LED"]["previous_power"] is None


@pytest.mark.parametrize(
    "limits",
    [{"Fan": 250.0}, {"Fan": 0, "LED": 100}, {"Fan": math.inf, "LED": 100}],
)
def test_invalid_limit_configuration_is_refused(limits):
    with pytest.raises(ValueError):
        AnomalyDetectionService(max_power_w=limits)


# ---------------------------------------------------------------
# Regression: valid dataset readings behave exactly as before
# ---------------------------------------------------------------

@pytest.fixture(scope="module")
def dataset_predictions():
    return pd.read_csv(PREDICTIONS_CSV)


def test_no_dataset_reading_exceeds_limits(dataset_predictions):
    for appliance, group in dataset_predictions.groupby("appliance"):
        assert group["power_w"].max() <= DEFAULT_MAX_POWER_W[appliance]
        assert group["power_w"].min() >= 0


@pytest.mark.parametrize("appliance", ["Fan", "LED"])
def test_service_reproduces_offline_features_and_scores(
    dataset_predictions, appliance
):
    """Replay the first 1500 independent-set readings through the service and
    compare with the offline pipeline (scripts 18 and 19)."""
    rows = (
        dataset_predictions[dataset_predictions["appliance"] == appliance]
        .head(1500)
        .reset_index(drop=True)
    )
    assert rows["label"].sum() > 0  # the slice contains real anomalies

    service = main.anomaly_service
    service.reset_history(appliance)

    for row in rows.itertuples(index=False):
        result = service.predict(appliance, row.power_w, int(row.state))
        for feature in FEATURES:
            assert result["features"][feature] == pytest.approx(
                getattr(row, feature), abs=1e-9
            ), feature
        assert result["anomaly_score"] == pytest.approx(
            row.anomaly_score, abs=1e-9
        )
        assert int(result["is_anomaly"]) == int(row.predicted_anomaly)
