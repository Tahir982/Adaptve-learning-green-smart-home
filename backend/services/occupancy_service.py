
import logging
import math
from pathlib import Path

import joblib
import pandas as pd

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parents[2]

MODEL_PATH = (
    BASE_DIR
    / "ai_models"
    / "occupancy_prediction"
    / "models"
    / "occupancy_random_forest.pkl"
)

# ------------------------------------------------------------------
# INPUT VALIDATION
#
# Two different kinds of range are recorded here. Do not confuse them.
#
# 1. SENSOR_VALID_RANGES: readings outside these are REJECTED.
#    Each bound is either a physical limit or the full-scale range of
#    the sensor class assumed for the planned ESP32 prototype (the
#    hardware has not been purchased, so these are assumptions):
#      Temperature  -40 to 80 degC   DHT22/AM2302 operating range
#      Humidity       0 to 100 %RH   physical definition of relative humidity
#      Light          0 to 65535 lux BH1750 16-bit full scale
#      CO2            0 to 10000 ppm conservative software ceiling (see note)
#    CO2 note: the Sensirion SCD30 (an example NDIR sensor) reports
#    0 to 40,000 ppm over I2C/UART, but its accuracy is only specified
#    for 400 to 10,000 ppm. The 10,000 ppm ceiling is therefore a
#    conservative design choice that keeps accepted readings within
#    that specified-accuracy range; it is not the sensor's physical
#    maximum.
#    Negative light, CO2 and humidity are physically impossible.
#    HumidityRatio has no sensor of its own; it is derived from
#    temperature and humidity, so it is checked for consistency instead.
#
# 2. TRAINING_OBSERVED_RANGES: min/max of datatraining.txt, the data
#    the saved model was fitted on. Values outside these are ACCEPTED,
#    because they can be genuine readings, but a Random Forest cannot
#    extrapolate beyond them, so such predictions are less reliable.
#    For reference only; not used for rejection.
# ------------------------------------------------------------------

SENSOR_VALID_RANGES = {
    "Temperature": (-40.0, 80.0),
    "Humidity": (0.0, 100.0),
    "Light": (0.0, 65535.0),
    "CO2": (0.0, 10000.0)
}

TRAINING_OBSERVED_RANGES = {
    "Temperature": (19.0, 23.18),
    "Humidity": (16.745, 39.1175),
    "Light": (0.0, 1546.333333333333),
    "CO2": (412.75, 2028.5),
    "HumidityRatio": (0.002674, 0.006476)
}

# HumidityRatio (kg water vapour per kg dry air) in the UCI dataset is
# derived from Temperature and Humidity: recomputing it with the Buck
# (1981) saturation vapour pressure at ~101.3 kPa reproduces all 20,560
# rows of the three data files to within 0.03 %. Station pressure is not
# measured, so the accepted band is the ratio computed at the two ends of
# a plausible pressure range (85 kPa, about 1,500 m altitude; 108.5 kPa,
# about the highest sea-level pressure on record), widened by 1 % for
# differences between saturation-pressure formulas.
PRESSURE_RANGE_PA = (85000.0, 108500.0)
HUMIDITY_RATIO_FORMULA_MARGIN = 0.01
HUMIDITY_RATIO_ABSOLUTE_TOLERANCE = 1e-6


def saturation_vapour_pressure_pa(temperature_c):
    # Buck (1981) equation, over liquid water
    return 611.21 * math.exp(
        (18.678 - temperature_c / 234.5)
        * (temperature_c / (257.14 + temperature_c))
    )


def humidity_ratio_bounds(temperature_c, relative_humidity):
    vapour_pressure = (
        relative_humidity / 100.0
        * saturation_vapour_pressure_pa(temperature_c)
    )
    low_pressure, high_pressure = PRESSURE_RANGE_PA

    lowest = 0.621945 * vapour_pressure / (high_pressure - vapour_pressure)
    highest = 0.621945 * vapour_pressure / (low_pressure - vapour_pressure)

    return (
        lowest * (1 - HUMIDITY_RATIO_FORMULA_MARGIN)
        - HUMIDITY_RATIO_ABSOLUTE_TOLERANCE,
        highest * (1 + HUMIDITY_RATIO_FORMULA_MARGIN)
        + HUMIDITY_RATIO_ABSOLUTE_TOLERANCE
    )


# Pressure assumed when the server derives HumidityRatio for telemetry
# (standard sea-level pressure; ~101.3 kPa reproduces the UCI data, see
# above). Lies inside PRESSURE_RANGE_PA, so the result always passes
# the consistency check in validate_occupancy_inputs().
STANDARD_PRESSURE_PA = 101325.0


def humidity_ratio(temperature_c, relative_humidity,
                   pressure_pa=STANDARD_PRESSURE_PA):
    """HumidityRatio (kg water vapour / kg dry air) from temperature and
    relative humidity, with the same Buck (1981) formula and constant
    used by humidity_ratio_bounds()."""
    vapour_pressure = (
        relative_humidity / 100.0
        * saturation_vapour_pressure_pa(temperature_c)
    )
    return 0.621945 * vapour_pressure / (pressure_pa - vapour_pressure)


def validate_occupancy_inputs(input_values):
    """Return the inputs as floats, or raise ValueError.

    Runs before model inference, so an invalid reading never reaches
    the model. Out-of-range values are rejected, never clipped.
    """
    validated = {}

    for feature, value in input_values.items():

        try:
            value = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{feature} must be a number.")

        if not math.isfinite(value):
            raise ValueError(f"{feature} must be a finite number.")

        if feature in SENSOR_VALID_RANGES:
            low, high = SENSOR_VALID_RANGES[feature]
            if not low <= value <= high:
                raise ValueError(
                    f"{feature} {value} is outside the valid sensor "
                    f"range {low} to {high}."
                )

        validated[feature] = value

    if validated["HumidityRatio"] < 0:
        raise ValueError("HumidityRatio cannot be negative.")

    low, high = humidity_ratio_bounds(
        validated["Temperature"], validated["Humidity"]
    )

    if not low <= validated["HumidityRatio"] <= high:
        raise ValueError(
            f"HumidityRatio {validated['HumidityRatio']} is inconsistent "
            f"with Temperature {validated['Temperature']} and Humidity "
            f"{validated['Humidity']}; expected between {low:.6f} and "
            f"{high:.6f} kg/kg."
        )

    return validated


class OccupancyPredictionService:

    def __init__(self):
        if not MODEL_PATH.exists():
            raise FileNotFoundError(
                f"Occupancy model not found: {MODEL_PATH}"
            )

        artifact = joblib.load(MODEL_PATH)

        self.model = artifact["model"]
        self.features = artifact["features"]
        self.threshold = float(artifact["threshold"])

        expected_features = [
            "Temperature",
            "Humidity",
            "Light",
            "CO2",
            "HumidityRatio"
        ]

        if self.features != expected_features:
            raise ValueError("Occupancy model feature mismatch.")

        if 1 not in self.model.classes_:
            raise ValueError("Occupied class (1) not found.")

        logger.info(
            "Occupancy prediction model loaded: %s (threshold %.2f)",
            MODEL_PATH.name,
            self.threshold
        )

    def predict(self, temperature, humidity, light, co2, humidity_ratio):

        input_values = {
            "Temperature": temperature,
            "Humidity": humidity,
            "Light": light,
            "CO2": co2,
            "HumidityRatio": humidity_ratio
        }

        # Reject invalid readings before the model is used
        input_values = validate_occupancy_inputs(input_values)

        input_data = pd.DataFrame(
            [[input_values[feature] for feature in self.features]],
            columns=self.features
        )

        probabilities = self.model.predict_proba(input_data)[0]

        occupied_index = list(self.model.classes_).index(1)

        occupancy_probability = float(
            probabilities[occupied_index]
        )

        is_occupied = occupancy_probability >= self.threshold

        return {
            "status": (
                "Occupied" if is_occupied else "Unoccupied"
            ),
            "occupancy_probability": occupancy_probability,
            "threshold": self.threshold,
            "confidence_percentage": round(
                occupancy_probability * 100, 2
            )
        }
