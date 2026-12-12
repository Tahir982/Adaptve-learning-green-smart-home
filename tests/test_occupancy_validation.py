"""Task 2 tests: occupancy input validation.

Uses UCI occupancy dataset observations and constructed values only.
No live sensor or ESP32 hardware is involved.
"""

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.services.occupancy_service import (
    BASE_DIR,
    SENSOR_VALID_RANGES,
    TRAINING_OBSERVED_RANGES,
    saturation_vapour_pressure_pa,
    validate_occupancy_inputs,
)

URL = "/api/occupancy/predict"
DATA_DIR = BASE_DIR / "ai_models" / "occupancy_prediction" / "data"
FEATURES = ["Temperature", "Humidity", "Light", "CO2", "HumidityRatio"]
FIELDS = ["temperature", "humidity", "light", "co2", "humidity_ratio"]

# Dashboard demonstration input (app.js), = datatest2.txt row 1, Occupancy=1
DEMO = {
    "temperature": 21.76,
    "humidity": 31.1333333333333,
    "light": 437.333333333333,
    "co2": 1029.66666666667,
    "humidity_ratio": 0.00502101089021385,
}


def consistent_ratio(temperature, humidity, pressure=101325.0):
    vapour = humidity / 100 * saturation_vapour_pressure_pa(temperature)
    return 0.621945 * vapour / (pressure - vapour)


def payload(**changes):
    body = dict(DEMO)
    body.update(changes)
    return body


def post_raw(client, raw_json):
    return client.post(
        URL, content=raw_json, headers={"Content-Type": "application/json"}
    )


@pytest.fixture(scope="module")
def client():
    return TestClient(main.app)


@pytest.fixture(scope="module")
def all_observations():
    frames = [
        pd.read_csv(DATA_DIR / name)
        for name in ["datatraining.txt", "datatest.txt", "datatest2.txt"]
    ]
    return pd.concat(frames, ignore_index=True)


@pytest.fixture
def inference_spy(monkeypatch):
    """Counts calls to the Random Forest without changing its output."""
    model = main.occupancy_service.model
    original = model.predict_proba
    calls = []

    def spy(data):
        calls.append(data)
        return original(data)

    monkeypatch.setattr(model, "predict_proba", spy)
    return calls


# ---------------------------------------------------------------
# Preserved model behaviour
# ---------------------------------------------------------------

def test_model_configuration_is_unchanged():
    service = main.occupancy_service
    assert service.features == FEATURES
    assert service.threshold == 0.60
    assert list(service.model.feature_names_in_) == FEATURES


def test_demo_input_gives_identical_prediction(client):
    # Values recorded from the service before Task 2 changes.
    response = client.post(URL, json=DEMO)
    assert response.status_code == 200
    assert response.json() == {
        "success": True,
        "prediction": {
            "status": "Occupied",
            "occupancy_probability": 0.9833333333333333,
            "threshold": 0.6,
            "confidence_percentage": 98.33,
        },
    }


def test_every_dataset_observation_passes_validation(all_observations):
    for row in all_observations[FEATURES].itertuples(index=False):
        validate_occupancy_inputs(dict(zip(FEATURES, row)))


def test_dataset_predictions_match_direct_model_output():
    rows = pd.read_csv(DATA_DIR / "datatest2.txt").head(300)
    service = main.occupancy_service
    expected = service.model.predict_proba(rows[FEATURES])[:, 1]

    for row, probability in zip(
        rows[FEATURES].itertuples(index=False), expected
    ):
        result = service.predict(*row)
        assert result["occupancy_probability"] == probability
        assert result["status"] == (
            "Occupied" if probability >= 0.60 else "Unoccupied"
        )


def test_documented_training_ranges_match_training_file():
    train = pd.read_csv(DATA_DIR / "datatraining.txt")
    for feature, (low, high) in TRAINING_OBSERVED_RANGES.items():
        assert train[feature].min() == pytest.approx(low, rel=1e-3)
        assert train[feature].max() == pytest.approx(high, rel=1e-3)


def test_training_ranges_lie_inside_sensor_ranges():
    for feature, (low, high) in SENSOR_VALID_RANGES.items():
        train_low, train_high = TRAINING_OBSERVED_RANGES[feature]
        assert low <= train_low and train_high <= high


# ---------------------------------------------------------------
# NaN and both infinities, in every field
# ---------------------------------------------------------------

@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize(
    "token, echoed",
    [("NaN", "nan"), ("Infinity", "inf"), ("-Infinity", "-inf")],
)
def test_non_finite_values_rejected_with_clean_422(
    client, inference_spy, field, token, echoed
):
    parts = [
        f'"{name}": {token if name == field else repr(value)}'
        for name, value in DEMO.items()
    ]
    response = post_raw(client, "{" + ", ".join(parts) + "}")

    assert response.status_code == 422
    error = response.json()["detail"][0]
    assert error["type"] == "finite_number"
    assert error["loc"] == ["body", field]
    assert error["input"] == echoed
    assert inference_spy == []


# ---------------------------------------------------------------
# Negative, out-of-range and malformed values
# ---------------------------------------------------------------

@pytest.mark.parametrize(
    "field, value",
    [
        ("humidity", -0.1),
        ("light", -1.0),
        ("light", -500.0),
        ("co2", -1.0),
        ("co2", -100.0),
        ("humidity_ratio", -0.001),
        ("temperature", -40.01),
        ("temperature", 80.01),
        ("humidity", 100.01),
        ("light", 65535.01),
        ("co2", 10000.01),
        ("co2", 1e9),
        ("light", 1e9),
        ("temperature", "abc"),
        ("co2", None),
    ],
)
def test_invalid_values_rejected_with_422(client, inference_spy, field, value):
    response = client.post(URL, json=payload(**{field: value}))
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", field]
    assert inference_spy == []


def test_missing_field_rejected(client, inference_spy):
    body = dict(DEMO)
    del body["co2"]
    assert client.post(URL, json=body).status_code == 422
    assert inference_spy == []


# ---------------------------------------------------------------
# Boundary values (accepted, never clipped)
# ---------------------------------------------------------------

@pytest.mark.parametrize(
    "temperature, humidity, light, co2",
    [
        (-40.0, 50.0, 400.0, 800.0),
        (80.0, 50.0, 400.0, 800.0),
        (21.0, 0.0, 400.0, 800.0),
        (21.0, 100.0, 400.0, 800.0),
        (21.0, 30.0, 0.0, 800.0),
        (21.0, 30.0, 65535.0, 800.0),
        (21.0, 30.0, 400.0, 0.0),
        (21.0, 30.0, 400.0, 10000.0),
    ],
)
def test_boundary_values_are_accepted(
    client, inference_spy, temperature, humidity, light, co2
):
    body = {
        "temperature": temperature,
        "humidity": humidity,
        "light": light,
        "co2": co2,
        "humidity_ratio": consistent_ratio(temperature, humidity),
    }
    response = client.post(URL, json=body)
    assert response.status_code == 200, response.json()
    assert len(inference_spy) == 1
    # The model received the exact values sent, not clipped ones
    sent = inference_spy[0].iloc[0].to_dict()
    assert sent == {
        "Temperature": temperature,
        "Humidity": humidity,
        "Light": light,
        "CO2": co2,
        "HumidityRatio": body["humidity_ratio"],
    }


# ---------------------------------------------------------------
# Humidity ratio consistency
# ---------------------------------------------------------------

@pytest.mark.parametrize(
    "humidity_ratio",
    [
        DEMO["humidity_ratio"] * 2,
        DEMO["humidity_ratio"] * 0.5,
        # Just outside the band: 85 kPa allows about x1.205 of the
        # sea-level ratio, 108.5 kPa about x0.925 (incl. 1 % margin).
        DEMO["humidity_ratio"] * 1.25,
        DEMO["humidity_ratio"] * 0.9,
        0.5,
        0.0,
    ],
)
def test_inconsistent_humidity_ratio_rejected_with_400(
    client, inference_spy, humidity_ratio
):
    response = client.post(URL, json=payload(humidity_ratio=humidity_ratio))
    assert response.status_code == 400
    assert "inconsistent" in response.json()["detail"]
    assert inference_spy == []


@pytest.mark.parametrize("pressure", [86000.0, 95000.0, 101325.0, 108000.0])
def test_humidity_ratio_accepted_across_plausible_pressures(
    client, pressure
):
    ratio = consistent_ratio(DEMO["temperature"], DEMO["humidity"], pressure)
    response = client.post(URL, json=payload(humidity_ratio=ratio))
    assert response.status_code == 200


def test_zero_humidity_with_zero_ratio_is_consistent(client):
    response = client.post(
        URL, json=payload(humidity=0.0, humidity_ratio=0.0)
    )
    assert response.status_code == 200


# ---------------------------------------------------------------
# Service layer rejects invalid input on its own (direct callers)
# ---------------------------------------------------------------

@pytest.mark.parametrize(
    "changes",
    [
        {"temperature": float("nan")},
        {"light": float("inf")},
        {"co2": float("-inf")},
        {"light": -1.0},
        {"co2": 20000.0},
        {"humidity_ratio": -0.001},
        {"humidity_ratio": 0.05},
        {"temperature": "warm"},
    ],
)
def test_service_rejects_invalid_input_before_inference(inference_spy, changes):
    with pytest.raises(ValueError):
        main.occupancy_service.predict(**payload(**changes))
    assert inference_spy == []
