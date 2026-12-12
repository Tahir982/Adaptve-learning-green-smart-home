
import logging
import math
import numbers
from pathlib import Path

import joblib
import pandas as pd

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parents[2]

MODEL_PATH = (
    BASE_DIR
    / "ai_models"
    / "energy_demand_estimation"
    / "models"
    / "energy_forecasting_model.pkl"
)

# ------------------------------------------------------------------
# INPUT VALIDATION
#
# Feature meanings come from src/09_create_forecasting_data.py:
#   energy_current, energy_lag_1/2/3/6: energy (Wh) used in one 10-minute
#       interval, now and 1, 2, 3 and 6 intervals earlier
#   energy_rolling_mean_3: mean of current, lag 1 and lag 2
#   energy_rolling_mean_6: mean of current and the 5 previous intervals
#       (lags 1 to 5; lags 4 and 5 are not model inputs)
#   time_sin, time_cos: time of day of the NEXT interval on the unit
#       circle, sin/cos(2*pi*minutes/1440)
#   next_day_of_week: weekday of the next interval, 0=Monday .. 6=Sunday
#   next_is_weekend: 1 if next_day_of_week is 5 or 6, else 0
#
# Three different things are recorded here. Do not confuse them.
#
# 1. PHYSICAL / MATHEMATICAL VALIDITY (readings that break these are
#    REJECTED):
#    - All values finite.
#    - Energy and rolling means >= 0: consumed energy cannot be negative.
#      No upper limit: the meter and appliance ratings are not finalised,
#      so no maximum can be justified yet.
#    - time_sin, time_cos in [-1, 1], and the pair on the unit circle:
#      |sqrt(sin^2 + cos^2) - 1| <= UNIT_CIRCLE_TOLERANCE. 1e-3 accepts
#      values rounded to 3 decimal places (worst case radial error
#      sqrt(2) * 0.0005 = 0.00071).
#    - next_day_of_week an integer 0..6; next_is_weekend 0 or 1, and
#      equal to 1 exactly when next_day_of_week is 5 or 6.
#    - energy_rolling_mean_3 equal to mean(current, lag_1, lag_2), and
#      energy_rolling_mean_6 >= (current + lag_1 + lag_2 + lag_3) / 6,
#      because lags 4 and 5 are non-negative. ENERGY_ROUNDING_TOLERANCE_WH
#      (0.01 Wh) accepts values rounded to 2 decimal places.
#    Every row of the train, validation and test feature files satisfies
#    all of these (largest unit-circle error 1.1e-16, largest
#    rolling_mean_3 error 1.1e-13, no weekday/weekend mismatch).
#
# 2. TRAINING OBSERVED RANGES: min/max of the data the saved model was
#    fitted on (history_only train + validation, 16,768 rows, UCI
#    whole-house "Appliances" energy). For reference only; NOT used for
#    rejection.
#
# 3. MODEL RELIABILITY OUTSIDE THE TRAINING DISTRIBUTION: valid inputs
#    outside the observed ranges are accepted, but gradient-boosted trees
#    cannot extrapolate: beyond the observed range the prediction stays
#    flat (for example, current energy 0, 2 and 9.5 Wh all forecast
#    36.32 Wh). Such forecasts are not reliable.
# ------------------------------------------------------------------

ENERGY_FEATURES = [
    "energy_current",
    "energy_lag_1",
    "energy_lag_2",
    "energy_lag_3",
    "energy_lag_6",
    "energy_rolling_mean_3",
    "energy_rolling_mean_6"
]

TIME_FEATURES = ["time_sin", "time_cos"]

INTEGER_FEATURES = {
    "next_day_of_week": (0, 6),
    "next_is_weekend": (0, 1)
}

UNIT_CIRCLE_TOLERANCE = 1e-3
ENERGY_ROUNDING_TOLERANCE_WH = 0.01

TRAINING_OBSERVED_RANGES = {
    "energy_current": (10.0, 1080.0),
    "energy_lag_1": (10.0, 1080.0),
    "energy_lag_2": (10.0, 1080.0),
    "energy_lag_3": (10.0, 1080.0),
    "energy_lag_6": (10.0, 1080.0),
    "energy_rolling_mean_3": (16.666666666666668, 850.0),
    "energy_rolling_mean_6": (26.666666666666668, 720.0),
    "time_sin": (-1.0, 1.0),
    "time_cos": (-1.0, 1.0),
    "next_day_of_week": (0, 6),
    "next_is_weekend": (0, 1)
}


def _energy_tolerance(reference):
    # Absolute rounding tolerance, plus a tiny relative part for very
    # large finite values where float rounding exceeds 0.01 Wh.
    return ENERGY_ROUNDING_TOLERANCE_WH + 1e-9 * abs(reference)


def validate_energy_inputs(input_values):
    """Return validated inputs, or raise ValueError.

    Runs before model inference, so an invalid request never reaches
    the model. Invalid values are rejected, never clipped.
    """
    validated = {}

    for feature in ENERGY_FEATURES + TIME_FEATURES:

        value = input_values[feature]

        # Python or NumPy numbers only; text and booleans are rejected
        if isinstance(value, bool) or not isinstance(value, numbers.Real):
            raise ValueError(f"{feature} must be a number.")

        value = float(value)

        if not math.isfinite(value):
            raise ValueError(f"{feature} must be a finite number.")

        if feature in ENERGY_FEATURES and value < 0:
            raise ValueError(f"{feature} cannot be negative.")

        if feature in TIME_FEATURES and not -1.0 <= value <= 1.0:
            raise ValueError(f"{feature} must be between -1 and 1.")

        validated[feature] = value

    for feature, (low, high) in INTEGER_FEATURES.items():

        value = input_values[feature]

        if isinstance(value, bool) or not isinstance(value, numbers.Real):
            raise ValueError(f"{feature} must be an integer.")

        number = float(value)

        if not math.isfinite(number) or not number.is_integer():
            raise ValueError(f"{feature} must be an integer.")

        number = int(number)

        if not low <= number <= high:
            raise ValueError(
                f"{feature} must be between {low} and {high}."
            )

        validated[feature] = number

    radius = math.hypot(validated["time_sin"], validated["time_cos"])

    if abs(radius - 1.0) > UNIT_CIRCLE_TOLERANCE:
        raise ValueError(
            "time_sin and time_cos are not a valid time encoding: "
            f"sin^2 + cos^2 must equal 1 (radius {radius:.6f}, "
            f"tolerance {UNIT_CIRCLE_TOLERANCE})."
        )

    expected_weekend = int(validated["next_day_of_week"] >= 5)

    if validated["next_is_weekend"] != expected_weekend:
        raise ValueError(
            f"next_is_weekend must be {expected_weekend} when "
            f"next_day_of_week is {validated['next_day_of_week']} "
            "(5 and 6 are the weekend)."
        )

    # Divide before adding so very large finite values cannot overflow.
    expected_mean_3 = (
        validated["energy_current"] / 3
        + validated["energy_lag_1"] / 3
        + validated["energy_lag_2"] / 3
    )

    if abs(
        validated["energy_rolling_mean_3"] - expected_mean_3
    ) > _energy_tolerance(expected_mean_3):
        raise ValueError(
            "energy_rolling_mean_3 must equal the mean of "
            "energy_current, energy_lag_1 and energy_lag_2 "
            f"({expected_mean_3:.6f})."
        )

    minimum_mean_6 = (
        validated["energy_current"] / 6
        + validated["energy_lag_1"] / 6
        + validated["energy_lag_2"] / 6
        + validated["energy_lag_3"] / 6
    )

    if (
        validated["energy_rolling_mean_6"]
        < minimum_mean_6 - _energy_tolerance(minimum_mean_6)
    ):
        raise ValueError(
            "energy_rolling_mean_6 cannot be less than "
            "(energy_current + lag_1 + lag_2 + lag_3) / 6 "
            f"({minimum_mean_6:.6f}), because the other readings in "
            "its window cannot be negative."
        )

    return validated


class EnergyForecastingService:

    def __init__(self):

        if not MODEL_PATH.exists():
            raise FileNotFoundError(
                f"Energy model not found: {MODEL_PATH}"
            )

        artifact = joblib.load(MODEL_PATH)

        self.model = artifact["model"]
        self.features = artifact["features"]
        self.prediction_horizon_minutes = artifact[
            "prediction_horizon_minutes"
        ]
        self.validation_mae = artifact["validation_mae"]

        if list(self.model.feature_names_in_) != self.features:
            raise ValueError("Energy model feature mismatch.")

        logger.info(
            "Energy forecasting model loaded: %s (%d features, "
            "%s-minute horizon)",
            MODEL_PATH.name,
            len(self.features),
            self.prediction_horizon_minutes
        )

    def predict(self, input_values):

        if set(input_values.keys()) != set(self.features):
            raise ValueError("Energy input features do not match model.")

        # Reject invalid inputs before the model is used
        input_values = validate_energy_inputs(input_values)

        input_data = pd.DataFrame(
            [[input_values[feature] for feature in self.features]],
            columns=self.features
        )

        prediction = float(self.model.predict(input_data)[0])

        return {
            "predicted_energy": prediction,
            "prediction_horizon_minutes": self.prediction_horizon_minutes,
            "model_name": "HistGradientBoostingRegressor",
            "validation_mae": self.validation_mae
        }
