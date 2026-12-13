"""Tests for backend configuration, logging and error handling (Task 9).

Checks configuration defaults, environment overrides and invalid
values; logging set-up (format, file creation, no duplicate handlers);
and that unexpected errors are logged with a traceback while API
clients receive only a generic message. Also confirms the existing
endpoints, CORS behaviour and demo predictions are unchanged.
"""

import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.config import (
    APP_VERSION,
    PROJECT_ROOT,
    ConfigError,
    Settings,
    load_settings,
)
from backend.logging_config import APP_LOGGER_NAME, setup_logging


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

class ListHandler(logging.Handler):
    """Collects log records so a test can inspect them."""

    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)

    def text(self):
        formatter = logging.Formatter("%(levelname)s %(name)s %(message)s")
        return "\n".join(formatter.format(r) for r in self.records)


@pytest.fixture
def captured_logs():
    logger = logging.getLogger(APP_LOGGER_NAME)
    handler = ListHandler()
    logger.addHandler(handler)
    yield handler
    logger.removeHandler(handler)


@pytest.fixture
def restore_backend_logging():
    """Re-apply the backend's own logging set-up after a test that
    reconfigures it."""
    yield
    setup_logging(main.settings)


@pytest.fixture
def client():
    return TestClient(main.app, raise_server_exceptions=False)


def make_settings(tmp_path, **changes):
    values = dict(
        app_name="Test API",
        environment="development",
        host="127.0.0.1",
        port=8000,
        cors_origins=("http://127.0.0.1:5500",),
        log_level="DEBUG",
        log_dir=tmp_path / "nested" / "logs",
        log_file="test.log",
        log_to_file=True,
        db_path=tmp_path / "test.db",
    )
    values.update(changes)
    return Settings(**values)


def own_handlers():
    logger = logging.getLogger(APP_LOGGER_NAME)
    return [h for h in logger.handlers
            if getattr(h, "_smart_home_handler", False)]


OCCUPANCY_DEMO = {
    "temperature": 21.76,
    "humidity": 31.1333333333333,
    "light": 437.333333333333,
    "co2": 1029.66666666667,
    "humidity_ratio": 0.00502101089021385,
}

ENERGY_DEMO = {
    "energy_current": 60, "energy_lag_1": 60, "energy_lag_2": 40,
    "energy_lag_3": 60, "energy_lag_6": 50,
    "energy_rolling_mean_3": 53.333333333333336,
    "energy_rolling_mean_6": 53.333333333333336,
    "time_sin": 0.9537169507482268, "time_cos": 0.3007057995042733,
    "next_day_of_week": 5, "next_is_weekend": 1,
}


# ------------------------------------------------------------------
# Configuration
# ------------------------------------------------------------------

def test_defaults_match_current_development_setup():
    settings = load_settings({})

    assert settings.app_name == "Adaptive Learning Green Smart Home API"
    assert settings.environment == "development"
    assert settings.host == "127.0.0.1"
    assert settings.port == 8000
    assert settings.cors_origins == ("http://127.0.0.1:5500",)
    assert settings.log_level == "INFO"
    assert settings.log_dir == (PROJECT_ROOT / "logs").resolve()
    assert settings.log_file == "backend.log"
    assert settings.log_to_file is True
    assert settings.log_path == settings.log_dir / "backend.log"


def test_blank_values_fall_back_to_defaults():
    blank = {f"SMART_HOME_{name}": "  " for name in (
        "ENV", "PORT", "CORS_ORIGINS", "LOG_LEVEL", "LOG_FILE"
    )}
    assert load_settings(blank) == load_settings({})


def test_environment_variable_overrides(tmp_path):
    settings = load_settings({
        "SMART_HOME_APP_NAME": "Demo API",
        "SMART_HOME_ENV": " Production ",
        "SMART_HOME_HOST": "0.0.0.0",
        "SMART_HOME_PORT": "9000",
        "SMART_HOME_CORS_ORIGINS": (
            "http://127.0.0.1:5500, http://localhost:5500/,"
            "http://127.0.0.1:5500"
        ),
        "SMART_HOME_LOG_LEVEL": "debug",
        "SMART_HOME_LOG_DIR": str(tmp_path),
        "SMART_HOME_LOG_FILE": "api.log",
        "SMART_HOME_LOG_TO_FILE": "no",
    })

    assert settings.app_name == "Demo API"
    assert settings.environment == "production"
    assert settings.host == "0.0.0.0"
    assert settings.port == 9000
    # Trailing slash removed, duplicates dropped, order kept
    assert settings.cors_origins == (
        "http://127.0.0.1:5500", "http://localhost:5500"
    )
    assert settings.log_level == "DEBUG"
    assert settings.log_dir == tmp_path.resolve()
    assert settings.log_path == tmp_path.resolve() / "api.log"
    assert settings.log_to_file is False


def test_relative_log_dir_is_inside_project():
    settings = load_settings({"SMART_HOME_LOG_DIR": "runtime/logs"})
    assert settings.log_dir == (PROJECT_ROOT / "runtime" / "logs").resolve()


@pytest.mark.parametrize("value", ["1", "true", "YES", "on"])
def test_true_values(value):
    assert load_settings({"SMART_HOME_LOG_TO_FILE": value}).log_to_file


@pytest.mark.parametrize("value", ["0", "False", "no", "OFF"])
def test_false_values(value):
    assert not load_settings({"SMART_HOME_LOG_TO_FILE": value}).log_to_file


@pytest.mark.parametrize(
    "name, value, message",
    [
        ("ENV", "staging", "SMART_HOME_ENV"),
        ("PORT", "abc", "whole number"),
        ("PORT", "80.5", "whole number"),
        ("PORT", "0", "between 1 and 65535"),
        ("PORT", "65536", "between 1 and 65535"),
        ("CORS_ORIGINS", "*", "wildcard"),
        ("CORS_ORIGINS", " , ", "must not be empty"),
        ("CORS_ORIGINS", "127.0.0.1:5500", "Invalid CORS origin"),
        ("CORS_ORIGINS", "ftp://127.0.0.1", "Invalid CORS origin"),
        ("CORS_ORIGINS", "http://127.0.0.1:5500/index.html",
         "Invalid CORS origin"),
        ("CORS_ORIGINS", "http://127.0.0.1:99999", "Invalid port"),
        ("CORS_ORIGINS", "http://user:pw@127.0.0.1:5500",
         "Invalid CORS origin"),
        ("LOG_LEVEL", "VERBOSE", "SMART_HOME_LOG_LEVEL"),
        ("LOG_FILE", "logs/backend.log", "without a folder"),
        ("LOG_FILE", "..\\backend.log", "without a folder"),
        ("LOG_FILE", "..", "without a folder"),
        ("LOG_TO_FILE", "maybe", "true or false"),
    ],
)
def test_invalid_values_are_rejected(name, value, message):
    with pytest.raises(ConfigError, match=message):
        load_settings({f"SMART_HOME_{name}": value})


def test_config_error_is_a_value_error():
    assert issubclass(ConfigError, ValueError)


def test_backend_uses_loaded_settings():
    assert main.app.title == main.settings.app_name
    assert main.app.version == APP_VERSION == "1.0.0"
    cors = [m for m in main.app.user_middleware
            if m.cls.__name__ == "CORSMiddleware"]
    assert len(cors) == 1
    assert cors[0].kwargs["allow_origins"] == list(main.settings.cors_origins)


# ------------------------------------------------------------------
# Logging set-up
# ------------------------------------------------------------------

def test_setup_creates_log_dir_and_writes_formatted_file(
    tmp_path, restore_backend_logging
):
    settings = make_settings(tmp_path)
    assert not settings.log_dir.exists()

    logger = setup_logging(settings)
    logging.getLogger("backend.services.test").info("model ready")
    for handler in logger.handlers:
        handler.flush()

    assert settings.log_dir.is_dir()
    line = settings.log_path.read_text(encoding="utf-8").strip()
    # timestamp | level | logger name | message
    parts = [part.strip() for part in line.split("|")]
    assert len(parts) == 4
    assert parts[1:] == ["INFO", "backend.services.test", "model ready"]
    assert len(parts[0]) == len("2026-01-01 00:00:00")


def test_setup_applies_log_level(tmp_path, restore_backend_logging):
    logger = setup_logging(make_settings(tmp_path, log_level="WARNING"))
    logging.getLogger("backend.x").info("hidden")
    logging.getLogger("backend.x").warning("shown")
    for handler in logger.handlers:
        handler.flush()

    text = (tmp_path / "nested" / "logs" / "test.log").read_text("utf-8")
    assert "shown" in text
    assert "hidden" not in text


def test_repeated_setup_does_not_duplicate_handlers(
    tmp_path, restore_backend_logging
):
    settings = make_settings(tmp_path)
    for _ in range(3):
        setup_logging(settings)

    assert len(own_handlers()) == 2  # one console, one file

    logging.getLogger("backend.y").info("once")
    for handler in own_handlers():
        handler.flush()
    text = settings.log_path.read_text(encoding="utf-8")
    assert text.count("once") == 1


def test_file_logging_can_be_disabled(tmp_path, restore_backend_logging):
    settings = make_settings(tmp_path, log_to_file=False)
    setup_logging(settings)

    assert len(own_handlers()) == 1
    assert not settings.log_dir.exists()


def test_unwritable_log_dir_falls_back_to_console(
    tmp_path, restore_backend_logging, captured_logs
):
    blocker = tmp_path / "not_a_folder"
    blocker.write_text("x")
    setup_logging(make_settings(tmp_path, log_dir=blocker / "logs"))

    assert len(own_handlers()) == 1
    assert "File logging disabled" in captured_logs.text()


def test_backend_logger_does_not_propagate_to_root():
    # Prevents every message being printed twice when the root logger
    # also has handlers.
    assert logging.getLogger(APP_LOGGER_NAME).propagate is False


def test_model_loading_is_logged_not_printed():
    for name in ("anomaly_service", "occupancy_service", "energy_service"):
        source = Path(main.__file__).parent / "services" / f"{name}.py"
        text = source.read_text(encoding="utf-8")
        assert "print(" not in text
        assert "logger.info(" in text


def test_tests_do_not_write_to_project_log_file():
    assert main.settings.log_to_file is False


# ------------------------------------------------------------------
# Error handling: safe responses, logged diagnostics
# ------------------------------------------------------------------

SECRET = "internal-detail-must-not-leak"


@pytest.mark.parametrize(
    "path, body, service, method, detail",
    [
        ("/api/occupancy/predict", OCCUPANCY_DEMO, "occupancy_service",
         "predict", "Occupancy prediction failed."),
        ("/api/energy/predict", ENERGY_DEMO, "energy_service",
         "predict", "Energy forecasting failed."),
        ("/api/anomaly/predict",
         {"appliance": "Fan", "power_w": 45.0, "state": 1},
         "anomaly_service", "predict", "Anomaly prediction failed."),
        ("/api/anomaly/demo/predict",
         {"appliance": "Fan", "power_w": 85.0, "state": 1},
         "anomaly_service", "predict_isolated",
         "Anomaly demonstration failed."),
    ],
)
def test_unexpected_error_is_logged_but_not_exposed(
    client, captured_logs, monkeypatch, path, body, service, method, detail
):
    def broken(*args, **kwargs):
        raise RuntimeError(SECRET)

    monkeypatch.setattr(getattr(main, service), method, broken)

    response = client.post(path, json=body)

    assert response.status_code == 500
    assert response.json() == {"detail": detail}
    assert SECRET not in response.text
    assert "Traceback" not in response.text

    errors = [r for r in captured_logs.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    record = errors[0]
    assert record.name == "backend.main"
    assert record.exc_info is not None
    assert record.exc_info[0] is RuntimeError
    assert SECRET in str(record.exc_info[1])


# Starlette's response for an unhandled error, unchanged since the
# baseline commit (a2c3dea): plain text, no JSON, no CORS header.
ORIGINAL_500_BODY = b"Internal Server Error"


def assert_original_plain_text_500(response):
    assert response.status_code == 500
    assert response.content == ORIGINAL_500_BODY
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert "access-control-allow-origin" not in response.headers


def test_reset_unexpected_error_keeps_original_plain_text_500(
    client, captured_logs, monkeypatch
):
    def broken(*args, **kwargs):
        raise RuntimeError(SECRET)

    monkeypatch.setattr(main.anomaly_service, "reset_history", broken)
    response = client.post(
        "/api/anomaly/reset", headers={"Origin": "http://127.0.0.1:5500"}
    )

    assert_original_plain_text_500(response)
    assert SECRET not in response.text

    errors = [r for r in captured_logs.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert errors[0].exc_info[0] is RuntimeError
    assert "POST /api/anomaly/reset" in errors[0].getMessage()


def test_other_unhandled_error_keeps_original_plain_text_500(
    client, captured_logs, monkeypatch
):
    # /health has no try/except of its own. Replacing the model table
    # with None makes it fail with an AttributeError.
    monkeypatch.setattr(main.anomaly_service, "models", None)
    response = client.get("/health")

    assert_original_plain_text_500(response)

    errors = [r for r in captured_logs.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert errors[0].exc_info is not None
    assert errors[0].exc_info[0] is AttributeError
    assert "GET /health" in errors[0].getMessage()


def test_unhandled_error_is_logged_once_and_not_reraised(
    captured_logs, monkeypatch
):
    # With raise_server_exceptions=True the test client raises any error
    # that escapes the application, which is what Uvicorn would then
    # log a second time. No error escaping means a single traceback.
    strict_client = TestClient(main.app, raise_server_exceptions=True)
    monkeypatch.setattr(main.anomaly_service, "models", None)

    response = strict_client.get("/health")

    assert_original_plain_text_500(response)
    tracebacks = [r for r in captured_logs.records if r.exc_info]
    assert len(tracebacks) == 1


def test_bad_request_keeps_status_and_message_and_logs_warning(
    client, captured_logs
):
    body = dict(OCCUPANCY_DEMO, humidity_ratio=0.02)
    response = client.post("/api/occupancy/predict", json=body)

    assert response.status_code == 400
    assert "HumidityRatio 0.02 is inconsistent" in response.json()["detail"]

    warnings = [r for r in captured_logs.records
                if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert warnings[0].getMessage() == (
        "Request rejected: POST /api/occupancy/predict (HTTP 400, service "
        "input validation; fields: Temperature, Humidity, HumidityRatio)"
    )
    assert not [r for r in captured_logs.records if r.levelno >= logging.ERROR]


def test_validation_error_keeps_422_and_logs_fields_not_values(
    client, captured_logs
):
    body = dict(OCCUPANCY_DEMO, co2=-123.456)
    response = client.post("/api/occupancy/predict", json=body)

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "co2"]

    warnings = [r for r in captured_logs.records
                if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert warnings[0].getMessage() == (
        "Request rejected: POST /api/occupancy/predict (HTTP 422, request "
        "schema validation; 1 error(s); fields: body.co2 "
        "[greater_than_equal])"
    )


# Each case submits distinctive values (none appear in any log format,
# field name or path) that the API rejects with 400 or 422. The values
# are echoed back to the client, as before, but must not be logged.
LEAK_CASES = [
    # 400: HumidityRatio inconsistent with Temperature and Humidity
    ("/api/occupancy/predict", 400, dict(
        OCCUPANCY_DEMO, temperature=23.4567, humidity=41.2345,
        humidity_ratio=0.0198765), ["23.4567", "41.2345", "0.0198765"]),
    # 422: out of the sensor range
    ("/api/occupancy/predict", 422, dict(OCCUPANCY_DEMO, light=98765.4321),
     ["98765.4321"]),
    # 422: not a number at all
    ("/api/occupancy/predict", 422, dict(OCCUPANCY_DEMO, co2="7777abc"),
     ["7777abc"]),
    # 400: rolling mean inconsistent with the readings; the message
    # contains the mean computed from the submitted values
    ("/api/energy/predict", 400, dict(
        ENERGY_DEMO, energy_current=61.2345, energy_rolling_mean_3=97.6543),
     ["53.744833"]),
    # 400: weekend flag inconsistent with the weekday
    ("/api/energy/predict", 400, dict(ENERGY_DEMO, next_is_weekend=0),
     ["is 5", "be 1"]),
    # 422: negative energy
    ("/api/energy/predict", 422, dict(ENERGY_DEMO, energy_lag_3=-4321.5),
     ["4321.5"]),
    # 400: implausible power reading
    ("/api/anomaly/predict", 400,
     {"appliance": "Fan", "power_w": 248765.5, "state": 1}, ["248765.5"]),
    ("/api/anomaly/demo/predict", 400,
     {"appliance": "LED", "power_w": 345.678, "state": 1}, ["345.678"]),
    # 422: state out of range
    ("/api/anomaly/predict", 422,
     {"appliance": "Fan", "power_w": 45.0, "state": 7654}, ["7654"]),
]


@pytest.mark.parametrize("path, status, body, values", LEAK_CASES)
def test_submitted_values_are_not_logged(
    client, path, status, body, values, tmp_path, restore_backend_logging
):
    # Use the real handlers (console + file) and read the written file
    settings = make_settings(tmp_path, log_level="DEBUG")
    logger = setup_logging(settings)

    response = client.post(path, json=body)
    for handler in logger.handlers:
        handler.flush()

    assert response.status_code == status
    log_text = settings.log_path.read_text(encoding="utf-8")
    assert "Request rejected: POST " + path in log_text
    for value in values:
        # The client still receives the full message, as before ...
        if status == 400:
            assert value in response.json()["detail"]
        # ... but the log file never contains the submitted value
        assert value not in log_text


def test_reset_query_value_is_not_logged(client, captured_logs):
    response = client.post("/api/anomaly/reset?appliance=Oven4321")

    assert response.status_code == 400
    text = captured_logs.text()
    assert "POST /api/anomaly/reset" in text
    assert "fields: appliance" in text
    assert "Oven4321" not in text


@pytest.mark.parametrize(
    "message, fields, expected",
    [
        ("HumidityRatio 0.02 is inconsistent with Temperature 21 and "
         "Humidity 31", None, "Temperature, Humidity, HumidityRatio"),
        ("Light 99999 is outside the valid sensor range 0 to 2000.",
         None, "Light"),
        ("something unrelated 12.5", None, "not identified"),
        ("Fan power 999.0 W exceeds the plausible maximum", "anomaly",
         "power_w"),
        ("State must be 0 (OFF) or 1 (ON).", "anomaly", "state"),
    ],
)
def test_field_names_are_extracted_without_values(message, fields, expected):
    field_map = (main.ANOMALY_LOG_FIELDS if fields == "anomaly"
                 else main.OCCUPANCY_LOG_FIELDS)
    assert main._fields_in_message(message, field_map) == expected


def test_service_load_failure_is_logged_as_critical(
    captured_logs
):
    def failing_factory():
        raise FileNotFoundError("model missing")

    with pytest.raises(FileNotFoundError):
        main._load_service("test model", failing_factory)

    critical = [r for r in captured_logs.records
                if r.levelno == logging.CRITICAL]
    assert len(critical) == 1
    assert "test model" in critical[0].getMessage()
    assert critical[0].exc_info is not None


def test_startup_and_shutdown_are_logged(captured_logs):
    with TestClient(main.app) as test_client:
        assert test_client.get("/health").status_code == 200

    messages = [r.getMessage() for r in captured_logs.records]
    assert any(m.startswith("Backend started") for m in messages)
    assert "Backend shutting down." in messages


# ------------------------------------------------------------------
# Existing API compatibility
# ------------------------------------------------------------------

def test_routes_and_methods_unchanged():
    routes = {
        (route.path, tuple(sorted(route.methods)))
        for route in main.app.routes
        if route.path not in ("/openapi.json", "/docs", "/redoc",
                              "/docs/oauth2-redirect")
    }
    assert routes == {
        ("/", ("GET",)),
        ("/health", ("GET",)),
        ("/api/occupancy/predict", ("POST",)),
        ("/api/energy/predict", ("POST",)),
        ("/api/anomaly/predict", ("POST",)),
        ("/api/anomaly/demo/predict", ("POST",)),
        ("/api/anomaly/reset", ("POST",)),
        # Added in Task 11 (all routes above are unchanged)
        ("/api/v1/telemetry", ("POST",)),
        # Added in Task 13: read-only, loopback clients only
        ("/api/v1/devices", ("GET",)),
        ("/api/v1/history/environment", ("GET",)),
        ("/api/v1/history/occupancy", ("GET",)),
        ("/api/v1/history/appliances", ("GET",)),
        ("/api/v1/history/anomalies", ("GET",)),
        # Added in Task 14: loopback clients only
        ("/api/v1/alerts", ("GET",)),
        ("/api/v1/alerts/{event_id}/acknowledge", ("POST",)),
        # Added in Task 15C: loopback clients only, read-only
        ("/api/v1/energy/summary", ("GET",)),
        ("/api/v1/energy/history", ("GET",)),
        # Added in Task 15D: loopback clients only, read-only
        ("/api/v1/energy/recommendations", ("GET",)),
        # Added in Task 15F-B: loopback clients only, read-only
        ("/api/v1/energy/savings-simulation", ("GET",)),
    }


def test_root_response_unchanged(client):
    assert client.get("/").json() == {
        "project": "Adaptive Learning Green Smart Home",
        "message": "Backend API is running",
        "version": "1.0.0",
    }


def test_dashboard_origin_still_allowed(client):
    allowed = client.options(
        "/api/occupancy/predict",
        headers={
            "Origin": "http://127.0.0.1:5500",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert allowed.status_code == 200
    assert (allowed.headers["access-control-allow-origin"]
            == "http://127.0.0.1:5500")

    other = client.options(
        "/api/occupancy/predict",
        headers={
            "Origin": "http://localhost:5500",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert "access-control-allow-origin" not in other.headers


def test_demo_predictions_unchanged(client):
    occupancy = client.post("/api/occupancy/predict", json=OCCUPANCY_DEMO)
    assert occupancy.status_code == 200
    prediction = occupancy.json()["prediction"]
    assert prediction["occupancy_probability"] == 0.9833333333333333
    assert prediction["threshold"] == 0.6
    assert prediction["status"] == "Occupied"

    energy = client.post("/api/energy/predict", json=ENERGY_DEMO)
    assert energy.status_code == 200
    prediction = energy.json()["prediction"]
    assert prediction["predicted_energy"] == 55.253328259294484
    assert prediction["prediction_horizon_minutes"] == 10

    fan = client.post("/api/anomaly/demo/predict",
                      json={"appliance": "Fan", "power_w": 85.0, "state": 1})
    assert fan.json()["prediction"]["anomaly_score"] == 0.19430900059564493
    assert fan.json()["prediction"]["status"] == "Anomaly"

    led = client.post("/api/anomaly/demo/predict",
                      json={"appliance": "LED", "power_w": 15.0, "state": 1})
    assert led.json()["prediction"]["anomaly_score"] == 0.13115959374338348
    assert led.json()["prediction"]["status"] == "Normal"
