"""Request and response models for POST /api/v1/telemetry.

Request example:

    {
      "device_id": "esp32-room-01",
      "sequence": 42,
      "timestamp": "2026-12-12T10:15:00+05:00",
      "environment": {"temperature": 21.8, "humidity": 31.1,
                      "light": 437.3, "co2": 1029.7},
      "appliances": {"Fan": {"state": 1, "power_w": 45.2},
                     "LED": {"state": 1, "power_w": 11.9}}
    }

Rules:
* Unknown fields are rejected (HTTP 422). In particular the client
  cannot send "source", "device_type" or "humidity_ratio": the server
  decides the source from the key used, and calculates the humidity
  ratio itself.
* Numbers must be JSON numbers (not strings or booleans) and finite.
* Sensor ranges are the occupancy service's SENSOR_VALID_RANGES.
* Power limits are the anomaly service's DEFAULT_MAX_POWER_W.
* timestamp is optional (a device without a clock may omit it). When
  given it must be an ISO-8601 string with a time zone; it is stored
  in UTC. The server's receive time is always recorded.
"""

from datetime import datetime, timedelta, timezone
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.services.anomaly_service import DEFAULT_MAX_POWER_W
from backend.services.occupancy_service import SENSOR_VALID_RANGES

# Letters, digits, "-", "_" and "."; must start with a letter or digit;
# at most 64 characters (the devices table allows 64).
DEVICE_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"

# Largest sequence number SQLite can store (signed 64-bit integer)
MAX_SEQUENCE = 2**63 - 1

# A device clock before this date has not been set (an ESP32 without
# NTP starts in 1970). A clock more than MAX_CLOCK_AHEAD in the future
# is wrong too.
EARLIEST_TIMESTAMP = datetime(2020, 1, 1, tzinfo=timezone.utc)
MAX_CLOCK_AHEAD = timedelta(minutes=5)


def _sensor_field(feature, description):
    low, high = SENSOR_VALID_RANGES[feature]
    return Field(..., ge=low, le=high, allow_inf_nan=False, strict=True,
                 description=f"{description} ({low} to {high})")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EnvironmentReading(_Strict):
    temperature: float = _sensor_field("Temperature", "degC")
    humidity: float = _sensor_field("Humidity", "relative humidity, %")
    light: float = _sensor_field("Light", "lux")
    co2: float = _sensor_field("CO2", "ppm")


def _power_field(appliance):
    limit = DEFAULT_MAX_POWER_W[appliance]
    return Field(..., ge=0, le=limit, allow_inf_nan=False, strict=True,
                 description=f"Measured power in watts (0 to {limit})")


_STATE_FIELD = Field(..., ge=0, le=1, strict=True,
                     description="Commanded state: 0 = OFF, 1 = ON")


class FanReading(_Strict):
    state: int = _STATE_FIELD
    power_w: float = _power_field("Fan")


class LedReading(_Strict):
    state: int = _STATE_FIELD
    power_w: float = _power_field("LED")


class ApplianceReadings(_Strict):
    # Both appliances are required in this prototype
    Fan: FanReading
    LED: LedReading


class TelemetryRequest(_Strict):
    device_id: str = Field(..., pattern=DEVICE_ID_PATTERN, strict=True,
                           description="Device identifier")
    sequence: int = Field(..., ge=0, le=MAX_SEQUENCE, strict=True,
                          description="Per-device message counter; a "
                                      "repeated value is a duplicate")
    timestamp: Optional[datetime] = Field(
        None, description="Device time, ISO-8601 with a time zone"
    )
    environment: EnvironmentReading
    appliances: ApplianceReadings

    @field_validator("timestamp", mode="before")
    @classmethod
    def _timestamp_must_be_text(cls, value):
        # Pydantic would otherwise also accept numbers (Unix time)
        if value is not None and not isinstance(value, str):
            raise ValueError("timestamp must be an ISO-8601 string")
        return value

    @field_validator("timestamp")
    @classmethod
    def _timestamp_must_be_plausible(cls, value):
        if value is None:
            return value
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamp must include a time zone, "
                             "for example Z or +05:00")
        value = value.astimezone(timezone.utc)
        if value < EARLIEST_TIMESTAMP:
            raise ValueError("timestamp is before 2020-01-01; the device "
                             "clock is probably not set")
        if value > datetime.now(timezone.utc) + MAX_CLOCK_AHEAD:
            raise ValueError("timestamp is more than 5 minutes in the "
                             "future")
        return value


# ------------------------------------------------------------------
# Response
# ------------------------------------------------------------------

class OccupancyResult(BaseModel):
    status: str
    occupancy_probability: float
    threshold: float
    confidence_percentage: float
    humidity_ratio: float = Field(
        description="Calculated by the server from temperature and "
                    "humidity (Buck formula, 101325 Pa)"
    )
    model_name: str


class ApplianceResult(BaseModel):
    appliance: str
    state: int
    power_w: float
    anomaly_score: float
    threshold: float
    status: str
    is_anomaly: bool
    anomaly_event_id: Optional[int] = Field(
        description="Stored anomaly event, or null when Normal"
    )


class ApplianceResults(BaseModel):
    Fan: ApplianceResult
    LED: ApplianceResult


class RecordsPersisted(BaseModel):
    devices_registered: int
    sensor_readings: int
    occupancy_predictions: int
    appliance_readings: int
    anomaly_events: int
    total: int


class TelemetryResponse(BaseModel):
    success: bool
    device_id: str
    sequence: int
    source: str = Field(description="Decided by the server from the key: "
                                    "esp32 or simulated")
    received_at: str = Field(description="Server receive time, UTC")
    device_timestamp: Optional[str] = Field(
        description="Device time converted to UTC, or null"
    )
    occupancy: OccupancyResult
    appliances: ApplianceResults
    records_persisted: RecordsPersisted
