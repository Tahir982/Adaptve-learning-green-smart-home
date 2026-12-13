"""Query and response models for the read-only appliance energy endpoints.

    GET /api/v1/energy/summary
    GET /api/v1/energy/history

Energy is calculated from stored Fan and LED power readings by
backend/services/energy_calculation.py (Task 15B). These endpoints do not
use the UCI whole-house energy forecasting model.

Query rules (HTTP 422 when broken), the same as the history endpoints:
* device_id is required and follows the telemetry device ID rule.
* start_time / end_time: ISO 8601 with a time zone (see
  history_schemas.parse_query_timestamp). start_time is inclusive,
  end_time exclusive. end_time defaults to the time of the request;
  start_time defaults to 24 hours before end_time. At most 31 days.
* bucket (history): exactly "15m", "1h" or "1d".
* appliance_name (history): exactly "Fan" or "LED"; both when omitted.
* limit 1 to 1000 (default 100), offset 0 to 1,000,000 (default 0),
  digits only.
* Unknown parameters are rejected; repeated parameters are rejected in
  backend/main.py.
"""

from datetime import timedelta
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from backend.api.history_schemas import (
    DEFAULT_LIMIT, Limit, Offset, QueryTimestamp)
from backend.api.telemetry_schemas import DEVICE_ID_PATTERN

DEFAULT_PERIOD = timedelta(hours=24)
MAX_PERIOD = timedelta(days=31)

BUCKETS = ("15m", "1h", "1d")


class _Query(BaseModel):
    # Unknown query parameters are rejected (HTTP 422)
    model_config = ConfigDict(extra="forbid")


class EnergySummaryQuery(_Query):
    device_id: str = Field(..., pattern=DEVICE_ID_PATTERN,
                           description="Device to read (required)")
    start_time: Optional[QueryTimestamp] = Field(
        None, description="Inclusive; ISO 8601 with a time zone. "
                          "Defaults to 24 hours before end_time")
    end_time: Optional[QueryTimestamp] = Field(
        None, description="Exclusive; defaults to the time of the "
                          "request, which the response returns")


class EnergyHistoryQuery(EnergySummaryQuery):
    bucket: Literal["15m", "1h", "1d"] = Field(
        ..., description="15m and 1h: UTC-aligned; 1d: Asia/Karachi "
                         "calendar days")
    appliance_name: Optional[Literal["Fan", "LED"]] = Field(
        None, description="Fan or LED; both plus their total when omitted")
    limit: Limit = DEFAULT_LIMIT
    offset: Offset = 0


# ------------------------------------------------------------------
# Responses
# ------------------------------------------------------------------

Source = Literal["esp32", "simulated", "dataset"]
SourceLabel = Optional[Literal["esp32", "simulated", "dataset", "mixed"]]


class EnergyPeriod(BaseModel):
    start_time: str
    end_time: str
    start_time_defaulted: bool
    end_time_defaulted: bool
    seconds: float


class LatestReading(BaseModel):
    received_at: str
    state: Literal["ON", "OFF"]
    power_w: float
    source: Source
    age_seconds: float


class _Energy(BaseModel):
    energy_wh: float
    energy_kwh: float
    average_power_w: Optional[float]
    measured_seconds: float
    unmeasured_seconds: float
    coverage_percent: Optional[float]
    energy_wh_by_source: Dict[str, float]


class ApplianceEnergySummary(_Energy):
    readings_in_period: int
    capped_gaps: int
    duplicate_readings: int
    missing_sequence_numbers: int
    sources: List[Source]
    source_label: SourceLabel
    current_power_w: Optional[float]
    latest_reading: Optional[LatestReading]


class CombinedEnergy(BaseModel):
    energy_wh: float
    energy_kwh: float
    energy_wh_by_source: Dict[str, float]
    lowest_coverage_percent: Optional[float]


class EnergySummaryResponse(BaseModel):
    success: bool
    device_id: str
    period: EnergyPeriod
    max_gap_seconds: float
    sources: List[Source]
    source_label: SourceLabel
    appliances: Dict[Literal["Fan", "LED"], ApplianceEnergySummary]
    combined: CombinedEnergy


class EnergyHistoryFilters(BaseModel):
    bucket: Literal["15m", "1h", "1d"]
    appliance_name: Optional[Literal["Fan", "LED"]]


class BucketEnergy(_Energy):
    pass


class EnergyBucket(BaseModel):
    bucket_start: str
    bucket_end: str
    local_date: Optional[str]
    period_start: str
    period_end: str
    is_partial: bool
    appliances: Dict[Literal["Fan", "LED"], BucketEnergy]
    combined: Optional[CombinedEnergy]


class EnergyPagination(BaseModel):
    limit: int
    offset: int
    returned: int
    total: int
    has_more: bool


class EnergyHistoryResponse(BaseModel):
    success: bool
    device_id: str
    period: EnergyPeriod
    max_gap_seconds: float
    timezone: Literal["UTC", "Asia/Karachi"]
    filters: EnergyHistoryFilters
    pagination: EnergyPagination
    items: List[EnergyBucket]
