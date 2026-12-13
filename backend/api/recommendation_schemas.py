"""Query and response models for GET /api/v1/energy/recommendations.

Recommendation only: the response never controls an appliance
(automatic_control is always false). Query rules (HTTP 422 when broken):
device_id is required and follows the telemetry device ID rule; unknown
parameters are rejected; repeated parameters are rejected in
backend/main.py.
"""

from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from backend.api.telemetry_schemas import DEVICE_ID_PATTERN

Source = Literal["esp32", "simulated", "dataset"]
SourceLabel = Optional[Literal["esp32", "simulated", "dataset", "mixed"]]
ApplianceName = Literal["Fan", "LED"]
RuleId = Literal["R1_FAN_UNOCCUPIED", "R2_LED_UNOCCUPIED"]


class RecommendationQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_id: str = Field(..., pattern=DEVICE_ID_PATTERN,
                           description="Device to evaluate (required)")


class LatestReading(BaseModel):
    received_at: str
    age_seconds: float
    sequence: Optional[int]
    source: Source
    occupancy_status: Optional[Literal["Occupied", "Unoccupied"]]
    occupied_probability: Optional[float]


class Evidence(BaseModel):
    window_seconds: float
    unoccupied_duration_seconds: float
    supporting_readings: int
    occupancy_coverage_percent: float
    lowest_unoccupied_probability: Optional[float]
    required_unoccupied_probability: float
    latest_supporting_reading_at: str
    sources: List[Source]
    source_label: SourceLabel


class Recommendation(Evidence):
    appliance_name: ApplianceName
    recommendation: Literal["switch_off"]
    rule_id: RuleId
    current_state: Literal["ON"]
    current_power_w: float
    current_occupancy_status: Literal["Unoccupied"]
    current_unoccupied_probability: float
    reason: str
    potential_saving_wh_per_hour: float
    saving_type: Literal["estimated_potential"]
    limitations: List[str]


class Reason(BaseModel):
    code: str
    message: str


class Suppression(BaseModel):
    appliance_name: ApplianceName
    rule_id: RuleId
    reasons: List[Reason]
    evidence: Optional[Evidence]


class RecommendationResponse(BaseModel):
    success: bool
    device_id: str
    evaluated_at: str
    automatic_control: Literal[False]
    telemetry_status: Literal["fresh", "stale", "no_readings",
                              "inconsistent", "too_many_readings"]
    latest_reading: Optional[LatestReading]
    source_label: SourceLabel
    policy: Dict[str, float]
    recommendations: List[Recommendation]
    suppressed: List[Suppression]
