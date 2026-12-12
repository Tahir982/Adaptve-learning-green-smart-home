import math

from fastapi import FastAPI, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from backend.services.anomaly_service import AnomalyDetectionService
from backend.services.occupancy_service import (
    OccupancyPredictionService,
    SENSOR_VALID_RANGES
)
from backend.services.energy_service import EnergyForecastingService

app = FastAPI(
    title="Adaptive Learning Green Smart Home API",
    description="Backend API for AI-based smart home monitoring.",
    version="1.0.0"
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5500"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"]
)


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
async def validation_exception_handler(request, exc):
    # Same 422 format as FastAPI's default handler, but safe for
    # non-finite inputs, which would otherwise crash the error response.
    return JSONResponse(
        status_code=422,
        content={"detail": _json_safe(jsonable_encoder(exc.errors()))}
    )

# Load trained anomaly models and thresholds once
anomaly_service = AnomalyDetectionService()
occupancy_service = OccupancyPredictionService()
energy_service = EnergyForecastingService() 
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
        raise HTTPException(status_code=400, detail=str(error))

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Occupancy prediction failed."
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
        raise HTTPException(
            status_code=400,
            detail=str(error)
        )

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Energy forecasting failed."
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
        "version": "1.0.0"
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
        raise HTTPException(
            status_code=400,
            detail=str(error)
        )

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Anomaly prediction failed."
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
        raise HTTPException(
            status_code=400,
            detail=str(error)
        )

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Anomaly demonstration failed."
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
        raise HTTPException(
            status_code=400,
            detail=str(error)
        )
