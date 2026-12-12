"""Task 12 tests: the software telemetry simulator (simulator/).

Integration tests send the simulator's requests to the real FastAPI
application (FastAPI's TestClient is an httpx.Client, which the
simulator's client accepts) with a temporary database and test keys.
HTTP error handling is tested with httpx.MockTransport. The development
database data/smart_home.db is never used.
"""

import dataclasses
import hashlib
import itertools
import json
import math
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import main as backend
from backend.api.telemetry_schemas import DEVICE_ID_PATTERN, TelemetryRequest
from backend.database import connect, initialize_database
from simulator import config as sim_config
from simulator import main as sim_main
from simulator import scenarios as sc
from simulator import verify
from simulator.client import TelemetryClient
from simulator.device import (
    SequenceLookupError,
    SimulatedDevice,
    build_payload,
    format_timestamp,
    highest_stored_sequence,
    initial_sequence
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SIMULATOR_DIR = PROJECT_ROOT / "simulator"

# Test credentials (not real secrets)
SIMULATOR_KEY = "test-simulator-key-for-sim-0001"
DEVICE_KEY = "test-esp32-key-for-sim-00000001"
FIXED_TIME = datetime(2026, 12, 12, 10, 15, 0, 123456, tzinfo=timezone.utc)

TABLES = ("devices", "sensor_readings", "occupancy_predictions",
          "appliance_readings", "anomaly_events")


# ---------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------

@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "simulator_test.db"
    initialize_database(path)
    return path


@pytest.fixture
def backend_app(db_path, monkeypatch):
    """The real backend with the temporary database and test keys."""
    monkeypatch.setattr(backend, "settings", dataclasses.replace(
        backend.settings, db_path=db_path, device_api_key=DEVICE_KEY,
        simulator_api_key=SIMULATOR_KEY))
    return TestClient(backend.app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def clean_anomaly_history():
    backend.anomaly_service.reset_history()
    backend.anomaly_service.clear_device_history()
    yield
    backend.anomaly_service.reset_history()
    backend.anomaly_service.clear_device_history()


@pytest.fixture
def sim_env(db_path):
    return {"SMART_HOME_SIMULATOR_API_KEY": SIMULATOR_KEY,
            "SMART_HOME_DB_PATH": str(db_path),
            "SMART_HOME_SIMULATOR_INTERVAL": "0"}


class Output:
    def __init__(self):
        self.lines = []

    def __call__(self, line=""):
        self.lines.append(str(line))

    @property
    def text(self):
        return "\n".join(self.lines)


def run_cli(args, env, http, sleep=lambda seconds: None):
    out = Output()
    code = sim_main.main(args, env=env, http=http, out=out, sleep=sleep)
    return code, out


def counts(db_path):
    with connect(db_path) as conn:
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in TABLES}


def rows(db_path, sql, params=()):
    with connect(db_path) as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def all_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from all_keys(item)


def all_payloads(variation=False, seed=42):
    device = SimulatedDevice("sim-room-01", 0, clock=lambda: FIXED_TIME)
    for scenario, _, step in sc.generate(list(sc.SCENARIOS.values()),
                                         variation=variation, seed=seed):
        payload = device.build(step)
        device.mark_stored(payload["sequence"])
        yield scenario, payload


class RecordingClient(TelemetryClient):
    """Keeps every Submission, so tests can compare the database with
    what the API actually answered."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.results = []

    def submit(self, payload):
        result = super().submit(payload)
        self.results.append((payload, result))
        return result


def mock_http(responses):
    """httpx client answering from a list: an int status (with a JSON
    body), a (status, body) pair, or an exception to raise. Records the
    requests."""
    requests = []
    answers = iter(responses)

    def handler(request):
        requests.append(request)
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        status, body = answer if isinstance(answer, tuple) else (answer, {})
        return httpx.Response(status, json=body)

    http = httpx.Client(base_url="http://simulated-backend",
                        transport=httpx.MockTransport(handler))
    return http, requests


def make_client(http, **kwargs):
    kwargs.setdefault("sleep", lambda seconds: None)
    return TelemetryClient("http://unused", SIMULATOR_KEY, http=http,
                           **kwargs)


def sample_payload(sequence=5):
    return build_payload("sim-room-01", sequence,
                         sc.SCENARIOS["A"].steps[0], FIXED_TIME)


DUPLICATE = (409, {"detail": "Telemetry with this device_id and sequence "
                             "has already been processed."})
OUT_OF_ORDER = (409, {"detail": "Sequence must be greater than the last "
                                "accepted sequence for this device."})
OK_BODY = {"success": True}


# ---------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------

def test_default_configuration():
    config = sim_config.load_config({"SMART_HOME_SIMULATOR_API_KEY": "k"})
    assert config.api_url == "http://127.0.0.1:8000"
    assert config.device_id == "sim-room-01"
    assert config.interval == 2.0
    assert config.seed == 42
    assert config.db_path == (PROJECT_ROOT / "data" / "smart_home.db").resolve()


def test_configuration_from_environment(tmp_path):
    config = sim_config.load_config({
        "SMART_HOME_SIMULATOR_API_KEY": SIMULATOR_KEY,
        "SMART_HOME_SIMULATOR_DEVICE_ID": "sim-lab-2",
        "SMART_HOME_API_URL": "http://localhost:8001/",
        "SMART_HOME_SIMULATOR_INTERVAL": "0.5",
        "SMART_HOME_SIMULATOR_SEED": "7",
        "SMART_HOME_DB_PATH": str(tmp_path / "x.db"),
    })
    assert (config.device_id, config.api_url, config.interval,
            config.seed) == ("sim-lab-2", "http://localhost:8001", 0.5, 7)
    assert config.db_path == (tmp_path / "x.db").resolve()


def test_missing_key_is_an_error_that_names_the_variable():
    with pytest.raises(sim_config.SimulatorConfigError,
                       match="SMART_HOME_SIMULATOR_API_KEY"):
        sim_config.load_config({})


def test_key_is_not_required_for_read_only_verification():
    assert sim_config.load_config({}, require_key=False).api_key is None


def test_key_is_hidden_from_repr():
    config = sim_config.load_config(
        {"SMART_HOME_SIMULATOR_API_KEY": SIMULATOR_KEY})
    assert SIMULATOR_KEY not in repr(config)
    client = TelemetryClient("http://127.0.0.1:8000", SIMULATOR_KEY)
    assert SIMULATOR_KEY not in repr(client)
    client.close()


@pytest.mark.parametrize("name, value", [
    ("SIMULATOR_DEVICE_ID", "bad id"),
    ("SIMULATOR_DEVICE_ID", "-x"),
    ("SIMULATOR_DEVICE_ID", "x" * 65),
    ("API_URL", "ftp://127.0.0.1"),
    ("API_URL", "127.0.0.1:8000"),
    ("API_URL", "http://user:pw@127.0.0.1"),
    ("API_URL", "http://127.0.0.1:8000/?a=1"),
    ("SIMULATOR_INTERVAL", "-1"),
    ("SIMULATOR_INTERVAL", "nan"),
    ("SIMULATOR_INTERVAL", "inf"),
    ("SIMULATOR_INTERVAL", "soon"),
    ("SIMULATOR_SEED", "1.5"),
])
def test_invalid_setting_is_rejected(name, value):
    with pytest.raises(sim_config.SimulatorConfigError):
        sim_config.load_config({"SMART_HOME_SIMULATOR_API_KEY": "k",
                                "SMART_HOME_" + name: value})


def test_device_id_rule_matches_the_backend():
    assert sim_config.DEVICE_ID_PATTERN == DEVICE_ID_PATTERN


def test_cli_without_key_exits_with_configuration_error(db_path):
    code, out = run_cli(["--once"], {"SMART_HOME_DB_PATH": str(db_path)},
                        http=None)
    assert code == 2
    assert "SMART_HOME_SIMULATOR_API_KEY" in out.text
    assert counts(db_path)["sensor_readings"] == 0


# ---------------------------------------------------------------
# Payload
# ---------------------------------------------------------------

def test_payload_has_exactly_the_api_fields():
    payload = sample_payload()
    assert set(payload) == {"device_id", "sequence", "timestamp",
                            "environment", "appliances"}
    assert set(payload["environment"]) == {"temperature", "humidity",
                                           "light", "co2"}
    assert set(payload["appliances"]) == {"Fan", "LED"}
    for appliance in ("Fan", "LED"):
        assert set(payload["appliances"][appliance]) == {"state", "power_w"}


@pytest.mark.parametrize("variation", [False, True])
def test_no_client_controlled_source_type_or_humidity_ratio(variation):
    forbidden = {"source", "device_type", "humidity_ratio",
                 "HumidityRatio"}
    for _, payload in all_payloads(variation):
        assert forbidden.isdisjoint(all_keys(payload))


@pytest.mark.parametrize("variation, seed", [(False, 42), (True, 42),
                                             (True, 1), (True, 2026)])
def test_every_payload_passes_backend_validation(variation, seed):
    for _, payload in all_payloads(variation, seed):
        TelemetryRequest.model_validate_json(
            json.dumps(payload, allow_nan=False))


def test_numeric_fields_are_json_numbers():
    for _, payload in all_payloads(True):
        for value in payload["environment"].values():
            assert type(value) is float and math.isfinite(value)
        for appliance in payload["appliances"].values():
            assert type(appliance["state"]) is int
            assert appliance["state"] in (0, 1)
            assert type(appliance["power_w"]) is float
        assert type(payload["sequence"]) is int


def test_timestamp_is_utc_with_milliseconds():
    payload = sample_payload()
    assert payload["timestamp"] == "2026-12-12T10:15:00.123Z"
    parsed = datetime.fromisoformat(payload["timestamp"].replace("Z",
                                                                 "+00:00"))
    assert parsed.utcoffset() == timedelta(0)


def test_timestamp_from_another_zone_is_converted_to_utc():
    moment = datetime(2026, 12, 12, 15, 15, tzinfo=timezone(
        timedelta(hours=5)))
    assert format_timestamp(moment) == "2026-12-12T10:15:00.000Z"


def test_naive_timestamp_is_refused():
    with pytest.raises(ValueError):
        format_timestamp(datetime(2026, 12, 12, 10, 15))


def test_device_uses_its_id_and_increasing_sequences():
    payloads = [p for _, p in all_payloads()]
    assert {p["device_id"] for p in payloads} == {"sim-room-01"}
    assert re.match(DEVICE_ID_PATTERN, "sim-room-01")
    assert [p["sequence"] for p in payloads] == list(range(len(payloads)))


def test_sequence_moves_only_when_marked_stored():
    device = SimulatedDevice("sim-room-01", 7, clock=lambda: FIXED_TIME)
    step = sc.SCENARIOS["A"].steps[0]
    assert device.build(step)["sequence"] == 7
    assert device.build(step)["sequence"] == 7      # not stored yet
    device.mark_stored(7)
    assert device.build(step)["sequence"] == 8
    with pytest.raises(ValueError):
        device.mark_stored(5)


# ---------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------

def test_six_documented_scenarios():
    assert list(sc.SCENARIOS) == ["A", "B", "C", "D", "E", "F"]
    for scenario in sc.SCENARIOS.values():
        for text in (scenario.name, scenario.purpose, scenario.values,
                     scenario.expected, scenario.limitations):
            assert text.strip()
        assert len(scenario.steps) >= 6


@pytest.mark.parametrize("name, key", [("A", "A"), ("c", "C"),
                                       ("occupied", "A"), ("FAN-HIGH", "C"),
                                       ("shutdown", "E"),
                                       ("transition", "F")])
def test_scenario_lookup(name, key):
    assert sc.get_scenario(name).key == key


def test_unknown_scenario_is_refused():
    with pytest.raises(ValueError, match="Unknown scenario"):
        sc.get_scenario("G")


def steps(variation=False, seed=42):
    return [(s.key, step) for s, _, step in
            sc.generate(list(sc.SCENARIOS.values()), variation=variation,
                        seed=seed)]


def test_same_seed_gives_identical_readings():
    assert steps(True, 7) == steps(True, 7)


def test_different_seed_gives_different_readings():
    assert steps(True, 7) != steps(True, 8)


def test_fixed_profiles_ignore_the_seed():
    assert steps(False, 1) == steps(False, 99)
    fixed = [step for _, step in steps(False)]
    original = [step for s in sc.SCENARIOS.values() for step in s.steps]
    assert fixed == original


@pytest.mark.parametrize("variation", [False, True])
def test_power_is_consistent_with_state(variation):
    for key, step in steps(variation):
        for state, power in ((step.fan_state, step.fan_power),
                             (step.led_state, step.led_power)):
            assert state in (0, 1)
            assert power >= 0
            if state == 0:
                assert power == 0.0
            elif power == 0.0:
                # ON with 0 W only as the injected shutdown fault
                assert key == "E" and "0 W" in step.note


@pytest.mark.parametrize("variation", [False, True])
def test_no_impossible_or_invalid_values(variation):
    for _, step in steps(variation):
        for name, limits in sc.INDOOR_LIMITS.items():
            value = getattr(step, name)
            assert math.isfinite(value)
            assert limits[0] <= value <= limits[1]
        assert 0 <= step.fan_power <= 250       # backend Fan limit
        assert 0 <= step.led_power <= 100       # backend LED limit


def test_scenario_a_is_occupied_with_normal_appliances():
    for step in sc.SCENARIOS["A"].steps:
        assert step.light > 300 and step.co2 > 900
        assert step.fan_state == step.led_state == 1
        assert 40 <= step.fan_power <= 50 and 11 <= step.led_power <= 13


def test_scenario_b_is_unoccupied_with_appliances_off():
    for step in sc.SCENARIOS["B"].steps:
        assert step.light == 0 and step.co2 < 500
        assert step.fan_state == step.led_state == 0
        assert step.fan_power == step.led_power == 0.0


def test_scenario_c_fan_power_is_far_above_normal():
    fan = [s.fan_power for s in sc.SCENARIOS["C"].steps]
    assert [p for p in fan if p >= 100] == [100.0, 101.0]
    assert all(s.fan_state == 1 for s in sc.SCENARIOS["C"].steps)
    assert all(11 <= s.led_power <= 13 for s in sc.SCENARIOS["C"].steps)


def test_scenario_d_led_power_is_far_above_normal():
    led = [s.led_power for s in sc.SCENARIOS["D"].steps]
    assert [p for p in led if p >= 30] == [35.0, 35.5]
    assert all(s.led_state == 1 for s in sc.SCENARIOS["D"].steps)
    assert all(40 <= s.fan_power <= 50 for s in sc.SCENARIOS["D"].steps)


def test_scenario_e_appliance_on_with_zero_power():
    faults = [s for s in sc.SCENARIOS["E"].steps if s.fan_power == 0.0]
    assert len(faults) == 2
    assert all(s.fan_state == 1 for s in faults)
    assert all(11 <= s.led_power <= 13 for s in sc.SCENARIOS["E"].steps)


def test_scenario_f_switches_both_appliances_off_and_on():
    f = sc.SCENARIOS["F"].steps
    fan = [s.fan_state for s in f]
    led = [s.led_state for s in f]
    for states in (fan, led):
        assert states[0] == 1 and states[-1] == 1 and 0 in states
        changes = sum(a != b for a, b in zip(states, states[1:]))
        assert changes == 2                     # OFF once, ON once
    # Light follows the LED (no daylight in the simulated room)
    assert all((s.light > 0) == (s.led_state == 1) for s in f)


@pytest.mark.parametrize("variation", [False, True])
def test_scenario_f_environment_changes_gradually(variation):
    f = [step for key, step in steps(variation) if key == "F"]
    for before, after in zip(f, f[1:]):
        assert abs(after.temperature - before.temperature) <= 0.5
        assert abs(after.humidity - before.humidity) <= 1.0
        assert abs(after.co2 - before.co2) <= 150


def test_variation_keeps_states_and_zero_power():
    fixed = steps(False)
    varied = steps(True)
    for (_, a), (_, b) in zip(fixed, varied):
        assert (a.fan_state, a.led_state) == (b.fan_state, b.led_state)
        assert (a.fan_power == 0) == (b.fan_power == 0)
        assert (a.led_power == 0) == (b.led_power == 0)
        assert (a.light == 0) == (b.light == 0)
        assert abs(a.fan_power - b.fan_power) < 3


def test_count_repeats_the_steps_and_continuous_never_ends():
    a = sc.SCENARIOS["A"]
    assert len(list(sc.generate([a], count=14))) == 14
    assert [n for _, n, _ in sc.generate([a], count=8)] == [1, 2, 3, 4, 5,
                                                           6, 1, 2]
    endless = sc.generate([a], continuous=True)
    assert len(list(itertools.islice(endless, 50))) == 50


# ---------------------------------------------------------------
# HTTP client (httpx.MockTransport)
# ---------------------------------------------------------------

def test_successful_response():
    http, requests = mock_http([(200, OK_BODY)])
    result = make_client(http).submit(sample_payload())
    assert (result.outcome, result.status_code, result.attempts) == (
        "stored", 200, 1)
    assert result.stored
    request = requests[0]
    assert request.url.path == "/api/v1/telemetry"
    assert request.headers["X-Device-Key"] == SIMULATOR_KEY
    assert json.loads(request.content) == sample_payload()


@pytest.mark.parametrize("status, words", [
    (401, "SMART_HOME_SIMULATOR_API_KEY"),
    (403, "registered as an ESP32"),
    (503, "not configured"),
])
def test_permanent_errors_are_not_retried(status, words):
    http, requests = mock_http([(status, {"detail": "x"})])
    result = make_client(http).submit(sample_payload())
    assert result.outcome == "rejected" and result.status_code == status
    assert len(requests) == 1
    assert words in result.message


def test_validation_error_is_not_retried():
    detail = [{"loc": ["body", "environment", "co2"],
               "msg": "Input should be less than or equal to 10000"}]
    http, requests = mock_http([(422, {"detail": detail})])
    result = make_client(http).submit(sample_payload())
    assert result.outcome == "rejected" and len(requests) == 1
    assert "environment.co2" in result.message


def test_duplicate_on_first_attempt_is_rejected_not_resent():
    http, requests = mock_http([DUPLICATE])
    result = make_client(http).submit(sample_payload())
    assert result.outcome == "rejected"
    assert len(requests) == 1
    assert "not resent" in result.message


def test_out_of_order_is_rejected():
    http, requests = mock_http([OUT_OF_ORDER])
    result = make_client(http).submit(sample_payload())
    assert result.outcome == "rejected" and len(requests) == 1
    assert "not greater" in result.message


def test_server_error_is_retried_with_the_same_payload():
    http, requests = mock_http([(500, {"detail": "x"}), (200, OK_BODY)])
    result = make_client(http).submit(sample_payload())
    assert result.outcome == "stored" and result.attempts == 2
    assert requests[0].content == requests[1].content


def test_timeout_is_retried_with_the_same_payload_and_sequence():
    http, requests = mock_http([httpx.ReadTimeout("slow"), (200, OK_BODY)])
    delays = []
    result = make_client(http, sleep=delays.append).submit(
        sample_payload(sequence=42))
    assert result.outcome == "stored" and result.attempts == 2
    assert requests[0].content == requests[1].content
    assert json.loads(requests[1].content)["sequence"] == 42
    assert delays == [1.0]


def test_duplicate_after_timeout_means_stored_earlier():
    http, requests = mock_http([httpx.ReadTimeout("slow"), DUPLICATE])
    result = make_client(http).submit(sample_payload())
    assert result.outcome == "stored_before" and result.stored
    assert requests[0].content == requests[1].content


def test_unanswered_attempts_end_as_failed():
    http, requests = mock_http([httpx.ConnectError("refused")] * 2
                               + [(500, {})])
    result = make_client(http, max_attempts=3).submit(sample_payload())
    assert result.outcome == "failed" and not result.stored
    assert len(requests) == 3
    assert len({r.content for r in requests}) == 1


def test_connection_timeout_is_retried():
    http, requests = mock_http([httpx.ConnectTimeout("no route"),
                                (200, OK_BODY)])
    assert make_client(http).submit(sample_payload()).outcome == "stored"


def test_client_requires_a_key():
    with pytest.raises(ValueError):
        TelemetryClient("http://127.0.0.1:8000", "")


def test_timeouts_are_configured():
    client = TelemetryClient("http://127.0.0.1:8000", SIMULATOR_KEY,
                             connect_timeout=2.5, read_timeout=7.0)
    assert client.http.timeout.connect == 2.5
    assert client.http.timeout.read == 7.0
    client.close()


# ---------------------------------------------------------------
# Sequence handling
# ---------------------------------------------------------------

def test_start_at_zero_without_a_database(tmp_path):
    missing = tmp_path / "missing.db"
    assert initial_sequence(missing, "sim-room-01")[0] == 0
    assert not missing.exists()           # the lookup did not create it


def test_start_at_zero_for_a_new_device(db_path):
    assert initial_sequence(db_path, "sim-room-01")[0] == 0


def test_existing_device_continues_after_its_highest_sequence(
        backend_app, db_path, sim_env):
    code, _ = run_cli(["--scenario", "A", "--count", "3"], sim_env,
                      backend_app)
    assert code == 0
    assert highest_stored_sequence(db_path, "sim-room-01") == 2
    assert initial_sequence(db_path, "sim-room-01")[0] == 3

    # A second run continues at 3; nothing is reset
    code, out = run_cli(["--scenario", "B", "--count", "2"], sim_env,
                        backend_app)
    assert code == 0
    assert "continuing at 3" in out.text
    assert [r["sequence"] for r in rows(
        db_path, "SELECT sequence FROM sensor_readings ORDER BY id")] == [
        0, 1, 2, 3, 4]


def test_sequence_lookup_is_read_only(backend_app, db_path, sim_env):
    run_cli(["--scenario", "A", "--count", "2"], sim_env, backend_app)
    before = hashlib.sha256(db_path.read_bytes()).hexdigest()
    for _ in range(3):
        highest_stored_sequence(db_path, "sim-room-01")
    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == before


def test_lookup_on_a_file_without_tables_is_an_error(tmp_path):
    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    with pytest.raises(SequenceLookupError, match="--start-sequence"):
        highest_stored_sequence(empty, "sim-room-01")


def test_start_sequence_override(db_path):
    assert initial_sequence(db_path, "sim-room-01", override=500)[0] == 500
    with pytest.raises(ValueError):
        initial_sequence(db_path, "sim-room-01", override=-1)


def test_no_silent_sequence_reset(backend_app, db_path, sim_env):
    """Restarting at 0 for a device that already has readings is
    rejected by the server; the simulator stops instead of searching
    for a number that works."""
    run_cli(["--scenario", "A", "--count", "3"], sim_env, backend_app)
    before = counts(db_path)
    code, out = run_cli(["--scenario", "A", "--start-sequence", "0"],
                        sim_env, backend_app)
    assert code == 1
    assert "HTTP 409" in out.text and "REJECTED" in out.text
    assert "Next sequence for sim-room-01: 0" in out.text
    assert counts(db_path) == before
    assert out.text.count("[SIMULATED]") == 1   # stopped at once


def test_failed_submission_does_not_advance_the_sequence(db_path, sim_env):
    http, requests = mock_http([(500, {})] * 3)
    code, out = run_cli(["--scenario", "A", "--start-sequence", "9"],
                        sim_env, http)
    assert code == 1
    assert len(requests) == 3
    assert {json.loads(r.content)["sequence"] for r in requests} == {9}
    assert "Next sequence for sim-room-01: 9" in out.text
    assert "NOT CONFIRMED" in out.text


def test_failed_reading_is_retried_later_with_the_same_sequence(
        backend_app, db_path, sim_env, monkeypatch):
    real_store = backend.telemetry_service._store
    calls = []

    def fail_once(*args, **kwargs):
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError("simulated database failure")
        return real_store(*args, **kwargs)

    monkeypatch.setattr(backend.telemetry_service, "_store", fail_once)
    code, out = run_cli(["--scenario", "A", "--count", "2"], sim_env,
                        backend_app)
    assert code == 0
    assert "after 2 attempts" in out.text
    assert [r["sequence"] for r in rows(
        db_path, "SELECT sequence FROM sensor_readings ORDER BY id")] == [
        0, 1]


def test_stored_before_advances_without_resending(db_path, sim_env):
    http, requests = mock_http([httpx.ReadTimeout("slow"), DUPLICATE,
                                (200, None)])
    # The third answer would be for the next reading; --once stops first
    code, out = run_cli(["--scenario", "A", "--once",
                         "--start-sequence", "4"], sim_env, http)
    assert code == 0
    assert "STORED EARLIER" in out.text
    assert "Next sequence for sim-room-01: 5" in out.text
    assert len(requests) == 2


# ---------------------------------------------------------------
# Integration with the real endpoint (temporary database)
# ---------------------------------------------------------------

def run_recorded(backend_app, scenario_keys, device_id="sim-room-01",
                 start=0, **generate_options):
    client = RecordingClient("http://unused", SIMULATOR_KEY,
                             http=backend_app, sleep=lambda s: None)
    device = SimulatedDevice(device_id, start)
    out = Output()
    summary = sim_main.run(
        device, client,
        sc.generate([sc.SCENARIOS[k] for k in scenario_keys],
                    **generate_options),
        out=out)
    return summary, client.results, out


def test_scenario_a_is_stored_through_the_api(backend_app, db_path):
    summary, results, out = run_recorded(backend_app, ["A"])
    assert summary.exit_code == 0 and summary.stored == 6
    assert all(r.outcome == "stored" for _, r in results)
    assert counts(db_path) == {"devices": 1, "sensor_readings": 6,
                               "occupancy_predictions": 6,
                               "appliance_readings": 12,
                               "anomaly_events": 0}


def test_device_is_registered_as_a_simulator(backend_app, db_path):
    run_recorded(backend_app, ["A"])
    device = rows(db_path, "SELECT * FROM devices")[0]
    assert device["device_id"] == "sim-room-01"
    assert device["device_type"] == "simulator"
    assert device["name"] == "Software simulator sim-room-01"
    assert device["last_seen_at"] == rows(
        db_path, "SELECT MAX(received_at) AS t FROM sensor_readings")[0]["t"]


def test_all_readings_are_marked_simulated(backend_app, db_path):
    summary, results, _ = run_recorded(backend_app, list("ABCDEF"))
    assert summary.stored == sum(len(s.steps) for s in
                                 sc.SCENARIOS.values())
    assert {r["source"] for r in rows(
        db_path, "SELECT DISTINCT source FROM sensor_readings")} == {
        "simulated"}
    assert {r.body["source"] for _, r in results} == {"simulated"}


def test_sensor_and_appliance_readings_match_payloads(backend_app, db_path):
    _, results, _ = run_recorded(backend_app, ["F"])
    for payload, result in results:
        reading = rows(db_path, "SELECT * FROM sensor_readings WHERE "
                       "sequence = ?", (payload["sequence"],))[0]
        for field, value in payload["environment"].items():
            assert reading[field] == value
        assert reading["device_timestamp"] == payload["timestamp"]
        appliances = {a["appliance_name"]: a for a in rows(
            db_path, "SELECT * FROM appliance_readings WHERE "
            "sensor_reading_id = ?", (reading["id"],))}
        for name in ("Fan", "LED"):
            assert appliances[name]["state"] == (
                payload["appliances"][name]["state"])
            assert appliances[name]["power_w"] == (
                payload["appliances"][name]["power_w"])


def test_occupancy_predictions_match_api_responses(backend_app, db_path):
    _, results, _ = run_recorded(backend_app, ["A", "B"])
    stored = rows(db_path, "SELECT r.sequence, p.predicted_status, "
                  "p.occupancy_probability, p.threshold FROM "
                  "occupancy_predictions p JOIN sensor_readings r ON "
                  "r.id = p.sensor_reading_id ORDER BY r.sequence")
    assert len(stored) == len(results)
    for (payload, result), row in zip(results, stored):
        occupancy = result.body["occupancy"]
        assert row["sequence"] == payload["sequence"]
        assert row["predicted_status"] == occupancy["status"]
        assert row["occupancy_probability"] == (
            occupancy["occupancy_probability"])
        assert row["threshold"] == 0.60
    statuses = [r.body["occupancy"]["status"] for _, r in results]
    assert statuses[:6] == ["Occupied"] * 6       # scenario A
    assert statuses[6:] == ["Unoccupied"] * 6     # scenario B


@pytest.mark.parametrize("key", list("ABCDEF"))
def test_anomaly_events_are_exactly_what_the_models_reported(backend_app,
                                                             db_path, key):
    """An event is stored only when the API reported an anomaly; nothing
    is assumed from the scenario design."""
    _, results, _ = run_recorded(backend_app, [key])
    reported = sorted(
        (payload["sequence"], name)
        for payload, result in results
        for name in ("Fan", "LED")
        if result.body["appliances"][name]["is_anomaly"])
    stored = sorted((r["sequence"], r["appliance_name"]) for r in rows(
        db_path, "SELECT s.sequence, a.appliance_name FROM anomaly_events e "
        "JOIN appliance_readings a ON a.id = e.appliance_reading_id "
        "JOIN sensor_readings s ON s.id = a.sensor_reading_id"))
    assert stored == reported


def test_injected_faults_detected_by_the_current_models(backend_app):
    """Records what the current models actually report for the fault
    steps (fixed profiles, new device each time)."""
    flagged = {}
    for key, appliance in (("C", "Fan"), ("D", "LED"), ("E", "Fan")):
        backend.anomaly_service.clear_device_history()
        _, results, _ = run_recorded(backend_app, [key],
                                     device_id=f"sim-{key.lower()}")
        flagged[key] = [n + 1 for n, (_, r) in enumerate(results)
                        if r.body["appliances"][appliance]["is_anomaly"]]
    # Fault at steps 4-5; step 6 is the first normal reading after it
    assert flagged == {"C": [4, 5, 6], "D": [4, 5, 6], "E": [4, 5, 6]}


def test_console_output_distinguishes_submitted_accepted_and_predicted(
        backend_app, sim_env):
    code, out = run_cli(["--scenario", "C"], sim_env, backend_app)
    assert code == 0
    text = out.text
    assert "SOFTWARE SIMULATOR - synthetic readings, not hardware data" in text
    assert text.count("[SIMULATED] sim-room-01") == 7
    assert text.count("  Submitted : ") == 7
    assert text.count("  HTTP 200  : ACCEPTED") == 7
    assert text.count("  Predicted : Occupancy ") == 7
    assert "Fan fault injected: about 100 W while ON" in text
    assert "Fan ANOMALY (score" in text
    assert "source=simulated" in text
    assert "key: set (hidden)" in text


def test_key_never_appears_in_output(backend_app, sim_env, db_path):
    outputs = [run_cli(["--scenario", "A", "--once"], sim_env,
                       backend_app)[1]]
    bad_env = dict(sim_env, SMART_HOME_SIMULATOR_API_KEY="wrong-key-000000000")
    outputs.append(run_cli(["--once"], bad_env, backend_app)[1])
    for out in outputs:
        assert SIMULATOR_KEY not in out.text
        assert "wrong-key-000000000" not in out.text


def test_wrong_key_is_rejected_and_nothing_stored(backend_app, db_path,
                                                  sim_env):
    env = dict(sim_env, SMART_HOME_SIMULATOR_API_KEY="wrong-key-000000000")
    code, out = run_cli(["--scenario", "A"], env, backend_app)
    assert code == 1
    assert "HTTP 401" in out.text and "REJECTED" in out.text
    assert counts(db_path)["sensor_readings"] == 0


def test_esp32_device_id_cannot_be_used_by_the_simulator(backend_app,
                                                         db_path, sim_env):
    body = build_payload("esp32-room-01", 0, sc.SCENARIOS["A"].steps[0],
                         datetime.now(timezone.utc))
    assert backend_app.post("/api/v1/telemetry", json=body, headers={
        "X-Device-Key": DEVICE_KEY}).status_code == 200
    code, out = run_cli(["--once", "--device-id", "esp32-room-01"],
                        sim_env, backend_app)
    assert code == 1
    assert "HTTP 403" in out.text
    assert counts(db_path)["sensor_readings"] == 1


def test_once_sends_a_single_reading(backend_app, db_path, sim_env):
    code, out = run_cli(["--scenario", "D", "--once"], sim_env, backend_app)
    assert code == 0
    assert counts(db_path)["sensor_readings"] == 1


def test_all_runs_every_scenario_in_order(backend_app, db_path, sim_env):
    code, out = run_cli(["--scenario", "all"], sim_env, backend_app)
    assert code == 0
    for key in "ABCDEF":
        assert f"scenario {key}:" in out.text
    assert counts(db_path)["sensor_readings"] == 43


def test_continuous_mode_stops_safely_on_ctrl_c(backend_app, db_path,
                                                sim_env):
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 9:
            raise KeyboardInterrupt

    env = dict(sim_env, SMART_HOME_SIMULATOR_INTERVAL="0.25")
    code, out = run_cli(["--scenario", "A", "--continuous"], env,
                        backend_app, sleep=sleep)
    assert code == 130
    assert "Interrupted (Ctrl+C)" in out.text
    assert set(sleeps) == {0.25}
    assert counts(db_path)["sensor_readings"] == 9
    # The next run continues after the last stored reading
    assert initial_sequence(db_path, "sim-room-01")[0] == 9


def test_variation_run_is_accepted(backend_app, db_path, sim_env):
    code, _ = run_cli(["--scenario", "all", "--vary", "--seed", "7"],
                      sim_env, backend_app)
    assert code == 0
    assert counts(db_path)["sensor_readings"] == 43


# ---------------------------------------------------------------
# Read-only verification
# ---------------------------------------------------------------

def test_verify_reports_what_was_stored(backend_app, db_path, sim_env):
    _, results, _ = run_recorded(backend_app, ["C"])
    data = verify.collect(db_path, "sim-room-01", last=3)
    assert data["device"]["device_type"] == "simulator"
    assert data["counts"] == {"sensor_readings": 7,
                              "occupancy_predictions": 7,
                              "appliance_readings": 14,
                              "anomaly_events": sum(
                                  r.body["records_persisted"]
                                  ["anomaly_events"] for _, r in results)}
    assert data["sources"] == {"simulated": 7}
    assert data["highest_sequence"] == 6
    assert [r["sequence"] for r in data["recent"]] == [6, 5, 4]

    out = Output()
    assert verify.main(["--last", "3"], env=sim_env, out=out) == 0
    assert "Stored records: sensor_readings 7" in out.text
    assert "(read-only)" in out.text


def test_verify_does_not_change_the_database(backend_app, db_path, sim_env):
    run_recorded(backend_app, ["A"])
    before = hashlib.sha256(db_path.read_bytes()).hexdigest()
    verify.main([], env=sim_env, out=Output())
    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == before


def test_verify_without_database(tmp_path):
    out = Output()
    code = verify.main([], env={"SMART_HOME_DB_PATH": str(
        tmp_path / "none.db")}, out=out)
    assert code == 2
    assert not (tmp_path / "none.db").exists()


def test_verify_unknown_device(db_path, sim_env):
    out = Output()
    assert verify.main(["--device-id", "nobody"], env=sim_env, out=out) == 0
    assert "Device not registered" in out.text


# ---------------------------------------------------------------
# Separation from the backend and the database
# ---------------------------------------------------------------

def simulator_sources():
    return {path.name: path.read_text(encoding="utf-8")
            for path in SIMULATOR_DIR.glob("*.py")}


def test_simulator_does_not_import_the_backend():
    for name, source in simulator_sources().items():
        assert not re.search(r"^\s*(from|import)\s+backend", source,
                             re.MULTILINE), name


def test_simulator_never_writes_to_the_database():
    for name, source in simulator_sources().items():
        code = "\n".join(line for line in source.splitlines()
                         if not line.strip().startswith("#"))
        for statement in ("INSERT", "UPDATE ", "DELETE", "CREATE ", "DROP ",
                          ".commit(", "executescript"):
            assert statement not in code, (name, statement)
        if "sqlite3.connect(" in code:
            assert "mode=ro" in code, name


def test_list_runs_without_a_key():
    result = subprocess.run(
        [sys.executable, "-m", "simulator.main", "--list"], cwd=PROJECT_ROOT,
        capture_output=True, text=True, timeout=60,
        env={"SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", ""),
             "PATH": __import__("os").environ.get("PATH", "")})
    assert result.returncode == 0
    for key in "ABCDEF":
        assert f"\n{key} (" in "\n" + result.stdout


# ---------------------------------------------------------------
# Existing APIs are unaffected
# ---------------------------------------------------------------

def test_demo_endpoint_stays_isolated_from_simulator_history(backend_app):
    run_recorded(backend_app, ["A"])
    before = backend.anomaly_service.device_history_snapshot("sim-room-01")
    for appliance, power, score in (("Fan", 85.0, 0.19430900059564493),
                                    ("LED", 15.0, 0.13115959374338348)):
        response = backend_app.post("/api/anomaly/demo/predict", json={
            "appliance": appliance, "power_w": power, "state": 1})
        assert response.status_code == 200
        assert response.json()["prediction"]["anomaly_score"] == score
    assert backend.anomaly_service.device_history_snapshot(
        "sim-room-01") == before


def test_simulator_does_not_touch_the_shared_live_history(backend_app):
    backend_app.post("/api/anomaly/predict", json={
        "appliance": "Fan", "power_w": 44.0, "state": 1})
    before = (backend.anomaly_service.history["Fan"]["previous_power"],
              list(backend.anomaly_service.history["Fan"]["recent_on_power"]))
    run_recorded(backend_app, ["C"])
    assert (backend.anomaly_service.history["Fan"]["previous_power"],
            list(backend.anomaly_service.history["Fan"]["recent_on_power"])
            ) == before


def test_existing_prediction_apis_still_work(backend_app):
    run_recorded(backend_app, ["A"])
    occupancy = backend_app.post("/api/occupancy/predict", json={
        "temperature": 21.76, "humidity": 31.1333333333333,
        "light": 437.333333333333, "co2": 1029.66666666667,
        "humidity_ratio": 0.00502101089021385})
    assert occupancy.json()["prediction"]["occupancy_probability"] == (
        0.9833333333333333)
    energy = backend_app.post("/api/energy/predict", json={
        "energy_current": 60.0, "energy_lag_1": 60.0, "energy_lag_2": 40.0,
        "energy_lag_3": 60.0, "energy_lag_6": 50.0,
        "energy_rolling_mean_3": 53.333333333333336,
        "energy_rolling_mean_6": 53.333333333333336,
        "time_sin": 0.9537169507482268, "time_cos": 0.3007057995042733,
        "next_day_of_week": 5, "next_is_weekend": 1})
    assert energy.json()["prediction"]["predicted_energy"] == (
        55.253328259294484)
    assert backend_app.get("/health").status_code == 200
