"""Query and response models for the read-only history endpoints.

    GET /api/v1/devices
    GET /api/v1/history/environment
    GET /api/v1/history/occupancy
    GET /api/v1/history/appliances
    GET /api/v1/history/anomalies

Query rules (HTTP 422 when broken):
* device_id is required on the four history endpoints and follows the
  telemetry rule (DEVICE_ID_PATTERN).
* start_time / end_time: YYYY-MM-DDTHH:MM:SS, optionally with 1 to 3
  decimals, followed by "Z" or an offset such as +05:00 (send "+" as
  %2B in a URL). A time zone is required. Converted to UTC; must lie
  between 2020-01-01T00:00:00Z and 2100-01-01T00:00:00Z. start_time is
  inclusive, end_time exclusive.
* limit: 1 to 1000 (default 100); offset: 0 to 1,000,000 (default 0).
  Digits only: "1.0", "+5" or " 5" are rejected, never corrected.
* appliance_name: exactly "Fan" or "LED".
* Unknown parameters are rejected. Repeated parameters are rejected in
  backend/main.py, because FastAPI would silently keep the last value.
"""

import re
from datetime import datetime, timedelta, timezone
from typing import Annotated, List, Literal, Optional

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from backend.api.telemetry_schemas import DEVICE_ID_PATTERN

DEFAULT_LIMIT = 100
MAX_LIMIT = 1000
MAX_OFFSET = 1_000_000

EARLIEST_QUERY_TIME = datetime(2020, 1, 1, tzinfo=timezone.utc)
LATEST_QUERY_TIME = datetime(2100, 1, 1, tzinfo=timezone.utc)

APPLIANCE_NAMES = ("Fan", "LED")

# ASCII digits only ([0-9], not \d, which also matches other scripts'
# digits); fullmatch, so a trailing newline is not accepted.
_TIMESTAMP = re.compile(
    r"(?P<year>[0-9]{4})-(?P<month>[0-9]{2})-(?P<day>[0-9]{2})"
    r"T(?P<hour>[0-9]{2}):(?P<minute>[0-9]{2}):(?P<second>[0-9]{2})"
    r"(?:\.(?P<fraction>[0-9]{1,3}))?"
    r"(?P<zone>Z|(?P<sign>[+-])(?P<zone_hour>[0-9]{2}):(?P<zone_minute>[0-9]{2}))"
)
_WHOLE_NUMBER = re.compile(r"[0-9]{1,10}")


def parse_query_timestamp(value):
    """Return a timezone-aware UTC datetime for a query timestamp, or
    raise ValueError with a message that names the rule."""
    if not isinstance(value, str):
        raise ValueError("must be text")
    match = _TIMESTAMP.fullmatch(value)
    if match is None:
        if "T" in value and " " in value:
            raise ValueError(
                "must use the format YYYY-MM-DDTHH:MM:SS[.fff] followed "
                "by Z or an offset such as +05:00; a '+' in a URL must be "
                "sent as %2B"
            )
        raise ValueError(
            "must use the format YYYY-MM-DDTHH:MM:SS[.fff] followed by Z "
            "or an offset such as +05:00 (a time zone is required)"
        )

    parts = match.groupdict()
    year = int(parts["year"])
    # Checked before any time zone arithmetic, which overflows near the
    # limits of datetime (years 1 and 9999).
    if not EARLIEST_QUERY_TIME.year - 1 <= year <= LATEST_QUERY_TIME.year:
        raise ValueError("must be between 2020-01-01T00:00:00Z and "
                         "2100-01-01T00:00:00Z")

    if parts["zone"] == "Z":
        zone = timezone.utc
    else:
        zone_hour = int(parts["zone_hour"])
        zone_minute = int(parts["zone_minute"])
        if zone_hour > 23 or zone_minute > 59:
            raise ValueError("has an invalid time zone offset")
        offset = timedelta(hours=zone_hour, minutes=zone_minute)
        zone = timezone(-offset if parts["sign"] == "-" else offset)

    fraction = parts["fraction"] or ""
    try:
        moment = datetime(
            year, int(parts["month"]), int(parts["day"]),
            int(parts["hour"]), int(parts["minute"]), int(parts["second"]),
            int(fraction.ljust(3, "0")) * 1000 if fraction else 0,
            tzinfo=zone
        )
    except ValueError:
        raise ValueError("is not a valid date and time") from None

    moment = moment.astimezone(timezone.utc)
    if not EARLIEST_QUERY_TIME <= moment <= LATEST_QUERY_TIME:
        raise ValueError("must be between 2020-01-01T00:00:00Z and "
                         "2100-01-01T00:00:00Z")
    return moment


def _parse_whole_number(value):
    # Pydantic alone would accept "1.0", "+5", "1_0" and " 5"
    if isinstance(value, str):
        if _WHOLE_NUMBER.fullmatch(value) is None:
            raise ValueError("must be a whole number written with the "
                             "digits 0-9 only")
        return int(value)
    return value


QueryTimestamp = Annotated[datetime, BeforeValidator(parse_query_timestamp)]
Limit = Annotated[
    int, BeforeValidator(_parse_whole_number),
    Field(ge=1, le=MAX_LIMIT,
          description=f"Items per page (1 to {MAX_LIMIT})")
]
Offset = Annotated[
    int, BeforeValidator(_parse_whole_number),
    Field(ge=0, le=MAX_OFFSET,
          description=f"Items to skip (0 to {MAX_OFFSET})")
]


# ------------------------------------------------------------------
# Query parameters
# ------------------------------------------------------------------

class _Query(BaseModel):
    # Unknown query parameters are rejected (HTTP 422)
    model_config = ConfigDict(extra="forbid")


class DeviceListQuery(_Query):
    limit: Limit = DEFAULT_LIMIT
    offset: Offset = 0


class HistoryQuery(_Query):
    device_id: str = Field(..., pattern=DEVICE_ID_PATTERN,
                           description="Device to read (required)")
    start_time: Optional[QueryTimestamp] = Field(
        None, description="Inclusive lower limit on the server receive "
                          "time; ISO-8601 with a time zone")
    end_time: Optional[QueryTimestamp] = Field(
        None, description="Exclusive upper limit; defaults to the time "
                          "of the request, which the response returns")
    limit: Limit = DEFAULT_LIMIT
    offset: Offset = 0


class ApplianceHistoryQuery(HistoryQuery):
    appliance_name: Optional[Literal["Fan", "LED"]] = Field(
        None, description="Fan or LED; both when omitted")


# ------------------------------------------------------------------
# Responses
# ------------------------------------------------------------------

class Pagination(BaseModel):
    limit: int
    offset: int
    returned: int
    total: int
    has_more: bool


class HistoryFilters(BaseModel):
    start_time: Optional[str]
    end_time: str


class ApplianceHistoryFilters(HistoryFilters):
    appliance_name: Optional[Literal["Fan", "LED"]]


class DeviceItem(BaseModel):
    device_id: str
    device_type: str
    name: str
    created_at: str
    last_seen_at: Optional[str]


class DeviceListResponse(BaseModel):
    success: bool
    pagination: Pagination
    items: List[DeviceItem]


class EnvironmentItem(BaseModel):
    reading_id: int
    sequence: Optional[int]
    received_at: str
    device_timestamp: Optional[str]
    source: str
    temperature: Optional[float]
    humidity: Optional[float]
    light: Optional[float]
    co2: Optional[float]


class OccupancyItem(BaseModel):
    reading_id: int
    sequence: Optional[int]
    received_at: str
    source: str
    status: Literal["Occupied", "Unoccupied"]
    probability: float
    threshold: float


class ApplianceItem(BaseModel):
    appliance_reading_id: int
    reading_id: int
    sequence: Optional[int]
    received_at: str
    source: str
    appliance_name: Literal["Fan", "LED"]
    state: Literal["ON", "OFF"]
    power_w: float


class AnomalyItem(BaseModel):
    event_id: int
    appliance_reading_id: int
    reading_id: int
    sequence: Optional[int]
    received_at: str
    source: str
    appliance_name: Literal["Fan", "LED"]
    state: Literal["ON", "OFF"]
    power_w: float
    anomaly_score: float
    threshold: float
    severity: str


class _HistoryResponse(BaseModel):
    success: bool
    device_id: str
    filters: HistoryFilters
    pagination: Pagination


class EnvironmentHistoryResponse(_HistoryResponse):
    items: List[EnvironmentItem]


class OccupancyHistoryResponse(_HistoryResponse):
    items: List[OccupancyItem]


class ApplianceHistoryResponse(_HistoryResponse):
    filters: ApplianceHistoryFilters
    items: List[ApplianceItem]


class AnomalyHistoryResponse(_HistoryResponse):
    filters: ApplianceHistoryFilters
    items: List[AnomalyItem]
