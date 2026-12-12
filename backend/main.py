import logging
import math
import re
from contextlib import asynccontextmanager

from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from backend.api.telemetry_schemas import (
    TelemetryRequest,
    TelemetryResponse
)
from backend.config import APP_VERSION, load_settings
from backend.database import initialize_database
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


if __name__ == "__main__":
    # Optional way to start the backend with SMART_HOME_HOST and
    # SMART_HOME_PORT:  python -m backend.main
    # The README's uvicorn command still works and takes --host/--port.
    import uvicorn

    logger.info("Serving on http://%s:%d", settings.host, settings.port)
    uvicorn.run(app, host=settings.host, port=settings.port)
