"""Task 3 tests: energy forecasting input validation.

Uses the UCI appliances-energy feature files and constructed values only.
No live meter or ESP32 hardware is involved.
"""

import math

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.services.energy_service import (
    BASE_DIR,
    ENERGY_FEATURES,
    TRAINING_OBSERVED_RANGES,
    UNIT_CIRCLE_TOLERANCE,
    validate_energy_inputs,
)

URL = "/api/energy/predict"
DATA_DIR = BASE_DIR / "ai_models" / "energy_demand_estimation" / "data"

FEATURES = [
    "energy_current", "energy_lag_1", "energy_lag_2", "energy_lag_3",
    "energy_lag_6", "energy_rolling_mean_3", "energy_rolling_mean_6",
    "time_sin", "time_cos", "next_day_of_week", "next_is_weekend",
]
FLOAT_FEATURES = FEATURES[:9]
INT_FEATURES = FEATURES[9:]

# Dashboard demonstration input (app.js) = history_only_X_test.csv row 1
DEMO = {
    "energy_current": 60.0,
    "energy_lag_1": 60.0,
    "energy_lag_2": 40.0,
    "energy_lag_3": 60.0,
    "energy_lag_6": 50.0,
    "energy_rolling_mean_3": 53.333333333333336,
    "energy_rolling_mean_6": 53.333333333333336,
    "time_sin": 0.9537169507482268,
    "time_cos": 0.3007057995042733,
    "next_day_of_week": 5,
    "next_is_weekend": 1,
}
DEMO_PREDICTION = 55.253328259294484  # recorded before Task 3 changes


def payload(**changes):
    body = dict(DEMO)
    body.update(changes)
    return body


def uniform_energy(value, **changes):
    """Payload where every energy reading equals value (self-consistent)."""
    body = payload(**{feature: value for feature in ENERGY_FEATURES})
    body.update(changes)
    return body


def post_raw(client, field, token):
    parts = [
        f'"{name}": {token if name == field else repr(value)}'
        for name, value in DEMO.items()
    ]
    return client.post(
        URL,
        content="{" + ", ".join(parts) + "}",
        headers={"Content-Type": "application/json"},
    )


@pytest.fixture(scope="module")
def client():
    return TestClient(main.app)


@pytest.fixture(scope="module")
def feature_files():
    return {
        split: pd.read_csv(DATA_DIR / f"history_only_X_{split}.csv")
        for split in ["train", "val", "test"]
    }


@pytest.fixture
def inference_spy(monkeypatch):
    """Counts calls to the model without changing its output."""
    model = main.energy_service.model
    original = model.predict
    calls = []

    def spy(data):
        calls.append(data)
        return original(data)

    monkeypatch.setattr(model, "predict", spy)
    return calls


# ---------------------------------------------------------------
# Preserved model behaviour
# ---------------------------------------------------------------

def test_model_configuration_is_unchanged():
    service = main.energy_service
    assert service.features == FEATURES
    assert list(service.model.feature_names_in_) == FEATURES
    assert service.prediction_horizon_minutes == 10
    assert service.validation_mae == 25.0245


def test_demo_input_gives_identical_prediction(client):
    response = client.post(URL, json=DEMO)
    assert response.status_code == 200
    assert response.json() == {
        "success": True,
        "prediction": {
            "predicted_energy": DEMO_PREDICTION,
            "prediction_horizon_minutes": 10,
            "model_name": "HistGradientBoostingRegressor",
            "validation_mae": 25.0245,
        },
    }


def test_every_dataset_row_passes_validation(feature_files):
    for frame in feature_files.values():
        for row in frame[FEATURES].itertuples(index=False):
            validate_energy_inputs(dict(zip(FEATURES, row)))


def test_dataset_predictions_match_direct_model_output(feature_files):
    rows = feature_files["test"].head(300)
    service = main.energy_service
    expected = service.model.predict(rows[FEATURES])

    for row, value in zip(rows[FEATURES].itertuples(index=False), expected):
        result = service.predict(dict(zip(FEATURES, row)))
        assert result["predicted_energy"] == value


def test_documented_training_ranges_match_fitting_data(feature_files):
    fitted = pd.concat(
        [feature_files["train"], feature_files["val"]], ignore_index=True
    )
    for feature, (low, high) in TRAINING_OBSERVED_RANGES.items():
        assert fitted[feature].min() == pytest.approx(low)
        assert fitted[feature].max() == pytest.approx(high)


# ---------------------------------------------------------------
# NaN and both infinities, in every feature
# ---------------------------------------------------------------

@pytest.mark.parametrize("field", FEATURES)
@pytest.mark.parametrize(
    "token, echoed",
    [("NaN", "nan"), ("Infinity", "inf"), ("-Infinity", "-inf")],
)
def test_non_finite_values_rejected_with_clean_422(
    client, inference_spy, field, token, echoed
):
    response = post_raw(client, field, token)

    assert response.status_code == 422
    error = response.json()["detail"][0]  # body must be valid JSON
    assert error["loc"] == ["body", field]
    assert error["input"] == echoed
    if field in FLOAT_FEATURES:
        assert error["type"] == "finite_number"
    assert inference_spy == []


# ---------------------------------------------------------------
# Negative energy readings and rolling means
# ---------------------------------------------------------------

@pytest.mark.parametrize("field", ENERGY_FEATURES)
@pytest.mark.parametrize("value", [-0.001, -1.0, -60.0])
def test_negative_energy_rejected_with_422(client, inference_spy, field, value):
    response = client.post(URL, json=payload(**{field: value}))
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", field]
    assert inference_spy == []


# ---------------------------------------------------------------
# Time encoding
# ---------------------------------------------------------------

@pytest.mark.parametrize("field", ["time_sin", "time_cos"])
@pytest.mark.parametrize("value", [1.0001, -1.0001, 2.0, -5.0])
def test_time_component_outside_unit_interval_rejected(
    client, inference_spy, field, value
):
    response = client.post(URL, json=payload(**{field: value}))
    assert response.status_code == 422
    assert inference_spy == []


@pytest.mark.parametrize(
    "time_sin, time_cos",
    [(1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0)],
)
def test_unit_circle_extremes_accepted(client, time_sin, time_cos):
    response = client.post(
        URL, json=payload(time_sin=time_sin, time_cos=time_cos)
    )
    assert response.status_code == 200


@pytest.mark.parametrize(
    "time_sin, time_cos",
    [(0.0, 0.0), (0.5, 0.5), (1.0, 1.0), (-1.0, -1.0), (0.9537, 0.9537)],
)
def test_pair_off_unit_circle_rejected_with_400(
    client, inference_spy, time_sin, time_cos
):
    response = client.post(
        URL, json=payload(time_sin=time_sin, time_cos=time_cos)
    )
    assert response.status_code == 400
    assert "not a valid time encoding" in response.json()["detail"]
    assert inference_spy == []


def test_values_rounded_to_three_decimals_accepted(client):
    response = client.post(
        URL,
        json=payload(
            time_sin=round(DEMO["time_sin"], 3),
            time_cos=round(DEMO["time_cos"], 3),
        ),
    )
    assert response.status_code == 200


@pytest.mark.parametrize(
    "scale, expected_status",
    [
        (1 + UNIT_CIRCLE_TOLERANCE * 0.9, 200),
        (1 - UNIT_CIRCLE_TOLERANCE * 0.9, 200),
        (1 + UNIT_CIRCLE_TOLERANCE * 1.1, 400),
        (1 - UNIT_CIRCLE_TOLERANCE * 1.1, 400),
    ],
)
def test_unit_circle_tolerance_edge(client, scale, expected_status):
    body = payload(
        time_sin=DEMO["time_sin"] * scale,
        time_cos=DEMO["time_cos"] * scale,
    )
    assert client.post(URL, json=body).status_code == expected_status


# ---------------------------------------------------------------
# Weekday and weekend
# ---------------------------------------------------------------

@pytest.mark.parametrize("day", range(7))
def test_every_weekday_with_matching_flag_accepted(client, day):
    response = client.post(
        URL,
        json=payload(next_day_of_week=day, next_is_weekend=int(day >= 5)),
    )
    assert response.status_code == 200


@pytest.mark.parametrize(
    "field, value",
    [
        ("next_day_of_week", -1),
        ("next_day_of_week", 7),
        ("next_day_of_week", 5.5),
        ("next_day_of_week", 0.1),
        ("next_day_of_week", 5.0),   # JSON integer required
        ("next_day_of_week", "5"),
        ("next_day_of_week", True),
        ("next_day_of_week", None),
        ("next_is_weekend", 2),
        ("next_is_weekend", -1),
        ("next_is_weekend", 0.5),
        ("next_is_weekend", True),
    ],
)
def test_invalid_weekday_or_flag_rejected_with_422(
    client, inference_spy, field, value
):
    response = client.post(URL, json=payload(**{field: value}))
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", field]
    assert inference_spy == []


@pytest.mark.parametrize(
    "day, weekend", [(5, 0), (6, 0), (0, 1), (4, 1), (2, 1)]
)
def test_weekend_flag_disagreeing_with_weekday_rejected_with_400(
    client, inference_spy, day, weekend
):
    response = client.post(
        URL, json=payload(next_day_of_week=day, next_is_weekend=weekend)
    )
    assert response.status_code == 400
    assert "next_is_weekend must be" in response.json()["detail"]
    assert inference_spy == []


# ---------------------------------------------------------------
# Rolling mean consistency
# ---------------------------------------------------------------

@pytest.mark.parametrize("rolling_mean_3", [60.0, 50.0, 0.0, 53.35])
def test_inconsistent_rolling_mean_3_rejected_with_400(
    client, inference_spy, rolling_mean_3
):
    response = client.post(
        URL, json=payload(energy_rolling_mean_3=rolling_mean_3)
    )
    assert response.status_code == 400
    assert "energy_rolling_mean_3" in response.json()["detail"]
    assert inference_spy == []


def test_rolling_mean_3_rounded_to_two_decimals_accepted(client):
    response = client.post(URL, json=payload(energy_rolling_mean_3=53.33))
    assert response.status_code == 200


@pytest.mark.parametrize("rolling_mean_6", [0.0, 30.0, 36.65])
def test_rolling_mean_6_below_lower_bound_rejected_with_400(
    client, inference_spy, rolling_mean_6
):
    # Lower bound for the demo is (60 + 60 + 40 + 60) / 6 = 36.667
    response = client.post(
        URL, json=payload(energy_rolling_mean_6=rolling_mean_6)
    )
    assert response.status_code == 400
    assert "energy_rolling_mean_6" in response.json()["detail"]
    assert inference_spy == []


@pytest.mark.parametrize("rolling_mean_6", [220.0 / 6, 36.67, 500.0])
def test_rolling_mean_6_at_or_above_lower_bound_accepted(
    client, rolling_mean_6
):
    response = client.post(
        URL, json=payload(energy_rolling_mean_6=rolling_mean_6)
    )
    assert response.status_code == 200


# ---------------------------------------------------------------
# Boundary values accepted unchanged (no clipping)
# ---------------------------------------------------------------

@pytest.mark.parametrize(
    "body",
    [
        uniform_energy(0.0),
        uniform_energy(0.0, time_sin=1.0, time_cos=0.0,
                       next_day_of_week=6, next_is_weekend=1),
        uniform_energy(5000.0, time_sin=0.0, time_cos=-1.0,
                       next_day_of_week=0, next_is_weekend=0),
        uniform_energy(1e308),  # no upper limit; must not overflow
    ],
)
def test_boundary_values_reach_model_unchanged(client, inference_spy, body):
    response = client.post(URL, json=body)
    assert response.status_code == 200, response.json()
    assert math.isfinite(response.json()["prediction"]["predicted_energy"])
    assert len(inference_spy) == 1
    assert inference_spy[0].iloc[0].to_dict() == body
    assert list(inference_spy[0].columns) == FEATURES


# ---------------------------------------------------------------
# Service layer protects direct callers
# ---------------------------------------------------------------

@pytest.mark.parametrize(
    "changes",
    [
        {"energy_current": float("nan")},
        {"energy_lag_6": float("inf")},
        {"time_cos": float("-inf")},
        {"energy_lag_3": -1.0},
        {"energy_rolling_mean_6": -0.5},
        {"time_sin": 1.5},
        {"time_sin": 0.5, "time_cos": 0.5},
        {"next_day_of_week": 5.5},
        {"next_day_of_week": 7},
        {"next_day_of_week": True},
        {"next_is_weekend": 0},
        {"next_is_weekend": "1"},
        {"next_day_of_week": "5"},
        {"energy_current": "60"},
        {"energy_current": "sixty"},
        {"time_sin": None},
        {"energy_rolling_mean_3": 60.0},
        {"energy_rolling_mean_6": 10.0},
    ],
)
def test_service_rejects_invalid_input_before_inference(inference_spy, changes):
    with pytest.raises(ValueError):
        main.energy_service.predict(payload(**changes))
    assert inference_spy == []


def test_service_rejects_missing_or_extra_features(inference_spy):
    missing = dict(DEMO)
    del missing["energy_lag_6"]
    with pytest.raises(ValueError):
        main.energy_service.predict(missing)
    with pytest.raises(ValueError):
        main.energy_service.predict(payload(extra_feature=1.0))
    assert inference_spy == []


def test_service_accepts_numpy_integers_from_dataframes():
    body = payload(
        next_day_of_week=np.int64(5), next_is_weekend=np.int64(1)
    )
    result = main.energy_service.predict(body)
    assert result["predicted_energy"] == DEMO_PREDICTION
