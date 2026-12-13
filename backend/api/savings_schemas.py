"""Query and response models for GET /api/v1/energy/savings-simulation.

A hypothetical simulation (Task 15E) of the current Task 15D
recommendations; see backend/services/savings_service.py. Nothing is
switched or stored: automatic_control and stored are always false and
savings_type is always "simulated_potential".

Query rules (HTTP 422 when broken):
* device_id is required and follows the telemetry device ID rule.
* duration_minutes: optional, default 60; a whole number of minutes,
  1 to 1440, written with the digits 0-9 only.
* Nothing else is accepted: recommendations, power values and appliance
  states always come from the stored data. Unknown parameters are
  rejected; repeated parameters are rejected in backend/main.py.
"""

from typing import Annotated, List, Literal, Optional, Union

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from backend.api.history_schemas import _parse_whole_number
from backend.api.telemetry_schemas import DEVICE_ID_PATTERN
from backend.services.savings_simulation import (
    ASSUMPTIONS, MAX_DURATION_MINUTES, MIN_DURATION_MINUTES)

DEFAULT_DURATION_MINUTES = 60

DurationMinutes = Annotated[
    int, BeforeValidator(_parse_whole_number),
    Field(ge=MIN_DURATION_MINUTES, le=MAX_DURATION_MINUTES,
          description=f"Whole minutes, {MIN_DURATION_MINUTES} to "
                      f"{MAX_DURATION_MINUTES} (default "
                      f"{DEFAULT_DURATION_MINUTES})")
]


class SavingsSimulationQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_id: str = Field(..., pattern=DEVICE_ID_PATTERN,
                           description="Device to evaluate (required)")
    duration_minutes: DurationMinutes = DEFAULT_DURATION_MINUTES


SourceLabel = Optional[Literal["esp32", "simulated", "dataset", "mixed"]]
Status = Literal["simulated", "baseline_only_no_valid_recommendation",
                 "not_applicable_appliance_off", "not_simulated"]


class Energy(BaseModel):
    energy_wh: float
    energy_kwh: float


class ApplianceResult(BaseModel):
    appliance_name: Literal["Fan", "LED"]
    simulation_type: Literal["hypothetical"]
    source_label: Literal["simulated"]
    recommendation_source_label: SourceLabel
    rule_id: Optional[Literal["R1_FAN_UNOCCUPIED", "R2_LED_UNOCCUPIED"]]
    current_state: Literal["ON", "OFF"]
    assumed_power_w: float
    standby_power_w: float
    duration_minutes: int
    duration_seconds: float
    start: str
    end: str
    baseline: Optional[Energy]
    optimized: Optional[Energy]
    potential_savings: Optional[Energy]
    percentage_reduction: Optional[float]
    unavailable_reason: Optional[Union[str, List[str]]]
    status: Status


class Totals(BaseModel):
    baseline: Energy
    optimized: Energy
    potential_savings: Energy
    percentage_reduction: Optional[float]
    appliances_switched_off_hypothetically: List[Literal["Fan", "LED"]]


class NotSimulated(BaseModel):
    appliance_name: Literal["Fan", "LED"]
    reason: str
    recommendation_reasons: List[str]


class SavingsSimulationResponse(BaseModel):
    success: bool
    device_id: str
    recommendations_evaluated_at: str
    simulation_type: Literal["hypothetical"] = "hypothetical"
    status: Status
    source_label: Literal["simulated"] = "simulated"
    savings_type: Literal["simulated_potential"] = "simulated_potential"
    automatic_control: Literal[False] = False
    stored: Literal[False] = False
    duration_minutes: int
    # null only when no appliance could be simulated (status not_simulated)
    start: Optional[str] = None
    end: Optional[str] = None
    assumptions: List[str] = Field(default_factory=lambda: list(ASSUMPTIONS))
    appliances: List[ApplianceResult]
    totals: Optional[Totals]
    not_simulated: List[NotSimulated]
