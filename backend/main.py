import ipaddress
import logging
import math
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from typing import Annotated, Optional

from fastapi import (
    Depends, FastAPI, Header, HTTPException, Path, Query, Request
)
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from backend.api.alert_schemas import (
    AcknowledgeResponse,
    AlertListResponse,
    AlertQuery,
    NoQuery,
    parse_event_id
)
from backend.api.energy_schemas import (
    DEFAULT_PERIOD,
    MAX_PERIOD,
    EnergyHistoryQuery,
    EnergyHistoryResponse,
    EnergySummaryQuery,
    EnergySummaryResponse
)
from backend.api.history_schemas import (
    AnomalyHistoryResponse,
    ApplianceHistoryQuery,
    ApplianceHistoryResponse,
    DeviceListQuery,
    DeviceListResponse,
    EnvironmentHistoryResponse,
    HistoryQuery,
    OccupancyHistoryResponse
)
from backend.api.recommendation_schemas import (
    RecommendationQuery,
    RecommendationResponse
)
from backend.api.savings_schemas import (
    SavingsSimulationQuery,
    SavingsSimulationResponse
)
from backend.api.telemetry_schemas import (
    TelemetryRequest,
    TelemetryResponse
)
from backend.config import APP_VERSION, load_settings
from backend.database import initialize_database, utc_timestamp
from backend.services import (
    alert_service, energy_monitoring_service, history_service,
    recommendation_service, savings_service, savings_simulation
)
from backend.services.history_service import HistoryError
from backend.logging_config import setup_logging
from backend.services.anomaly_service import AnomalyDetectionService
from backend.services.occupancy_service import (
    OccupancyPredictionService,
    SENSOR_VALID_RANGES
)
from backend.services.energy_service import EnergyForecastingService
from backend.services.telemetry_service import (
    TelemetryError,
    TelemetryService,
    authenticate
)

# Configuration and logging come first, so model loading is logged.
settings = load_settings()
setup_logging(settings)

# Named explicitly (not __name__) so it is also a "backend" logger when
# this file is run as a script (python -m backend.main).
logger = logging.getLogger("backend.main")

logger.info(
    "Configuration loaded: environment=%s, log level=%s, log file=%s, "
    "CORS origins=%s, database=%s",
    settings.environment,
    settings.log_level,
    settings.log_path if settings.log_to_file else "disabled",
    ", ".join(settings.cors_origins),
    settings.db_path
)


@asynccontextmanager
async def lifespan(app):
    # The database is created or upgraded once, at startup. If that
    # fails the backend does not start. No connection is kept open: each
    # unit of work opens and closes its own (backend/database.py), so
    # nothing needs closing at shutdown.
    try:
        initialize_database(settings.db_path)
    except Exception:
        logger.critical(
            "Database initialization failed (%s); the backend cannot "
            "start.",
            settings.db_path,
            exc_info=True
        )
        raise
    logger.info(
        "Backend started: %s %s (%s).",
        settings.app_name, APP_VERSION, settings.environment
    )
    yield
    logger.info("Backend shutting down.")


app = FastAPI(
    title=settings.app_name,
    description="Backend API for AI-based smart home monitoring.",
    version=APP_VERSION,
    lifespan=lifespan
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"]
)


class UnhandledErrorMiddleware:
    """Last resort for errors that no endpoint handled.

    Logs the traceback once and returns exactly the response the
    backend gave before Task 9 (Starlette's plain-text
    "Internal Server Error", HTTP 500). The error is not re-raised, so
    Uvicorn does not print the same traceback a second time.
    Added after CORSMiddleware, so it is the outermost middleware and
    the 500 response has no CORS headers, as before.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def send_wrapper(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            logger.exception(
                "Unhandled error on %s %s",
                scope.get("method"),
                scope.get("path")
            )
            if response_started:
                # Too late to send an error response; let the server
                # close the connection.
                raise
            await PlainTextResponse(
                "Internal Server Error", status_code=500
            )(scope, receive, send)


app.add_middleware(UnhandledErrorMiddleware)


def _fields_in_message(message, fields):
    # Names of request fields that a validation message refers to.
    # Only the names are returned, never the values in the message.
    found = [
        name for name, word in fields.items()
        if re.search(
            rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])",
            message,
            re.IGNORECASE
        )
    ]
    return ", ".join(found) if found else "not identified"


def _bad_request(endpoint, error, fields):
    # Expected rejection of an invalid input (HTTP 400). The client gets
    # the full validation message as before. The log gets only the
    # endpoint, the error category and the field names, because the
    # message can contain the submitted sensor values.
    logger.warning(
        "Request rejected: %s (HTTP 400, service input validation; "
        "fields: %s)",
        endpoint,
        _fields_in_message(str(error), fields)
    )
    return HTTPException(status_code=400, detail=str(error))


# Field name -> word used for it in the services' validation messages
OCCUPANCY_LOG_FIELDS = {
    name: name
    for name in ("Temperature", "Humidity", "Light", "CO2", "HumidityRatio")
}
ENERGY_LOG_FIELDS = {
    name: name
    for name in (
        "energy_current", "energy_lag_1", "energy_lag_2", "energy_lag_3",
        "energy_lag_6", "energy_rolling_mean_3", "energy_rolling_mean_6",
        "time_sin", "time_cos", "next_day_of_week", "next_is_weekend"
    )
}
ANOMALY_LOG_FIELDS = {"appliance": "appliance", "power_w": "power",
                      "state": "state"}


def _server_error(operation, detail):
    # Call only inside an "except" block: logs the full traceback on the
    # server, but the client receives only the fixed, generic detail.
    logger.exception("%s failed with an unexpected error.", operation)
    return HTTPException(status_code=500, detail=detail)


def _json_safe(value):
    # NaN and Infinity cannot be encoded in a JSON response, so the
    # rejected input is echoed back as text ("nan", "inf", "-inf").
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc):
    # Same 422 format as FastAPI's default handler, but safe for
    # non-finite inputs, which would otherwise crash the error response.
    errors = exc.errors()
    # Log the field and Pydantic's error type (e.g. greater_than_equal),
    # never the error message or input, which contain submitted values.
    logger.warning(
        "Request rejected: %s %s (HTTP 422, request schema validation; "
        "%d error(s); fields: %s)",
        request.method,
        request.url.path,
        len(errors),
        ", ".join(
            "{} [{}]".format(
                ".".join(str(part) for part in error.get("loc", ())),
                error.get("type", "unknown")
            )
            for error in errors
        )
    )
    return JSONResponse(
        status_code=422,
        content={"detail": _json_safe(jsonable_encoder(errors))}
    )


def _load_service(description, factory):
    try:
        return factory()
    except Exception:
        logger.critical(
            "Could not load the %s; the backend cannot start.",
            description,
            exc_info=True
        )
        raise


# Load trained models and thresholds once
anomaly_service = _load_service(
    "anomaly detection models", AnomalyDetectionService
)
occupancy_service = _load_service(
    "occupancy prediction model", OccupancyPredictionService
)
energy_service = _load_service(
    "energy forecasting model", EnergyForecastingService
)
# Uses the services above; the energy model is deliberately not used
telemetry_service = TelemetryService(occupancy_service, anomaly_service)

def _sensor_field(feature, description):
    # Range limits are documented in occupancy_service.SENSOR_VALID_RANGES
    low, high = SENSOR_VALID_RANGES[feature]
    return Field(
        ...,
        ge=low,
        le=high,
        allow_inf_nan=False,
        description=description
    )


class OccupancyRequest(BaseModel):
    temperature: float = _sensor_field("Temperature", "Air temperature, degC")
    humidity: float = _sensor_field("Humidity", "Relative humidity, %")
    light: float = _sensor_field("Light", "Illuminance, lux")
    co2: float = _sensor_field("CO2", "CO2 concentration, ppm")
    humidity_ratio: float = Field(
        ...,
        ge=0,
        allow_inf_nan=False,
        description=(
            "Humidity ratio, kg water vapour per kg dry air. Must be "
            "consistent with temperature and humidity."
        )
    )
@app.post("/api/occupancy/predict")
def predict_occupancy(request: OccupancyRequest):
    try:
        result = occupancy_service.predict(
            temperature=request.temperature,
            humidity=request.humidity,
            light=request.light,
            co2=request.co2,
            humidity_ratio=request.humidity_ratio
        )

        return {
            "success": True,
            "prediction": result
        }

    except ValueError as error:
        raise _bad_request(
            "POST /api/occupancy/predict", error, OCCUPANCY_LOG_FIELDS
        )

    except Exception:
        raise _server_error(
            "Occupancy prediction", "Occupancy prediction failed."
        )
def _energy_field(description):
    # Energy cannot be negative; no upper limit (see energy_service.py)
    return Field(..., ge=0, allow_inf_nan=False, description=description)


def _time_field(description):
    return Field(..., ge=-1, le=1, allow_inf_nan=False,
                 description=description)


class EnergyRequest(BaseModel):
    # Single-field rules are checked here (HTTP 422). Cross-field rules
    # (unit circle, weekday/weekend, rolling means) are checked in
    # energy_service.validate_energy_inputs (HTTP 400).
    energy_current: float = _energy_field("Wh in the current 10-min interval")
    energy_lag_1: float = _energy_field("Wh 1 interval earlier")
    energy_lag_2: float = _energy_field("Wh 2 intervals earlier")
    energy_lag_3: float = _energy_field("Wh 3 intervals earlier")
    energy_lag_6: float = _energy_field("Wh 6 intervals earlier")
    energy_rolling_mean_3: float = _energy_field(
        "Mean of current, lag 1 and lag 2, Wh"
    )
    energy_rolling_mean_6: float = _energy_field(
        "Mean of current and lags 1 to 5, Wh"
    )
    time_sin: float = _time_field("sin(2*pi*minutes/1440) of next interval")
    time_cos: float = _time_field("cos(2*pi*minutes/1440) of next interval")
    next_day_of_week: int = Field(
        ..., ge=0, le=6, strict=True,
        description="Weekday of next interval, 0=Monday .. 6=Sunday"
    )
    next_is_weekend: int = Field(
        ..., ge=0, le=1, strict=True,
        description="1 if next_day_of_week is 5 or 6, else 0"
    )
@app.post("/api/energy/predict")
def predict_energy(request: EnergyRequest):
    try:
        result = energy_service.predict(request.model_dump())

        return {
            "success": True,
            "prediction": result
        }

    except ValueError as error:
        raise _bad_request(
            "POST /api/energy/predict", error, ENERGY_LOG_FIELDS
        )

    except Exception:
        raise _server_error(
            "Energy forecasting", "Energy forecasting failed."
        )
class AnomalyRequest(BaseModel):
    appliance: str = Field(
        ...,
        description="Fan or LED"
    )

    power_w: float = Field(
        ...,
        ge=0,
        allow_inf_nan=False,
        description="Measured appliance power in watts"
    )

    state: int = Field(
        ...,
        ge=0,
        le=1,
        description="Commanded appliance state: 0=OFF, 1=ON"
    )


@app.get("/")
def root():
    return {
        "project": "Adaptive Learning Green Smart Home",
        "message": "Backend API is running",
        "version": APP_VERSION
    }


@app.get("/health")
def health():
    return {
        "status": "healthy",
        "services_loaded": {
            "anomaly_detection": bool(anomaly_service.models),
            "occupancy_prediction": occupancy_service.model is not None,
            "energy_forecasting": energy_service.model is not None
        },
        "anomaly_models": list(anomaly_service.models.keys()),
        "energy_forecast_horizon_minutes": (
            energy_service.prediction_horizon_minutes
        )
    }


@app.post("/api/anomaly/predict")
def predict_anomaly(request: AnomalyRequest):

    try:
        result = anomaly_service.predict(
            appliance=request.appliance,
            power_w=request.power_w,
            state=request.state
        )

        return {
            "success": True,
            "prediction": result
        }

    except ValueError as error:
        raise _bad_request(
            "POST /api/anomaly/predict", error, ANOMALY_LOG_FIELDS
        )

    except Exception:
        raise _server_error(
            "Anomaly prediction", "Anomaly prediction failed."
        )


@app.post("/api/anomaly/demo/predict")
def predict_anomaly_demo(request: AnomalyRequest):
    # Dashboard demonstration only. Each reading is scored with its own
    # empty history, so the shared live history is never read, reset or
    # changed. Same validation, model and thresholds as the live endpoint.
    try:
        result = anomaly_service.predict_isolated(
            appliance=request.appliance,
            power_w=request.power_w,
            state=request.state
        )

        return {
            "success": True,
            "prediction": result
        }

    except ValueError as error:
        raise _bad_request(
            "POST /api/anomaly/demo/predict", error, ANOMALY_LOG_FIELDS
        )

    except Exception:
        raise _server_error(
            "Anomaly demonstration", "Anomaly demonstration failed."
        )


@app.post("/api/anomaly/reset")
def reset_anomaly_history(appliance: str = None):

    try:
        anomaly_service.reset_history(appliance)

        return {
            "success": True,
            "message": "Anomaly history reset successfully."
        }

    except ValueError as error:
        raise _bad_request(
            "POST /api/anomaly/reset", error, ANOMALY_LOG_FIELDS
        )
    # Any other error is handled by UnhandledErrorMiddleware, which keeps
    # this endpoint's original plain-text 500 response.


# ------------------------------------------------------------------
# Telemetry (ESP32 or software simulator)
# ------------------------------------------------------------------

TELEMETRY_ENDPOINT = "POST /api/v1/telemetry"


def _telemetry_rejected(error):
    # Never logs the key, the request body or sensor values
    log = logger.error if error.status_code >= 500 else logger.warning
    log("Request rejected: %s (HTTP %d, %s)", TELEMETRY_ENDPOINT,
        error.status_code, type(error).__name__)
    return HTTPException(status_code=error.status_code, detail=error.detail)


def authenticate_device(
    x_device_key: Optional[str] = Header(
        default=None,
        alias="X-Device-Key",
        description="Device or simulator key (SMART_HOME_DEVICE_API_KEY "
                    "or SMART_HOME_SIMULATOR_API_KEY)"
    )
):
    """Return the source ("esp32" or "simulated") for the request's key.
    Runs before the request body is validated, so an unauthenticated
    client learns nothing about the body rules."""
    try:
        return authenticate(x_device_key, settings)
    except TelemetryError as error:
        raise _telemetry_rejected(error)


@app.post("/api/v1/telemetry", response_model=TelemetryResponse)
def ingest_telemetry(
    payload: TelemetryRequest,
    source: str = Depends(authenticate_device)
):
    try:
        return telemetry_service.process(payload, source, settings.db_path)

    except TelemetryError as error:
        raise _telemetry_rejected(error)

    except ValueError:
        # A service rule rejected a value the request model allowed
        logger.warning(
            "Request rejected: %s (HTTP 422, service input validation)",
            TELEMETRY_ENDPOINT
        )
        raise HTTPException(
            status_code=422,
            detail="Telemetry values were rejected by the prediction "
                   "services."
        )

    except Exception:
        raise _server_error("Telemetry processing", "Telemetry processing failed.")


# ------------------------------------------------------------------
# History (read-only; this computer only)
# ------------------------------------------------------------------

# Temporary restriction until history authentication exists: the
# history endpoints answer only clients on this computer. The address
# is the TCP peer that the server reports (request.client), never a
# query parameter or a header such as X-Forwarded-For. 127.0.0.1 may
# also arrive as the IPv4-mapped IPv6 address ::ffff:127.0.0.1 on a
# dual-stack socket; it is the same client.
LOOPBACK_ADDRESSES = (
    ipaddress.ip_address("127.0.0.1"),
    ipaddress.ip_address("::1"),
)
LOOPBACK_ONLY_DETAIL = (
    "History endpoints are available only from this computer "
    "(127.0.0.1 or ::1)."
)


def is_loopback_client(host):
    try:
        address = ipaddress.ip_address(host)
    except (TypeError, ValueError):
        # No client, or a name such as "testclient": not loopback
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    return address in LOOPBACK_ADDRESSES


def _refuse_unless_loopback(request, detail):
    host = request.client.host if request.client else None
    if not is_loopback_client(host):
        # The client address is not logged
        logger.warning("Request refused: %s %s (HTTP 403, client is not "
                       "loopback)", request.method, request.url.path)
        raise HTTPException(status_code=403, detail=detail)


def require_loopback_client(request: Request):
    """Refuse (HTTP 403) every client that is not on this computer.
    Runs before the query parameters are validated, so a refused client
    learns nothing about them and receives no data."""
    _refuse_unless_loopback(request, LOOPBACK_ONLY_DETAIL)


def reject_repeated_query_parameters(request: Request):
    # FastAPI would silently use the last value of ?limit=5&limit=50
    names = [name for name, _ in request.query_params.multi_items()]
    repeated = sorted({name for name in names if names.count(name) > 1})
    if repeated:
        raise RequestValidationError([
            {
                "type": "repeated_parameter",
                "loc": ("query", name),
                "msg": "Query parameter must not be repeated",
                "input": request.query_params.getlist(name),
            }
            for name in repeated
        ])


HISTORY_GUARDS = [
    Depends(require_loopback_client),
    Depends(reject_repeated_query_parameters),
]


def _time_range(query):
    """Return (start_time, end_time) as stored-format UTC text. end_time
    defaults to the time of the request; start must be before end."""
    end = query.end_time or datetime.now(timezone.utc)
    if query.start_time is not None and query.start_time >= end:
        raise RequestValidationError([{
            "type": "value_error",
            "loc": ("query", "start_time"),
            "msg": "Value error, start_time must be earlier than end_time",
            "input": utc_timestamp(query.start_time),
        }])
    start = (utc_timestamp(query.start_time)
             if query.start_time is not None else None)
    return start, utc_timestamp(end)


def _pagination(query, items, total):
    return {
        "limit": query.limit,
        "offset": query.offset,
        "returned": len(items),
        "total": total,
        "has_more": query.offset + len(items) < total,
    }


def _history_failed(endpoint, error):
    log = logger.error if error.status_code >= 500 else logger.warning
    log("Request rejected: %s (HTTP %d, %s)", endpoint, error.status_code,
        type(error).__name__)
    return HTTPException(status_code=error.status_code, detail=error.detail)


def _run_history(endpoint, query, read, appliance_name=False):
    start, end = _time_range(query)
    extra = {"appliance_name": query.appliance_name} if appliance_name else {}
    try:
        items, total = read(settings.db_path, query.device_id, start, end,
                            query.limit, query.offset, **extra)
    except HistoryError as error:
        raise _history_failed(endpoint, error)
    except Exception:
        raise _server_error(endpoint, "History query failed.")
    filters = {"start_time": start, "end_time": end, **extra}
    return {
        "success": True,
        "device_id": query.device_id,
        "filters": filters,
        "pagination": _pagination(query, items, total),
        "items": items,
    }


@app.get("/api/v1/devices", response_model=DeviceListResponse,
         dependencies=HISTORY_GUARDS)
def list_devices(query: Annotated[DeviceListQuery, Query()]):
    try:
        items, total = history_service.list_devices(
            settings.db_path, query.limit, query.offset)
    except HistoryError as error:
        raise _history_failed("GET /api/v1/devices", error)
    except Exception:
        raise _server_error("GET /api/v1/devices", "History query failed.")
    return {
        "success": True,
        "pagination": _pagination(query, items, total),
        "items": items,
    }


@app.get("/api/v1/history/environment",
         response_model=EnvironmentHistoryResponse,
         dependencies=HISTORY_GUARDS)
def environment_history(query: Annotated[HistoryQuery, Query()]):
    return _run_history("GET /api/v1/history/environment", query,
                        history_service.environment_history)


@app.get("/api/v1/history/occupancy",
         response_model=OccupancyHistoryResponse,
         dependencies=HISTORY_GUARDS)
def occupancy_history(query: Annotated[HistoryQuery, Query()]):
    return _run_history("GET /api/v1/history/occupancy", query,
                        history_service.occupancy_history)


@app.get("/api/v1/history/appliances",
         response_model=ApplianceHistoryResponse,
         dependencies=HISTORY_GUARDS)
def appliance_history(query: Annotated[ApplianceHistoryQuery, Query()]):
    return _run_history("GET /api/v1/history/appliances", query,
                        history_service.appliance_history,
                        appliance_name=True)


@app.get("/api/v1/history/anomalies",
         response_model=AnomalyHistoryResponse,
         dependencies=HISTORY_GUARDS)
def anomaly_history(query: Annotated[ApplianceHistoryQuery, Query()]):
    return _run_history("GET /api/v1/history/anomalies", query,
                        history_service.anomaly_history,
                        appliance_name=True)


# ------------------------------------------------------------------
# Alerts (stored anomaly events; this computer only)
# ------------------------------------------------------------------

ALERTS_ENDPOINT = "GET /api/v1/alerts"
ACKNOWLEDGE_ENDPOINT = "POST /api/v1/alerts/{event_id}/acknowledge"
ALERTS_LOOPBACK_DETAIL = (
    "Alert endpoints are available only from this computer "
    "(127.0.0.1 or ::1)."
)
CROSS_SITE_DETAIL = (
    "Alerts can only be acknowledged from this computer's dashboard."
)


def require_loopback_for_alerts(request: Request):
    """The same loopback-only rule as the history endpoints (Task 13),
    with a message that names the alert endpoints."""
    _refuse_unless_loopback(request, ALERTS_LOOPBACK_DETAIL)


def reject_cross_site_requests(request: Request):
    """Refuse a state-changing request that a web page sent from
    another site.

    The loopback check alone is not enough for a write: a web page from
    any site, open in a browser on this computer, could send a POST to
    127.0.0.1, and it would arrive from a loopback address. Browsers
    always add an Origin header to such a request. If it is present, it
    must be one of the configured dashboard origins (SMART_HOME_CORS_ORIGINS);
    otherwise the request is refused before anything is changed.
    The header is only used to refuse: a request without it (a local
    program such as PowerShell or curl) still has to pass the loopback
    check, and a forged Origin cannot unlock anything that the loopback
    check refuses."""
    origin = request.headers.get("origin")
    if origin is not None and origin not in settings.cors_origins:
        logger.warning("Request refused: %s %s (HTTP 403, cross-site "
                       "request)", request.method, request.url.path)
        raise HTTPException(status_code=403, detail=CROSS_SITE_DETAIL)


ALERT_GUARDS = [
    Depends(require_loopback_for_alerts),
    Depends(reject_repeated_query_parameters),
]
ACKNOWLEDGE_GUARDS = ALERT_GUARDS + [Depends(reject_cross_site_requests)]


def _event_id(event_id: str = Path(
        ..., description="ID of the alert (anomaly event): a positive "
                         "whole number")):
    try:
        return parse_event_id(event_id)
    except ValueError as error:
        raise RequestValidationError([{
            "type": "value_error",
            "loc": ("path", "event_id"),
            "msg": f"Value error, {error}",
            "input": event_id,
        }])


@app.get("/api/v1/alerts", response_model=AlertListResponse,
         dependencies=ALERT_GUARDS)
def list_alerts(query: Annotated[AlertQuery, Query()]):
    start, end = _time_range(query)
    try:
        items, total = alert_service.list_alerts(
            settings.db_path, query.device_id, query.appliance_name,
            query.acknowledged, start, end, query.limit, query.offset)
    except HistoryError as error:
        raise _history_failed(ALERTS_ENDPOINT, error)
    except Exception:
        raise _server_error(ALERTS_ENDPOINT, "Alert query failed.")
    return {
        "success": True,
        "filters": {
            "device_id": query.device_id,
            "appliance_name": query.appliance_name,
            "acknowledged": query.acknowledged,
            "start_time": start,
            "end_time": end,
        },
        "pagination": _pagination(query, items, total),
        "items": items,
    }


@app.post("/api/v1/alerts/{event_id}/acknowledge",
          response_model=AcknowledgeResponse,
          dependencies=ACKNOWLEDGE_GUARDS)
def acknowledge_alert(
    query: Annotated[NoQuery, Query()],
    event_id: int = Depends(_event_id)
):
    try:
        item, already = alert_service.acknowledge_alert(
            settings.db_path, event_id)
    except HistoryError as error:
        raise _history_failed(ACKNOWLEDGE_ENDPOINT, error)
    except Exception:
        raise _server_error(ACKNOWLEDGE_ENDPOINT,
                            "Alert acknowledgement failed.")
    return {"success": True, "already_acknowledged": already, "alert": item}


# ------------------------------------------------------------------
# Appliance energy (read-only; this computer only)
# ------------------------------------------------------------------

# Energy is calculated from stored Fan/LED readings by
# services/energy_calculation.py (Task 15B), through
# services/energy_monitoring_service.py. The UCI whole-house forecasting
# model (POST /api/energy/predict) is not used here.
ENERGY_SUMMARY_ENDPOINT = "GET /api/v1/energy/summary"
ENERGY_HISTORY_ENDPOINT = "GET /api/v1/energy/history"
ENERGY_LOOPBACK_DETAIL = (
    "Energy endpoints are available only from this computer "
    "(127.0.0.1 or ::1)."
)


def require_loopback_for_energy(request: Request):
    """Same rule and order as the history endpoints: refused clients
    get HTTP 403 before any query parameter is checked."""
    _refuse_unless_loopback(request, ENERGY_LOOPBACK_DETAIL)


ENERGY_GUARDS = [
    Depends(require_loopback_for_energy),
    Depends(reject_repeated_query_parameters),
]


def _invalid_period(message, kind="value_error", value=None):
    return RequestValidationError([{
        "type": kind,
        "loc": ("query", "start_time"),
        "msg": message,
        "input": value,
    }])


def _energy_period(query):
    """Return (start, end, period) for an energy query. end defaults to
    the time of the request (to the millisecond, as stored); start to
    24 hours before end. start must be before end; at most 31 days."""
    now = datetime.now(timezone.utc)
    now = now.replace(microsecond=now.microsecond // 1000 * 1000)
    end = query.end_time or now
    start = query.start_time or end - DEFAULT_PERIOD
    if start >= end:
        raise _invalid_period(
            "Value error, start_time must be earlier than end_time",
            value=utc_timestamp(start))
    if end - start > MAX_PERIOD:
        raise _invalid_period(
            "Value error, the period must not be longer than 31 days",
            value=utc_timestamp(start))
    period = {
        "start_time": utc_timestamp(start),
        "end_time": utc_timestamp(end),
        "start_time_defaulted": query.start_time is None,
        "end_time_defaulted": query.end_time is None,
        "seconds": (end - start).total_seconds(),
    }
    return start, end, period


def _run_energy(endpoint, read):
    try:
        return read()
    except energy_monitoring_service.TooManyReadings as error:
        logger.warning("Request rejected: %s (HTTP 422, %d readings)",
                       endpoint, error.count)
        raise _invalid_period(
            "The period contains {} readings; at most {} can be processed "
            "in one request. Request a shorter period.".format(
                error.count, energy_monitoring_service.MAX_READINGS),
            kind="too_many_readings") from None
    except HistoryError as error:
        raise _history_failed(endpoint, error)
    except Exception:
        raise _server_error(endpoint, "Energy query failed.")


@app.get("/api/v1/energy/summary", response_model=EnergySummaryResponse,
         dependencies=ENERGY_GUARDS)
def energy_summary(query: Annotated[EnergySummaryQuery, Query()]):
    start, end, period = _energy_period(query)
    result = _run_energy(ENERGY_SUMMARY_ENDPOINT, lambda: (
        energy_monitoring_service.energy_summary(
            settings.db_path, query.device_id, start, end)))
    return {"success": True, "device_id": query.device_id,
            "period": period, **result}


@app.get("/api/v1/energy/history", response_model=EnergyHistoryResponse,
         dependencies=ENERGY_GUARDS)
def energy_history(query: Annotated[EnergyHistoryQuery, Query()]):
    start, end, period = _energy_period(query)
    items, total = _run_energy(ENERGY_HISTORY_ENDPOINT, lambda: (
        energy_monitoring_service.energy_history(
            settings.db_path, query.device_id, query.bucket, start, end,
            query.limit, query.offset, query.appliance_name)))
    return {
        "success": True,
        "device_id": query.device_id,
        "period": period,
        "max_gap_seconds": energy_monitoring_service.DEFAULT_MAX_GAP_SECONDS,
        "timezone": "Asia/Karachi" if query.bucket == "1d" else "UTC",
        "filters": {"bucket": query.bucket,
                    "appliance_name": query.appliance_name},
        "pagination": _pagination(query, items, total),
        "items": items,
    }


# ------------------------------------------------------------------
# Switch-off recommendations (read-only; this computer only)
# ------------------------------------------------------------------

# Rule-based recommendations only (services/recommendation_rules.py).
# Nothing here switches an appliance or sends a command.
RECOMMENDATIONS_ENDPOINT = "GET /api/v1/energy/recommendations"


@app.get("/api/v1/energy/recommendations",
         response_model=RecommendationResponse,
         dependencies=ENERGY_GUARDS)
def energy_recommendations(query: Annotated[RecommendationQuery, Query()]):
    now = recommendation_service.utc_now()
    try:
        result = recommendation_service.recommendations(
            settings.db_path, query.device_id, now)
    except HistoryError as error:
        raise _history_failed(RECOMMENDATIONS_ENDPOINT, error)
    except Exception:
        raise _server_error(RECOMMENDATIONS_ENDPOINT,
                            "Recommendation evaluation failed.")
    return {"success": True, "device_id": query.device_id, **result}


# ------------------------------------------------------------------
# Savings simulation (read-only; this computer only)
# ------------------------------------------------------------------

# Hypothetical Task 15E simulation of the current Task 15D
# recommendations (services/savings_service.py, shared with the command
# line). The client chooses only the device and the duration:
# recommendations, power values and states come from the stored data.
# Nothing is switched, stored or sent.
SAVINGS_ENDPOINT = "GET /api/v1/energy/savings-simulation"


@app.get("/api/v1/energy/savings-simulation",
         response_model=SavingsSimulationResponse,
         dependencies=ENERGY_GUARDS)
def energy_savings_simulation(
        query: Annotated[SavingsSimulationQuery, Query()]):
    now = savings_service.utc_now()
    try:
        report = savings_service.simulation_report(
            settings.db_path, query.device_id, query.duration_minutes, now)
    except savings_simulation.SimulationInputError as error:
        # The duration is checked by the query model, so this is stored
        # data outside the simulation's limits (e.g. power above 5000 W).
        # The message is one of the simulation's own fixed texts.
        logger.warning("Request rejected: %s (HTTP 422, stored data "
                       "cannot be simulated)", SAVINGS_ENDPOINT)
        raise RequestValidationError([{
            "type": "simulation_not_possible",
            "loc": ("query", "device_id"),
            "msg": f"The stored readings cannot be simulated: {error}",
            "input": query.device_id,
        }]) from None
    except HistoryError as error:
        raise _history_failed(SAVINGS_ENDPOINT, error)
    except Exception:
        raise _server_error(SAVINGS_ENDPOINT, "Savings simulation failed.")
    return {"success": True,
            "duration_minutes": query.duration_minutes,
            **savings_service.json_ready(report)}


if __name__ == "__main__":
    # Optional way to start the backend with SMART_HOME_HOST and
    # SMART_HOME_PORT:  python -m backend.main
    # The README's uvicorn command still works and takes --host/--port.
    import uvicorn

    logger.info("Serving on http://%s:%d", settings.host, settings.port)
    uvicorn.run(app, host=settings.host, port=settings.port)
