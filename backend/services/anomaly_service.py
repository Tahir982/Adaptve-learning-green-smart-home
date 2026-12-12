from pathlib import Path
from collections import deque
from threading import Lock
import logging
import math

import joblib
import pandas as pd

logger = logging.getLogger(__name__)

# Project root directory
BASE_DIR = Path(__file__).resolve().parents[2]

MODEL_DIR = (
    BASE_DIR
    / "ai_models"
    / "appliance_anomaly_detection"
    / "models"
)

FEATURES = [
    "power_w",
    "power_lag_1",
    "rolling_mean_5_on",
    "power_change_same_state",
    "state"
]

# Upper plausibility limit (watts) for a single power reading.
# Set well above the highest injected anomaly in the training and
# evaluation data (Fan ~106 W, LED ~37 W) so genuine high-consumption
# anomalies are still scored by the model. Readings above these limits
# are treated as sensor or transmission faults and rejected.
# Override by passing max_power_w to AnomalyDetectionService.
DEFAULT_MAX_POWER_W = {
    "Fan": 250.0,
    "LED": 100.0
}


def _new_history():
    """Empty per-appliance history, as after a reset."""
    return {
        "previous_power": None,
        "previous_state": None,
        "recent_on_power": deque(maxlen=5)
    }


def _apply_reading(appliance_history, power_w, state):
    """Add a scored reading to a history (in place)."""
    appliance_history["previous_power"] = power_w
    appliance_history["previous_state"] = state
    appliance_history["recent_on_power"].append(
        power_w if state == 1 else None
    )


def _copy_history(appliance_history):
    return {
        "previous_power": appliance_history["previous_power"],
        "previous_state": appliance_history["previous_state"],
        "recent_on_power": deque(
            appliance_history["recent_on_power"], maxlen=5
        )
    }


class AnomalyDetectionService:

    def __init__(self, max_power_w=None):

        self.models = {}
        self.thresholds = {}

        limits = dict(
            DEFAULT_MAX_POWER_W
            if max_power_w is None
            else max_power_w
        )

        for appliance in ["Fan", "LED"]:

            limit = limits.get(appliance)

            if (
                limit is None
                or not math.isfinite(float(limit))
                or float(limit) <= 0
            ):
                raise ValueError(
                    f"Invalid maximum power limit for {appliance}."
                )

            limits[appliance] = float(limit)

        self.max_power_w = limits

        # Separate history for Fan and LED
        self.history = {
            "Fan": _new_history(),
            "LED": _new_history()
        }

        # Telemetry: device_id -> {"Fan": history, "LED": history}
        self.device_history = {}

        self.lock = Lock()

        self._load_models()
        self._load_thresholds()

    def _load_models(self):

        for appliance in ["Fan", "LED"]:

            model_path = MODEL_DIR / (
                f"{appliance.lower()}_state_aware_isolation_forest.pkl"
            )

            if not model_path.exists():
                raise FileNotFoundError(
                    f"Model not found: {model_path}"
                )

            model = joblib.load(model_path)

            if list(model.feature_names_in_) != FEATURES:
                raise ValueError(
                    f"{appliance} model feature mismatch."
                )

            self.models[appliance] = model

            logger.info(
                "%s anomaly model loaded: %s", appliance, model_path.name
            )

    def _load_thresholds(self):

        threshold_path = MODEL_DIR / "state_aware_thresholds.csv"

        if not threshold_path.exists():
            raise FileNotFoundError(
                f"Threshold file not found: {threshold_path}"
            )

        threshold_df = pd.read_csv(threshold_path)

        required_columns = {"appliance", "threshold"}

        if not required_columns.issubset(threshold_df.columns):
            raise ValueError("Invalid threshold CSV structure.")

        for appliance in ["Fan", "LED"]:

            rows = threshold_df[
                threshold_df["appliance"] == appliance
            ]

            if len(rows) != 1:
                raise ValueError(
                    f"Expected exactly one threshold for {appliance}."
                )

            threshold = float(rows.iloc[0]["threshold"])

            if not math.isfinite(threshold):
                raise ValueError(
                    f"Invalid threshold for {appliance}."
                )

            self.thresholds[appliance] = threshold

        logger.info(
            "Anomaly thresholds loaded from %s: Fan %.4f, LED %.4f",
            threshold_path.name,
            self.thresholds["Fan"],
            self.thresholds["LED"]
        )

    def predict(self, appliance, power_w, state):
        """Score a live reading against, and then add it to, the shared
        history for this appliance."""

        power_w, state = self._validate_reading(appliance, power_w, state)

        with self.lock:

            appliance_history = self.history[appliance]

            result = self._score_reading(
                appliance, power_w, state, appliance_history
            )

            # Update history after successful prediction
            _apply_reading(appliance_history, power_w, state)

            return result

    # --------------------------------------------------------------
    # Device-specific history (telemetry)
    #
    # Separate from self.history, which /api/anomaly/predict and
    # /api/anomaly/reset use and which is unchanged. Each device has its
    # own Fan/LED history, so devices never influence each other.
    #
    # Two steps, so the caller can store results in the database first:
    #   1. score_device_readings() scores readings against a COPY of the
    #      device's history and returns the would-be new history;
    #   2. commit_device_history() makes it current, only after the
    #      database transaction has succeeded.
    # If the database write fails, step 2 is skipped and the history
    # stays exactly as it was. The caller must serialize steps 1-2 per
    # device (the telemetry service holds a per-device lock).
    # --------------------------------------------------------------

    def score_device_readings(self, device_id, readings):
        """Score {appliance: (power_w, state)} for one device without
        changing any stored history.

        Returns (results, new_history): results per appliance (same
        format as predict()), and the history to pass to
        commit_device_history() once the results have been saved.
        """
        validated = {
            appliance: self._validate_reading(appliance, power_w, state)
            for appliance, (power_w, state) in readings.items()
        }

        with self.lock:
            current = self.device_history.get(device_id)
            new_history = {
                appliance: (
                    _copy_history(current[appliance])
                    if current is not None else _new_history()
                )
                for appliance in ["Fan", "LED"]
            }

        results = {}
        for appliance, (power_w, state) in validated.items():
            results[appliance] = self._score_reading(
                appliance, power_w, state, new_history[appliance]
            )
            _apply_reading(new_history[appliance], power_w, state)

        return results, new_history

    def commit_device_history(self, device_id, new_history):
        with self.lock:
            self.device_history[device_id] = new_history

    def device_history_snapshot(self, device_id):
        """Copy of a device's history (None if the device has none)."""
        with self.lock:
            current = self.device_history.get(device_id)
            if current is None:
                return None
            return {
                appliance: _copy_history(history)
                for appliance, history in current.items()
            }

    def clear_device_history(self, device_id=None):
        """Forget one device's history, or every device's."""
        with self.lock:
            if device_id is None:
                self.device_history.clear()
            else:
                self.device_history.pop(device_id, None)

    def predict_isolated(self, appliance, power_w, state):
        """Score one demonstration reading with a fresh, empty history.

        Gives the same result as resetting and then calling predict(),
        but never reads, locks or modifies the shared live history.
        The temporary history is discarded after the call.
        """

        power_w, state = self._validate_reading(appliance, power_w, state)

        return self._score_reading(
            appliance, power_w, state, _new_history()
        )

    def _validate_reading(self, appliance, power_w, state):

        # Validate appliance
        if appliance not in ["Fan", "LED"]:
            raise ValueError(
                "Appliance must be 'Fan' or 'LED'."
            )

        # Validate power. All checks run before the history lock, so a
        # rejected reading can never enter or alter the stored history.
        try:
            power_w = float(power_w)
        except (TypeError, ValueError):
            raise ValueError("Power must be a number.")

        if not math.isfinite(power_w) or power_w < 0:
            raise ValueError(
                "Power must be a finite, non-negative number."
            )

        max_power = self.max_power_w[appliance]

        if power_w > max_power:
            raise ValueError(
                f"{appliance} power {power_w} W exceeds the plausible "
                f"maximum of {max_power} W; reading rejected."
            )

        # Validate commanded state
        if state not in [0, 1, False, True]:
            raise ValueError("State must be 0 (OFF) or 1 (ON).")

        state = int(state)

        return power_w, state

    def _score_reading(self, appliance, power_w, state, appliance_history):
        """Build features from the given history and score the reading.
        Does not modify the history."""

        previous_power = appliance_history["previous_power"]
        previous_state = appliance_history["previous_state"]

        # First observation handling
        if previous_power is None:
            power_lag_1 = power_w
            state_lag_1 = state
        else:
            power_lag_1 = previous_power
            state_lag_1 = previous_state

        # Detect state transition
        state_transition = int(state != state_lag_1)

        # Ignore power changes caused by state transitions
        power_change = power_w - power_lag_1

        if state_transition == 1:
            power_change_same_state = 0
        else:
            power_change_same_state = power_change

        # Reproduce training's five-row rolling window
        recent_values = list(
            appliance_history["recent_on_power"]
        )

        if state == 1:
            recent_values.append(power_w)
        else:
            recent_values.append(None)

        valid_on_values = [
            value for value in recent_values[-5:]
            if value is not None
        ]

        rolling_mean_5_on = (
            sum(valid_on_values) / len(valid_on_values)
            if valid_on_values else 0
        )

        # Construct features in exact training order
        input_data = pd.DataFrame(
            [[
                power_w,
                power_lag_1,
                rolling_mean_5_on,
                power_change_same_state,
                state
            ]],
            columns=FEATURES
        )

        # Calculate anomaly score
        model = self.models[appliance]

        anomaly_score = float(
            -model.decision_function(input_data)[0]
        )

        threshold = self.thresholds[appliance]

        is_anomaly = anomaly_score >= threshold

        return {
            "appliance": appliance,
            "power_w": power_w,
            "state": state,
            "anomaly_score": anomaly_score,
            "threshold": threshold,
            "status": (
                "Anomaly" if is_anomaly else "Normal"
            ),
            "is_anomaly": bool(is_anomaly),
            "features": {
                "power_w": power_w,
                "power_lag_1": power_lag_1,
                "rolling_mean_5_on": rolling_mean_5_on,
                "power_change_same_state": power_change_same_state,
                "state": state
            }
        }

    def reset_history(self, appliance=None):

        with self.lock:

            appliances = (
                [appliance]
                if appliance is not None
                else ["Fan", "LED"]
            )

            for name in appliances:

                if name not in self.history:
                    raise ValueError(
                        "Appliance must be 'Fan' or 'LED'."
                    )

                self.history[name] = _new_history()

        return True
