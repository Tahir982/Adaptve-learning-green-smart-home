"""Task 15E: hypothetical energy-savings simulation.

backend/services/savings_simulation.py and the command line
backend/simulate_savings.py. Recommendations are never written by hand
for the valid cases: they come from the real Task 15D service, run on
readings stored with fixed timestamps in a temporary database, at a
fixed evaluation time. No test reads the real clock.
"""

import dataclasses
import inspect
import io
import json
import math
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import main as backend
from backend import simulate_savings as cli
from backend.database import connect, initialize_database, utc_timestamp
from backend.services import recommendation_service
from backend.services import savings_simulation as sim
from backend.services.savings_simulation import (
    SimulationInputError, simulate, simulate_appliance)

T0 = datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc)   # latest reading
NOW = T0 + timedelta(seconds=5)
START = datetime(2026, 12, 12, 16, 0, tzinfo=timezone.utc)


def at(seconds):
    return T0 + timedelta(seconds=seconds)


# ---------------------------------------------------------------
# Stored evidence and real Task 15D recommendations
# ---------------------------------------------------------------

def readings(occupied=0.02, light=455.0, fan=(1, 45.0), led=(1, 12.0),
             start=-660, step=30, end=0):
    rows, t, seq = [], start, 0
    while t <= end:
        rows.append({"t": t, "seq": seq, "occupied": occupied,
                     "light": light, "fan": fan, "led": led})
        t += step
        seq += 1
    return rows


def store(db_path, device_id, rows):
    with connect(db_path) as conn:
        conn.execute("INSERT OR IGNORE INTO devices (device_id, name, "
                     "device_type) VALUES (?, ?, 'simulator')",
                     (device_id, device_id))
        for row in rows:
            moment = utc_timestamp(at(row["t"]))
            reading_id = conn.execute(
                "INSERT INTO sensor_readings (device_id, sequence, "
                "temperature, humidity, light, co2, received_at, source) "
                "VALUES (?, ?, 21.8, 27.0, ?, 450.0, ?, 'simulated')",
                (device_id, row["seq"], row["light"], moment)).lastrowid
            status = "Occupied" if row["occupied"] >= 0.6 else "Unoccupied"
            conn.execute(
                "INSERT INTO occupancy_predictions (sensor_reading_id, "
                "predicted_status, occupancy_probability, threshold, "
                "model_name, created_at) VALUES (?, ?, ?, 0.6, 'test', ?)",
                (reading_id, status, row["occupied"], moment))
            for name in ("fan", "led"):
                state, power = row[name]
                conn.execute(
                    "INSERT INTO appliance_readings (sensor_reading_id, "
                    "appliance_name, state, power_w, received_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (reading_id, name.capitalize() if name == "fan"
                     else "LED", state, power, moment))
        conn.commit()


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "savings.db"
    initialize_database(path)
    return path


def evaluate_15d(db_path, device_id, rows):
    store(db_path, device_id, rows)
    return recommendation_service.recommendations(db_path, device_id, NOW)


@pytest.fixture
def both(db_path):
    """Task 15D result in which Fan and LED are both recommended."""
    result = evaluate_15d(db_path, "dev-both", readings())
    assert [r["appliance_name"] for r in result["recommendations"]] == [
        "Fan", "LED"]
    return {r["appliance_name"]: r for r in result["recommendations"]}


@pytest.fixture
def fan_only(db_path):
    """Task 15D result: Fan recommended, LED suppressed (0.90 < 0.95)."""
    result = evaluate_15d(db_path, "dev-fan", readings(occupied=0.10))
    assert [r["appliance_name"] for r in result["recommendations"]] == [
        "Fan"]
    led = result["suppressed"][0]
    return result["recommendations"][0], [r["code"] for r in led["reasons"]]


def fan(rec, **options):
    return simulate_appliance("Fan", 45.0, "ON", 60, recommendation=rec,
                              **options)


# ---------------------------------------------------------------
# Fan, LED
# ---------------------------------------------------------------

def test_fan_baseline_and_optimized(both):
    result = fan(both["Fan"])
    assert result["status"] == "simulated"
    assert result["baseline"] == {"energy_wh": 45.0, "energy_kwh": 0.045}
    assert result["optimized"] == {"energy_wh": 0.0, "energy_kwh": 0.0}
    assert result["potential_savings"] == {"energy_wh": 45.0,
                                           "energy_kwh": 0.045}
    assert result["percentage_reduction"] == 100.0
    assert result["rule_id"] == "R1_FAN_UNOCCUPIED"
    assert result["source_label"] == "simulated"
    assert result["recommendation_source_label"] == "simulated"
    assert result["simulation_type"] == "hypothetical"
    assert result["assumed_power_w"] == 45.0
    assert result["standby_power_w"] == 0.0
    assert result["duration_seconds"] == 3600.0
    # Default start: the latest supporting reading of the recommendation
    assert result["start"] == T0
    assert result["end"] == T0 + timedelta(hours=1)


def test_led_baseline_and_optimized(both):
    result = simulate_appliance("LED", 12.0, "ON", 90,
                                recommendation=both["LED"], start=START)
    assert result["baseline"]["energy_wh"] == pytest.approx(18.0)
    assert result["baseline"]["energy_kwh"] == pytest.approx(0.018)
    assert result["optimized"]["energy_wh"] == 0.0
    assert result["potential_savings"]["energy_wh"] == pytest.approx(18.0)
    assert result["rule_id"] == "R2_LED_UNOCCUPIED"
    assert result["start"] == START


@pytest.mark.parametrize("minutes, expected_wh", [
    (1, 0.75), (15, 11.25), (60, 45.0), (61, 45.75), (1440, 1080.0)])
def test_constant_power_assumption(both, minutes, expected_wh):
    result = simulate_appliance("Fan", 45.0, "ON", minutes,
                                recommendation=both["Fan"])
    assert result["baseline"]["energy_wh"] == pytest.approx(expected_wh,
                                                            rel=1e-12)
    summary = result_summary = sim._energy(45.0, START, minutes * 60.0)
    assert result_summary.coverage_percent == 100.0
    assert summary.average_power_w == pytest.approx(45.0)
    assert summary.unmeasured_seconds == 0.0


def test_engine_is_the_calculation(both, monkeypatch):
    calls = []
    real = sim.summarize_energy

    def spy(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)
    monkeypatch.setattr(sim, "summarize_energy", spy)
    fan(both["Fan"])
    assert len(calls) == 2           # baseline and optimised


@pytest.mark.parametrize("power, minutes", [
    (45.0, 60), (12.0, 30), (0.5, 7), (4999.9, 1440), (33.3, 17)])
def test_wh_kwh_and_percentage(power, minutes):
    result = sim._energy(power, START, minutes * 60.0)
    assert result.energy_wh == pytest.approx(power * minutes / 60)
    assert result.energy_kwh == pytest.approx(result.energy_wh / 1000)


def test_savings_equal_baseline_minus_optimized(both):
    for name, power in (("Fan", 45.0), ("LED", 12.0)):
        result = simulate_appliance(name, power, "ON", 45,
                                    recommendation=both[name])
        assert result["potential_savings"]["energy_wh"] == (
            result["baseline"]["energy_wh"]
            - result["optimized"]["energy_wh"])
        assert result["optimized"]["energy_wh"] <= \
            result["baseline"]["energy_wh"]
        assert result["percentage_reduction"] == pytest.approx(
            100 * result["potential_savings"]["energy_wh"]
            / result["baseline"]["energy_wh"])


# ---------------------------------------------------------------
# Combined
# ---------------------------------------------------------------

def test_combined_both_recommended(both):
    report = simulate([
        {"appliance": "Fan", "power_w": 45.0, "state": "ON",
         "recommendation": both["Fan"]},
        {"appliance": "LED", "power_w": 12.0, "state": "ON",
         "recommendation": both["LED"]}], 60)
    totals = report["totals"]
    assert report["status"] == "simulated"
    assert totals["baseline"]["energy_wh"] == pytest.approx(57.0)
    assert totals["optimized"]["energy_wh"] == 0.0
    assert totals["potential_savings"]["energy_wh"] == pytest.approx(57.0)
    assert totals["potential_savings"]["energy_kwh"] == pytest.approx(0.057)
    assert totals["percentage_reduction"] == pytest.approx(100.0)
    assert totals["appliances_switched_off_hypothetically"] == ["Fan", "LED"]
    for key in ("baseline", "optimized", "potential_savings"):
        assert totals[key]["energy_wh"] == pytest.approx(sum(
            a[key]["energy_wh"] for a in report["appliances"]))
    assert report["automatic_control"] is False
    assert report["stored"] is False
    assert report["savings_type"] == "simulated_potential"


def test_combined_only_fan_recommended(fan_only):
    rec, led_reasons = fan_only
    assert led_reasons == ["confidence_below_threshold"]
    report = simulate([
        {"appliance": "Fan", "power_w": 45.0, "state": "ON",
         "recommendation": rec},
        {"appliance": "LED", "power_w": 12.0, "state": "ON",
         "unavailable_reason": led_reasons}], 60)
    fan_result, led_result = report["appliances"]
    assert fan_result["status"] == "simulated"
    assert led_result["status"] == "baseline_only_no_valid_recommendation"
    assert led_result["optimized"] is None
    assert led_result["potential_savings"] is None
    assert led_result["unavailable_reason"] == ["confidence_below_threshold"]
    totals = report["totals"]
    # The LED stays ON in the optimised scenario
    assert totals["baseline"]["energy_wh"] == pytest.approx(57.0)
    assert totals["optimized"]["energy_wh"] == pytest.approx(12.0)
    assert totals["potential_savings"]["energy_wh"] == pytest.approx(45.0)
    assert totals["percentage_reduction"] == pytest.approx(100 * 45 / 57)
    assert totals["appliances_switched_off_hypothetically"] == ["Fan"]


def test_combined_no_recommendation_saves_nothing():
    report = simulate([
        {"appliance": "Fan", "power_w": 45.0, "state": "ON",
         "unavailable_reason": ["room_occupied"]},
        {"appliance": "LED", "power_w": 12.0, "state": "ON",
         "unavailable_reason": ["room_occupied"]}], 30, start=START)
    assert report["status"] == "baseline_only_no_valid_recommendation"
    totals = report["totals"]
    assert totals["baseline"] == totals["optimized"]
    assert totals["potential_savings"]["energy_wh"] == 0.0
    assert totals["percentage_reduction"] == 0.0
    assert totals["appliances_switched_off_hypothetically"] == []


def test_combined_with_appliance_off(both):
    report = simulate([
        {"appliance": "Fan", "power_w": 0.0, "state": "OFF",
         "unavailable_reason": ["appliance_off"]},
        {"appliance": "LED", "power_w": 12.0, "state": "ON",
         "recommendation": both["LED"]}], 60)
    assert report["appliances"][0]["status"] == \
        "not_applicable_appliance_off"
    assert report["totals"]["baseline"]["energy_wh"] == pytest.approx(12.0)
    assert report["totals"]["potential_savings"]["energy_wh"] == \
        pytest.approx(12.0)


def test_all_off_has_no_totals():
    report = simulate([{"appliance": "Fan", "power_w": 0, "state": "OFF",
                        "unavailable_reason": ["appliance_off"]}], 60,
                      start=START)
    assert report["status"] == "not_applicable_appliance_off"
    assert report["totals"] is None


@pytest.mark.parametrize("items, message", [
    ([], "at least one"),
    ("Fan", "at least one"),
    ([{"appliance": "Fan", "power_w": 45, "state": "ON",
       "unavailable_reason": ["x"]}] * 2, "only once"),
    ([{"appliance": "Heater", "power_w": 45, "state": "ON",
       "unavailable_reason": ["x"]}], "Fan or LED"),
    ([{"appliance": "Fan", "power_w": 45, "state": "ON",
       "unavailable_reason": ["x"], "relay": "off"}], "Unknown field"),
])
def test_combined_invalid_input(items, message):
    with pytest.raises(SimulationInputError, match=message):
        simulate(items, 60, start=START)


# ---------------------------------------------------------------
# Missing, invalid and fabricated recommendations
# ---------------------------------------------------------------

def test_no_valid_recommendation_gives_baseline_only():
    result = simulate_appliance("Fan", 45.0, "ON", 60, unavailable_reason=[
        "dark_room_occupancy_unreliable"], start=START)
    assert result["status"] == "baseline_only_no_valid_recommendation"
    assert result["baseline"]["energy_wh"] == 45.0
    assert result["optimized"] is None
    assert result["potential_savings"] is None
    assert result["percentage_reduction"] is None
    assert result["rule_id"] is None


@pytest.mark.parametrize("kwargs", [{}, {"unavailable_reason": ""},
                                    {"unavailable_reason": []},
                                    {"unavailable_reason": 5}])
def test_reason_is_required_without_recommendation(kwargs):
    with pytest.raises(SimulationInputError):
        simulate_appliance("Fan", 45.0, "ON", 60, start=START, **kwargs)


def test_recommendation_and_reason_together_rejected(both):
    with pytest.raises(SimulationInputError, match="not both"):
        fan(both["Fan"], unavailable_reason=["x"])


@pytest.mark.parametrize("change, problem", [
    ({"appliance_name": "LED"}, "another appliance"),
    ({"rule_id": "R2_LED_UNOCCUPIED"}, "rule"),
    ({"current_power_w": 60.0}, "power differs"),
    ({"required_unoccupied_probability": 0.5}, "threshold"),
    ({"lowest_unoccupied_probability": 0.7}, "confidence"),
    ({"lowest_unoccupied_probability": None}, "confidence"),
    ({"occupancy_coverage_percent": 79.9}, "coverage"),
])
def test_inconsistent_recommendation_rejected(both, change, problem):
    with pytest.raises(SimulationInputError, match=problem):
        fan({**both["Fan"], **change})


@pytest.mark.parametrize("change", [
    {"recommendation": "switch_on"}, {"current_state": "OFF"},
    {"saving_type": "measured"}, {"current_occupancy_status": "Occupied"},
    {"latest_supporting_reading_at": None},
])
def test_malformed_recommendation_rejected(both, change):
    with pytest.raises(SimulationInputError, match="not a valid"):
        fan({**both["Fan"], **change})


@pytest.mark.parametrize("missing", ["rule_id", "current_power_w",
                                     "occupancy_coverage_percent"])
def test_recommendation_with_missing_field_rejected(both, missing):
    rec = dict(both["Fan"])
    del rec[missing]
    with pytest.raises(SimulationInputError, match="not a valid"):
        fan(rec)


@pytest.mark.parametrize("value", [None, "switch_off", ["Fan"], 1])
def test_recommendation_must_be_an_object(value):
    with pytest.raises(SimulationInputError):
        simulate_appliance("Fan", 45.0, "ON", 60, recommendation=value,
                           start=START) if value is not None else \
            simulate_appliance("Fan", 45.0, "ON", 60, start=START)


def test_suppression_cannot_be_used_as_recommendation(db_path):
    result = evaluate_15d(db_path, "dev-occ", readings(occupied=0.9))
    assert result["recommendations"] == []
    with pytest.raises(SimulationInputError):
        fan(result["suppressed"][0])


# ---------------------------------------------------------------
# Appliance OFF, power, duration, state
# ---------------------------------------------------------------

def test_appliance_already_off():
    result = simulate_appliance("Fan", 0.0, "OFF", 60, unavailable_reason=[
        "appliance_off"], start=START)
    assert result["status"] == "not_applicable_appliance_off"
    assert result["baseline"] is None and result["optimized"] is None
    assert result["potential_savings"] is None


def test_off_appliance_cannot_have_a_recommendation(both):
    with pytest.raises(SimulationInputError, match="OFF"):
        simulate_appliance("Fan", 45.0, "OFF", 60,
                           recommendation=both["Fan"])


@pytest.mark.parametrize("power", [0, 0.0, -1, -0.001, math.nan, math.inf,
                                   -math.inf, True, False, "45", None,
                                   5000.001, 1e9])
def test_invalid_power_when_on(power):
    with pytest.raises(SimulationInputError):
        simulate_appliance("Fan", power, "ON", 60,
                           unavailable_reason=["x"], start=START)


@pytest.mark.parametrize("power", [-1, math.nan, True, "0"])
def test_invalid_power_when_off(power):
    with pytest.raises(SimulationInputError):
        simulate_appliance("Fan", power, "OFF", 60,
                           unavailable_reason=["appliance_off"], start=START)


@pytest.mark.parametrize("minutes", [0, -1, 1441, 1.5, 60.0, True, "60",
                                     None, math.inf, math.nan])
def test_invalid_duration(minutes):
    with pytest.raises(SimulationInputError, match="duration_minutes"):
        simulate_appliance("Fan", 45.0, "ON", minutes,
                           unavailable_reason=["x"], start=START)
    with pytest.raises(SimulationInputError, match="duration_minutes"):
        simulate([{"appliance": "Fan", "power_w": 45.0, "state": "ON",
                   "unavailable_reason": ["x"]}], minutes, start=START)


@pytest.mark.parametrize("minutes", [1, 1440])
def test_duration_limits_accepted(minutes):
    result = simulate_appliance("Fan", 45.0, "ON", minutes,
                                unavailable_reason=["x"], start=START)
    assert result["duration_minutes"] == minutes


@pytest.mark.parametrize("state", ["on", 1, True, None, "STANDBY"])
def test_invalid_state(state):
    with pytest.raises(SimulationInputError, match="state"):
        simulate_appliance("Fan", 45.0, state, 60,
                           unavailable_reason=["x"], start=START)


@pytest.mark.parametrize("appliance", ["fan", "Heater", None, 1])
def test_invalid_appliance(appliance):
    with pytest.raises(SimulationInputError, match="Fan or LED"):
        simulate_appliance(appliance, 45.0, "ON", 60,
                           unavailable_reason=["x"], start=START)


@pytest.mark.parametrize("start", [datetime(2026, 1, 1), "2026-01-01",
                                   1700000000])
def test_invalid_start(start):
    with pytest.raises(SimulationInputError, match="start"):
        simulate_appliance("Fan", 45.0, "ON", 60,
                           unavailable_reason=["x"], start=start)


# ---------------------------------------------------------------
# Determinism
# ---------------------------------------------------------------

def test_repeated_runs_are_identical(both):
    items = [{"appliance": "Fan", "power_w": 45.0, "state": "ON",
              "recommendation": both["Fan"]},
             {"appliance": "LED", "power_w": 12.0, "state": "ON",
              "recommendation": both["LED"]}]
    first = simulate(items, 75)
    for _ in range(5):
        assert simulate(items, 75) == first


def test_start_time_does_not_change_energy(both):
    a = fan(both["Fan"], start=START)
    b = fan(both["Fan"], start=datetime(2030, 6, 1, 3, 17,
                                        tzinfo=timezone.utc))
    assert a["baseline"] == b["baseline"]
    assert a["potential_savings"] == b["potential_savings"]


def test_no_clock_or_randomness_in_simulation():
    code = inspect.getsource(sim).split('"""', 2)[2]
    for word in ("now(", "utcnow", "time.time", "random", "uuid"):
        assert word not in code, word


# ---------------------------------------------------------------
# No hardware control, telemetry or database writes
# ---------------------------------------------------------------

def test_simulation_module_has_no_io():
    code = inspect.getsource(sim).split('"""', 2)[2]
    for word in ("sqlite3", "connect(", "execute(", "httpx", "requests",
                 "socket", "open(", "simulator", "relay", "telemetry",
                 "post("):
        assert word not in code, word


def test_simulation_runs_without_database_or_network(both, monkeypatch):
    def refused(*args, **kwargs):
        raise AssertionError("I/O attempted")
    monkeypatch.setattr(sqlite3, "connect", refused)
    monkeypatch.setattr(httpx.Client, "send", refused)
    monkeypatch.setattr(httpx.AsyncClient, "send", refused)
    report = simulate([{"appliance": "Fan", "power_w": 45.0, "state": "ON",
                        "recommendation": both["Fan"]}], 60)
    assert report["totals"]["potential_savings"]["energy_wh"] == 45.0


def test_cli_has_no_write_or_control_code():
    code = inspect.getsource(cli).split('"""', 2)[2].lower()
    for word in ("insert", "update ", "delete", "commit", "httpx",
                 "requests", "relay", "telemetry", "import simulator",
                 "from simulator", "connect("):
        assert word not in code, word


# ---------------------------------------------------------------
# Command line
# ---------------------------------------------------------------

@pytest.fixture
def run_cli(monkeypatch, db_path):
    monkeypatch.setattr(cli, "utc_now", lambda: NOW)
    monkeypatch.setattr(cli, "load_settings", lambda: dataclasses.replace(
        backend.settings, db_path=db_path))

    def run(*args):
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(list(args), out=out, err=err)
        return code, out.getvalue(), err.getvalue()
    return run


def dump(db_path):
    with sqlite3.connect(db_path) as conn:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY 1")]
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()
                for t in tables}


def test_cli_both_recommended(run_cli, db_path):
    store(db_path, "dev-a", readings())
    before = dump(db_path)
    mtime = os.stat(db_path).st_mtime_ns
    code, out, err = run_cli("--device-id", "dev-a", "--duration", "60")
    assert code == 0
    assert "HYPOTHETICAL SIMULATION" in err
    report = json.loads(out)
    assert report["status"] == "simulated"
    assert report["automatic_control"] is False and report["stored"] is False
    assert report["recommendations_evaluated_at"] == utc_timestamp(NOW)
    assert report["start"] == "2026-12-12T15:00:00Z"
    assert report["totals"]["potential_savings"]["energy_wh"] == \
        pytest.approx(57.0)
    assert report["not_simulated"] == []
    assert dump(db_path) == before
    assert os.stat(db_path).st_mtime_ns == mtime


def test_cli_only_fan_recommended(run_cli, db_path):
    store(db_path, "dev-a", readings(occupied=0.10))
    code, out, _ = run_cli("--device-id", "dev-a")
    report = json.loads(out)
    assert [a["status"] for a in report["appliances"]] == [
        "simulated", "baseline_only_no_valid_recommendation"]
    assert report["appliances"][1]["unavailable_reason"] == [
        "confidence_below_threshold"]
    assert report["totals"]["optimized"]["energy_wh"] == pytest.approx(12.0)


def test_cli_single_appliance(run_cli, db_path):
    store(db_path, "dev-a", readings())
    code, out, _ = run_cli("--device-id", "dev-a", "--appliance", "LED",
                           "--duration", "30")
    report = json.loads(out)
    assert [a["appliance_name"] for a in report["appliances"]] == ["LED"]
    assert report["totals"]["potential_savings"]["energy_wh"] == \
        pytest.approx(6.0)


def test_cli_appliances_off(run_cli, db_path):
    store(db_path, "dev-a", readings(light=0.0, fan=(0, 0.0), led=(0, 0.0)))
    code, out, _ = run_cli("--device-id", "dev-a")
    report = json.loads(out)
    assert report["status"] == "not_applicable_appliance_off"
    assert report["totals"] is None


def test_cli_stale_readings_not_simulated(run_cli, db_path, monkeypatch):
    store(db_path, "dev-a", readings())
    monkeypatch.setattr(cli, "utc_now", lambda: at(3600))
    code, out, _ = run_cli("--device-id", "dev-a")
    report = json.loads(out)
    assert code == 0
    assert report["status"] == "not_simulated"
    assert report["appliances"] == [] and report["totals"] is None
    assert [n["appliance_name"] for n in report["not_simulated"]] == [
        "Fan", "LED"]
    assert report["not_simulated"][0]["recommendation_reasons"] == [
        "telemetry_stale"]


def test_cli_unknown_device(run_cli, db_path):
    code, out, err = run_cli("--device-id", "nobody")
    assert code == 2 and out == ""
    assert "Device not found." in err


def test_cli_invalid_duration(run_cli, db_path):
    store(db_path, "dev-a", readings())
    code, out, err = run_cli("--device-id", "dev-a", "--duration", "0")
    assert code == 2 and "duration_minutes" in err


def test_cli_missing_database(monkeypatch, tmp_path):
    missing = tmp_path / "none" / "x.db"
    monkeypatch.setattr(cli, "utc_now", lambda: NOW)
    monkeypatch.setattr(cli, "load_settings", lambda: dataclasses.replace(
        backend.settings, db_path=missing))
    err = io.StringIO()
    assert cli.main(["--device-id", "a"], out=io.StringIO(), err=err) == 2
    assert "Database unavailable." in err.getvalue()
    assert not missing.parent.exists()


def test_cli_sends_no_network_request(run_cli, db_path, monkeypatch):
    store(db_path, "dev-a", readings())

    def refused(*args, **kwargs):
        raise AssertionError("network request attempted")
    monkeypatch.setattr(httpx.Client, "send", refused)
    assert run_cli("--device-id", "dev-a")[0] == 0


# ---------------------------------------------------------------
# Existing APIs unchanged
# ---------------------------------------------------------------

def test_existing_apis_unchanged(db_path, monkeypatch, run_cli):
    store(db_path, "dev-a", readings())
    monkeypatch.setattr(backend, "settings", dataclasses.replace(
        backend.settings, db_path=db_path))
    monkeypatch.setattr(recommendation_service, "utc_now", lambda: NOW)
    client = TestClient(backend.app, client=("127.0.0.1", 50000))
    params = {"device_id": "dev-a", "start_time": utc_timestamp(at(-700)),
              "end_time": utc_timestamp(at(1))}
    paths = ("/api/v1/energy/summary",
             "/api/v1/history/appliances", "/api/v1/history/occupancy",
             "/api/v1/history/environment", "/api/v1/history/anomalies")

    def snapshot():
        return ([client.get(p, params=params).json() for p in paths]
                + [client.get("/api/v1/energy/recommendations",
                              params={"device_id": "dev-a"}).json(),
                   client.get("/api/v1/alerts", params={
                       "end_time": utc_timestamp(at(1))}).json(),
                   client.get("/api/v1/devices").json()])
    before = snapshot()
    history = client.get("/api/v1/energy/history",
                         params={**params, "bucket": "15m"}).json()
    assert run_cli("--device-id", "dev-a")[0] == 0
    simulate([{"appliance": "Fan", "power_w": 45.0, "state": "ON",
               "unavailable_reason": ["x"]}], 60, start=START)
    assert snapshot() == before
    assert client.get("/api/v1/energy/history",
                      params={**params, "bucket": "15m"}).json() == history
    assert all(item["success"] is True for item in before)
    assert before[1]["pagination"]["total"] == 46     # appliance rows
    assert [r["appliance_name"] for r in before[5]["recommendations"]] == [
        "Fan", "LED"]
    assert client.post("/api/occupancy/predict", json={
        "temperature": 21.76, "humidity": 31.1333333333333,
        "light": 437.333333333333, "co2": 1029.66666666667,
        "humidity_ratio": 0.00502101089021385}).json()["prediction"][
        "occupancy_probability"] == 0.9833333333333333
    assert client.post("/api/anomaly/demo/predict", json={
        "appliance": "Fan", "power_w": 85.0, "state": 1}).json()[
        "prediction"]["anomaly_score"] == 0.19430900059564493
    paths_now = set(TestClient(backend.app).get("/openapi.json").json()[
        "paths"])
    # Task 15F-B added exactly one read-only route for the simulation
    assert [p for p in paths_now if "simulat" in p or "saving" in p] == [
        "/api/v1/energy/savings-simulation"]


def test_readme_documents_the_simulation():
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(
        encoding="utf-8")
    for text in ("-m backend.simulate_savings",
                 "simulated_potential", "not measured",
                 "No appliance is switched", "not stored"):
        assert text in readme, text
