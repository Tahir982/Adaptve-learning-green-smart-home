"""Query, path and response models for alert management.

    GET  /api/v1/alerts
    POST /api/v1/alerts/{event_id}/acknowledge

An alert is a stored anomaly event (table anomaly_events). Its ID is
the event's id: event_id, the same value as event_id in
GET /api/v1/history/anomalies.

Query rules for GET /api/v1/alerts (HTTP 422 when broken), shared with
the history endpoints (backend/api/history_schemas.py):
* device_id (optional): the telemetry device ID rule.
* appliance_name (optional): exactly "Fan" or "LED".
* acknowledged (optional): exactly "true" or "false".
* start_time / end_time: same strict timestamp rule; start inclusive,
  end exclusive, compared with the alert's detection time.
* limit 1-1000 (default 100), offset 0-1,000,000 (default 0).
* Unknown and repeated parameters are rejected.

event_id in the acknowledge path: a positive whole number written with
digits only (no sign, no leading zero), at most 2**63 - 1.
"""

import re
from typing import Annotated, List, Literal, Optional

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from backend.api.history_schemas import (
    DEFAULT_LIMIT,
    Limit,
    Offset,
    QueryTimestamp
)
from backend.api.telemetry_schemas import DEVICE_ID_PATTERN

MAX_EVENT_ID = 2**63 - 1      # largest SQLite integer key
_EVENT_ID = re.compile(r"[1-9][0-9]{0,18}")

AlertStatus = Literal["unacknowledged", "acknowledged"]


def parse_event_id(value):
    """Return the event id as an int, or raise ValueError."""
    if not isinstance(value, str) or _EVENT_ID.fullmatch(value) is None:
        raise ValueError("must be a positive whole number written with "
                         "the digits 0-9 (no sign or leading zero)")
    number = int(value)
    if number > MAX_EVENT_ID:
        raise ValueError(f"must be at most {MAX_EVENT_ID}")
    return number


def _parse_flag(value):
    # Pydantic alone would also accept 1, 0, yes, no, on, off, t, f, ...
    if isinstance(value, str):
        if value == "true":
            return True
        if value == "false":
            return False
        raise ValueError('must be "true" or "false"')
    return value


Flag = Annotated[bool, BeforeValidator(_parse_flag)]


class AlertQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_id: Optional[str] = Field(
        None, pattern=DEVICE_ID_PATTERN,
        description="Only alerts of this device; all devices when omitted")
    appliance_name: Optional[Literal["Fan", "LED"]] = Field(
        None, description="Fan or LED; both when omitted")
    acknowledged: Optional[Flag] = Field(
        None, description='"true" or "false"; both when omitted')
    start_time: Optional[QueryTimestamp] = Field(
        None, description="Inclusive lower limit on the detection time")
    end_time: Optional[QueryTimestamp] = Field(
        None, description="Exclusive upper limit; defaults to the time "
                          "of the request, which the response returns")
    limit: Limit = DEFAULT_LIMIT
    offset: Offset = 0


class NoQuery(BaseModel):
    # The acknowledge operation takes no query parameters
    model_config = ConfigDict(extra="forbid")


# ------------------------------------------------------------------
# Responses
# ------------------------------------------------------------------

class AlertItem(BaseModel):
    event_id: int
    device_id: str
    appliance_name: Literal["Fan", "LED"]
    detected_at: str
    reading_id: int
    sequence: Optional[int]
    source: str
    state: Literal["ON", "OFF"]
    power_w: float
    anomaly_score: float
    threshold: float
    severity: str
    status: AlertStatus
    acknowledged: bool
    acknowledged_at: Optional[str]


class AlertFilters(BaseModel):
    device_id: Optional[str]
    appliance_name: Optional[Literal["Fan", "LED"]]
    acknowledged: Optional[bool]
    start_time: Optional[str]
    end_time: str


class AlertPagination(BaseModel):
    limit: int
    offset: int
    returned: int
    total: int
    has_more: bool


class AlertListResponse(BaseModel):
    success: bool
    filters: AlertFilters
    pagination: AlertPagination
    items: List[AlertItem]


class AcknowledgeResponse(BaseModel):
    success: bool
    already_acknowledged: bool = Field(
        description="true when the alert had been acknowledged before; "
                    "nothing was changed")
    alert: AlertItem
