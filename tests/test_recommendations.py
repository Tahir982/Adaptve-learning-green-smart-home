"""Task 15D: rule-based switch-off recommendations.

GET /api/v1/energy/recommendations and the pure rules in
backend/services/recommendation_rules.py. Readings and predictions are
inserted directly with fixed timestamps, and the evaluation time is
fixed by replacing recommendation_service.utc_now: no test depends on
the real clock. Each test uses its own temporary database.
"""

import dataclasses
import inspect
import logging
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import main as backend
from backend.database import connect, initialize_database, utc_timestamp
from backend.services import recommendation_rules as rules
from backend.services import recommendation_service
from backend.services.recommendation_rules import (
    ApplianceState, EvidenceReading, RecommendationPolicy, evaluate)

PATH = "/api/v1/energy/recommendations"
SIMULATOR_KEY = "test-simulator-key-for-recommend"
T0 = datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc)   # latest reading
NOW = T0 + timedelta(seconds=5)
SIM = "simulated"
EMPTY = 0.02           # P(occupied) of a confidently empty, lit room


def at(seconds):
    return T0 + timedelta(seconds=seconds)


# ---------------------------------------------------------------
# Building readings
# ---------------------------------------------------------------

def reading(t, seq, *, occupied=EMPTY, status=None, light=455.0,
            fan=(1, 45.0), led=(1, 12.0), source=SIM, predictions=None):
    """One reading at t seconds after T0. occupied=None stores no
    prediction; predictions=[...] stores several."""
    if predictions is None:
        predictions = [] if occupied is None else [
            (status or ("Occupied" if occupied >= 0.6 else "Unoccupied"),
             occupied)]
    appliances = {}
    if fan is not None:
        appliances["Fan"] = fan
    if led is not None:
        appliances["LED"] = led
    return {"t": t, "seq": seq, "light": light, "source": source,
            "predictions": predictions, "appliances": appliances}


def vacant(start=-660, step=30, **options):
    """Readings every step seconds from start to 0 (the latest)."""
    times, t = [], float(start)
    while t <= 0:
        times.append(t)
        t += step
    return [reading(t, i, **options) for i, t in enumerate(times)]


def change(rows, times, **options):
    """Replace the readings at the given times with modified ones."""
    out = []
    for row in rows:
        if row["t"] in times:
            out.append(reading(row["t"], row["seq"], **{
                "occupied": row["predictions"][0][1] if row["predictions"]
                else None, "light": row["light"],
                "fan": row["appliances"].get("Fan"),
                "led": row["appliances"].get("LED"),
                "source": row["source"], **options}))
        else:
            out.append(row)
    return out


def as_evidence(rows):
    return [EvidenceReading(
        at(r["t"]), r["seq"], r["source"], r["light"],
        tuple(r["predictions"]),
        {name: ApplianceState(*value)
         for name, value in r["appliances"].items()}) for r in rows]


def rule_result(rows, now=NOW, policy=rules.DEFAULT_POLICY):
    return evaluate(as_evidence(rows), now, policy)


def codes(result, appliance):
    for item in result["suppressed"]:
        if item["appliance_name"] == appliance:
            return [reason["code"] for reason in item["reasons"]]
    return []


def recommended(result):
    return [item["appliance_name"] for item in result["recommendations"]]


# ---------------------------------------------------------------
# API fixtures
# ---------------------------------------------------------------

@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "recommend.db"
    initialize_database(path)
    return path


@pytest.fixture
def settings_for(monkeypatch):
    def apply(path):
        monkeypatch.setattr(backend, "settings", dataclasses.replace(
            backend.settings, db_path=path,
            simulator_api_key=SIMULATOR_KEY))
    return apply


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(recommendation_service, "utc_now", lambda: NOW)


def client_at(host):
    return TestClient(backend.app, raise_server_exceptions=False,
                      client=(host, 50000))


@pytest.fixture
def local(db_path, settings_for):
    settings_for(db_path)
    return client_at("127.0.0.1")


def store(db_path, device_id, rows, device_type="simulator"):
    with connect(db_path) as conn:
        conn.execute("INSERT OR IGNORE INTO devices (device_id, name, "
                     "device_type) VALUES (?, ?, ?)",
                     (device_id, device_id, device_type))
        for row in rows:
            moment = utc_timestamp(at(row["t"]))
            reading_id = conn.execute(
                "INSERT INTO sensor_readings (device_id, sequence, "
                "temperature, humidity, light, co2, received_at, source) "
                "VALUES (?, ?, 21.8, 27.0, ?, 950.0, ?, ?)",
                (device_id, row["seq"], row["light"], moment,
                 row["source"])).lastrowid
            for status, probability in row["predictions"]:
                conn.execute(
                    "INSERT INTO occupancy_predictions (sensor_reading_id, "
                    "predicted_status, occupancy_probability, threshold, "
                    "model_name, created_at) VALUES (?, ?, ?, 0.6, "
                    "'test-model', ?)",
                    (reading_id, status, probability, moment))
            for name, (state, power) in row["appliances"].items():
                conn.execute(
                    "INSERT INTO appliance_readings (sensor_reading_id, "
                    "appliance_name, state, power_w, received_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (reading_id, name, state, power, moment))
        conn.commit()


def get(http, device="dev-a"):
    response = http.get(PATH, params={"device_id": device})
    assert response.status_code == 200, response.text
    return response.json()


def dump(db_path):
    with sqlite3.connect(db_path) as conn:
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()
                for t in ("devices", "sensor_readings",
                          "occupancy_predictions", "appliance_readings",
                          "anomaly_events", "energy_readings",
                          "system_events")}


# ---------------------------------------------------------------
# R1: Fan
# ---------------------------------------------------------------

def test_fan_recommended_after_ten_minutes_of_evidence():
    result = rule_result(vacant())
    fan = next(r for r in result["recommendations"]
               if r["appliance_name"] == "Fan")
    assert fan["recommendation"] == "switch_off"
    assert fan["rule_id"] == "R1_FAN_UNOCCUPIED"
    assert fan["current_state"] == "ON"
    assert fan["current_power_w"] == 45.0
    assert fan["current_occupancy_status"] == "Unoccupied"
    assert fan["unoccupied_duration_seconds"] == 600.0
    assert fan["occupancy_coverage_percent"] == 100.0
    # Readings at -600 .. -30 cover the window; the latest covers 0 s
    assert fan["supporting_readings"] == 20
    assert fan["lowest_unoccupied_probability"] == pytest.approx(0.98)
    assert fan["required_unoccupied_probability"] == 0.80
    assert fan["latest_supporting_reading_at"] == T0
    assert fan["sources"] == [SIM]


def test_potential_saving_rate_is_current_power_and_labelled_estimate():
    rows = vacant(fan=(1, 52.5))
    fan = rule_result(rows)["recommendations"][0]
    assert fan["potential_saving_wh_per_hour"] == 52.5
    assert fan["saving_type"] == "estimated_potential"
    assert "measured" not in fan["saving_type"]
    assert "52.5 W" in fan["reason"]


def test_fan_already_off_is_never_recommended():
    result = rule_result(vacant(fan=(0, 0.0)))
    assert "Fan" not in recommended(result)
    assert codes(result, "Fan") == ["appliance_off"]


def test_fan_on_with_no_power_is_not_valid_evidence():
    result = rule_result(vacant(fan=(1, 0.0)))
    assert codes(result, "Fan") == ["power_reading_inconsistent"]


def test_occupied_room():
    result = rule_result(vacant(occupied=0.9))
    assert recommended(result) == []
    assert codes(result, "Fan")[0] == "room_occupied"
    assert "occupied_during_window" not in codes(result, "Fan")


def test_insufficient_duration():
    # Evidence starts 9 minutes ago: 90 % covered, but not 10 minutes
    result = rule_result(vacant(start=-540))
    assert codes(result, "Fan") == ["insufficient_duration"]
    evidence = result["suppressed"][0]["evidence"]
    assert evidence["occupancy_coverage_percent"] == pytest.approx(90.0)


def test_single_prediction_cannot_establish_ten_minutes():
    result = rule_result([reading(-600, 0), reading(0, 1)])
    fan_codes = codes(result, "Fan")
    assert "insufficient_coverage" in fan_codes
    evidence = result["suppressed"][0]["evidence"]
    assert evidence["unoccupied_duration_seconds"] == 60.0   # G at most


def test_insufficient_coverage_from_sparse_readings():
    # Every 90 s from -630: -630 covers -600..-570 (30 s), the six
    # readings -540 .. -90 cover 60 s each (G): 390 s = 65 %
    result = rule_result(vacant(start=-630, step=90))
    assert codes(result, "Fan") == ["insufficient_coverage"]
    evidence = result["suppressed"][0]["evidence"]
    assert evidence["occupancy_coverage_percent"] == pytest.approx(65.0)


def test_large_gap_is_not_bridged():
    rows = [r for r in vacant() if not -420 < r["t"] < -60]
    for index, row in enumerate(rows):
        row["seq"] = index
    result = rule_result(rows)
    assert codes(result, "Fan") == ["insufficient_coverage"]
    # -600..-420 (180 s) + 60 s held from -420 + -60..0 (60 s)
    assert result["suppressed"][0]["evidence"][
        "unoccupied_duration_seconds"] == 300.0


def test_irregular_sampling():
    times = [-640, -598.5, -560, -559.9, -501, -450.25, -399, -350, -300.5,
             -251, -200, -140.75, -90, -45, -44.999, 0]
    rows = [reading(t, i) for i, t in enumerate(times)]
    result = rule_result(rows)
    assert recommended(result) == ["Fan", "LED"]
    assert result["recommendations"][0]["occupancy_coverage_percent"] == \
        100.0


def test_irregular_sampling_with_one_long_gap():
    times = [-640, -598.5, -560, -480, -401, -340, -300, -250, -200,
             -140, -90, -45, 0]
    result = rule_result([reading(t, i) for i, t in enumerate(times)])
    # Gaps over 60 s: -560 -> -480 (80 s), -480 -> -401 (79 s) and
    # -401 -> -340 (61 s): 20 + 19 + 1 = 40 s unmeasured
    fan = result["recommendations"][0]
    assert fan["unoccupied_duration_seconds"] == pytest.approx(560.0)
    assert fan["occupancy_coverage_percent"] == pytest.approx(560 / 6)


def test_stale_telemetry_suppresses_everything():
    result = rule_result(vacant(), now=at(30.001))
    assert result["telemetry_status"] == "stale"
    assert recommended(result) == []
    assert codes(result, "Fan") == codes(result, "LED") == [
        "telemetry_stale"]


def test_telemetry_exactly_30_seconds_old_is_still_fresh():
    assert recommended(rule_result(vacant(), now=at(30))) == ["Fan", "LED"]


def test_stale_appliance_reading():
    rows = vacant()
    rows[-1] = reading(0, rows[-1]["seq"], fan=None)
    rows[-2] = reading(-30, rows[-2]["seq"], fan=None)
    result = rule_result(rows)
    assert codes(result, "Fan")[:2] == ["appliance_reading_missing",
                                        "appliance_reading_stale"]
    assert "LED" in recommended(result)


def test_stale_occupancy_prediction():
    policy = RecommendationPolicy(max_occupancy_age_seconds=10)
    result = rule_result(vacant(), now=at(20), policy=policy)
    assert codes(result, "Fan") == ["occupancy_prediction_stale"]


def test_stale_appliance_age_limit_is_separate():
    policy = RecommendationPolicy(max_appliance_age_seconds=10)
    result = rule_result(vacant(), now=at(20), policy=policy)
    assert codes(result, "Fan") == ["appliance_reading_stale"]


def test_contradictory_occupied_prediction_in_window():
    rows = change(vacant(), {-300}, occupied=0.9)
    result = rule_result(rows)
    assert codes(result, "Fan") == ["occupied_during_window"]
    assert codes(result, "LED") == ["occupied_during_window"]


def test_weak_unoccupied_prediction_in_window():
    # Unoccupied (0.35 < 0.6) but only 0.65 sure the room is empty
    rows = change(vacant(), {-300}, occupied=0.35)
    result = rule_result(rows)
    assert codes(result, "Fan") == ["confidence_below_threshold"]
    assert result["suppressed"][0]["evidence"][
        "lowest_unoccupied_probability"] == pytest.approx(0.65)


def test_confidence_is_the_lowest_not_an_average():
    rows = change(vacant(), {-300}, occupied=0.19)
    fan = rule_result(rows)["recommendations"][0]
    assert fan["lowest_unoccupied_probability"] == pytest.approx(0.81)


def test_missing_prediction_is_never_counted_as_unoccupied():
    rows = change(vacant(), {-300}, occupied=None)
    fan = rule_result(rows)["recommendations"][0]
    assert fan["occupancy_coverage_percent"] == pytest.approx(95.0)
    assert fan["supporting_readings"] == 19


def test_many_missing_predictions():
    rows = change(vacant(), {-600, -570, -540, -510, -480, -450}, occupied=None)
    result = rule_result(rows)
    assert codes(result, "Fan") == ["insufficient_duration",
                                    "insufficient_coverage"]


def test_latest_reading_without_prediction():
    rows = change(vacant(), {0}, occupied=None)
    result = rule_result(rows)
    assert codes(result, "Fan") == ["occupancy_prediction_missing"]


def test_reading_with_two_predictions_is_unknown():
    rows = vacant()
    rows[10] = reading(rows[10]["t"], rows[10]["seq"], predictions=[
        ("Unoccupied", 0.02), ("Occupied", 0.9)])
    fan = rule_result(rows)["recommendations"][0]
    assert fan["occupancy_coverage_percent"] == pytest.approx(95.0)


def test_missing_sequence_number_breaks_continuity():
    rows = vacant()
    for row in rows[12:]:
        row["seq"] += 1           # one reading lost before -300 s
    fan = rule_result(rows)["recommendations"][0]
    assert fan["occupancy_coverage_percent"] == pytest.approx(95.0)


def test_lower_sequence_is_not_continuity():
    rows = vacant()
    rows[12]["seq"] = 2
    result = rule_result(rows)
    assert result["telemetry_status"] == "inconsistent"
    assert codes(result, "Fan") == ["inconsistent_readings"]


def test_repeated_sequence_is_inconsistent():
    rows = vacant()
    rows[12]["seq"] = rows[11]["seq"]
    result = rule_result(rows)
    assert result["telemetry_status"] == "inconsistent"
    assert recommended(result) == []


def test_missing_sequence_numbers_are_unmeasured():
    rows = vacant()
    for row in rows:
        row["seq"] = None
    result = rule_result(rows)
    assert codes(result, "Fan") == ["insufficient_duration",
                                    "insufficient_coverage"]


def test_repeated_readings_add_no_evidence():
    # 600 readings within 60 s, then nothing for 10 minutes before them
    rows = [reading(-60 + i * 0.1, i) for i in range(601)]
    result = rule_result(rows)
    assert "insufficient_coverage" in codes(result, "Fan")
    assert result["suppressed"][0]["evidence"][
        "unoccupied_duration_seconds"] == pytest.approx(60.0)


def test_dark_room_is_not_evidence_of_vacancy():
    rows = vacant(light=0.0, led=(0, 0.0))
    result = rule_result(rows)
    assert codes(result, "Fan") == ["dark_room_occupancy_unreliable"]
    assert codes(result, "LED")[0] == "appliance_off"


def test_one_dark_reading_in_window():
    rows = change(vacant(), {-300}, light=120.0)
    assert codes(rule_result(rows), "Fan") == [
        "dark_room_occupancy_unreliable"]


def test_light_exactly_at_the_limit_counts():
    assert recommended(rule_result(vacant(light=400.0))) == ["Fan", "LED"]


def test_switching_inside_the_window_contradicts_vacancy():
    rows = change(vacant(), {-300}, fan=(0, 0.0))
    result = rule_result(rows)
    assert "appliance_switched_during_window" in codes(result, "Fan")
    assert "appliance_switched_during_window" in codes(result, "LED")


def test_switch_before_the_window_does_not_count():
    rows = change(vacant(), {-660}, fan=(0, 0.0))
    assert recommended(rule_result(rows)) == ["Fan", "LED"]


def test_source_labels():
    assert rule_result(vacant())["recommendations"][0]["sources"] == [SIM]
    esp = rule_result(vacant(source="esp32"))["recommendations"][0]
    assert esp["sources"] == ["esp32"]
    mixed = change(vacant(), {-300}, source="esp32")
    assert rule_result(mixed)["recommendations"][0]["sources"] == [
        "esp32", SIM]


def test_future_reading_suppresses_everything():
    result = rule_result(vacant(), now=at(-1))
    assert result["telemetry_status"] == "inconsistent"
    assert codes(result, "Fan") == ["telemetry_in_future"]


def test_no_readings():
    result = rule_result([])
    assert result["telemetry_status"] == "no_readings"
    assert codes(result, "Fan") == codes(result, "LED") == ["no_readings"]


# ---------------------------------------------------------------
# R2: LED
# ---------------------------------------------------------------

def test_led_recommended_with_strong_consistent_evidence():
    result = rule_result(vacant())
    led = next(r for r in result["recommendations"]
               if r["appliance_name"] == "LED")
    assert led["rule_id"] == "R2_LED_UNOCCUPIED"
    assert led["current_power_w"] == 12.0
    assert led["potential_saving_wh_per_hour"] == 12.0
    assert led["required_unoccupied_probability"] == 0.95
    assert rules.LED_LIMITATION in led["limitations"]


def test_led_below_strict_threshold_only_fan_qualifies():
    # P(unoccupied) 0.90: enough for the Fan (0.80), not the LED (0.95)
    result = rule_result(vacant(occupied=0.10))
    assert recommended(result) == ["Fan"]
    assert codes(result, "LED") == ["confidence_below_threshold"]


@pytest.mark.parametrize("occupied, led_ok", [(0.05, True), (0.051, False)])
def test_led_threshold_boundary(occupied, led_ok):
    result = rule_result(vacant(occupied=occupied))
    assert ("LED" in recommended(result)) is led_ok


def test_led_self_influence_led_off_during_window():
    # LED switched on 5 minutes ago in a daylit room: the earlier,
    # LED-off readings are not evidence for the LED rule
    rows = change(vacant(), {t for t in range(-660, -299, 30)},
                  led=(0, 0.0))
    result = rule_result(rows)
    assert "led_off_during_window" in codes(result, "LED")
    assert "appliance_switched_during_window" in codes(result, "LED")


def test_led_self_influence_dim_led_room_is_dark():
    # LED on, but the room is only lit to 150 lux
    result = rule_result(vacant(light=150.0))
    assert codes(result, "LED") == ["dark_room_occupancy_unreliable"]
    assert codes(result, "Fan") == ["dark_room_occupancy_unreliable"]


def test_occupied_dark_room():
    # The model scores an occupied dark room as empty (P(occupied) 0.02
    # at 0 lux and 950 ppm CO2): no recommendation can follow from it.
    rows = vacant(light=0.0, led=(0, 0.0), occupied=0.02)
    result = rule_result(rows)
    assert recommended(result) == []
    assert "dark_room_occupancy_unreliable" in codes(result, "Fan")


def test_led_insufficient_evidence():
    result = rule_result(vacant(start=-120))
    assert codes(result, "LED") == ["insufficient_duration",
                                    "insufficient_coverage"]


def test_led_stale_and_contradictory():
    assert codes(rule_result(vacant(), now=at(31)), "LED") == [
        "telemetry_stale"]
    rows = change(vacant(), {-30}, occupied=0.7)
    assert codes(rule_result(rows), "LED") == ["occupied_during_window"]


@pytest.mark.parametrize("missing, ok", [(4, True), (5, False)])
def test_led_coverage_boundary(missing, ok):
    # Each reading without a prediction leaves 30 s unmeasured:
    # 4 -> 80 % (accepted), 5 -> 75 %
    times = {-570 + 60 * i for i in range(missing)}
    result = rule_result(change(vacant(), times, occupied=None))
    assert ("LED" in recommended(result)) is ok
    if not ok:
        assert codes(result, "LED") == ["insufficient_coverage"]


# ---------------------------------------------------------------
# R3: both appliances, independently
# ---------------------------------------------------------------

def test_both_qualify():
    assert recommended(rule_result(vacant())) == ["Fan", "LED"]


def test_only_fan_qualifies():
    assert recommended(rule_result(vacant(occupied=0.1))) == ["Fan"]


def test_only_led_qualifies():
    result = rule_result(vacant(fan=(0, 0.0)))
    assert recommended(result) == ["LED"]
    assert codes(result, "Fan") == ["appliance_off"]


def test_neither_qualifies():
    result = rule_result(vacant(occupied=0.8))
    assert recommended(result) == []
    assert [s["appliance_name"] for s in result["suppressed"]] == [
        "Fan", "LED"]


def test_policy_defaults_are_the_provisional_values():
    assert rules.DEFAULT_POLICY.as_dict() == {
        "min_unoccupied_seconds": 600.0, "min_coverage_percent": 80.0,
        "max_telemetry_age_seconds": 30.0, "max_appliance_age_seconds": 30.0,
        "max_occupancy_age_seconds": 30.0,
        "fan_min_unoccupied_probability": 0.80,
        "led_min_unoccupied_probability": 0.95, "min_light_lux": 400.0,
        "max_gap_seconds": 60.0}


def test_rules_never_read_the_clock_or_database():
    code = inspect.getsource(rules).split('"""', 2)[2]
    for word in ("now()", "utcnow", "time.time", "sqlite3", "connect",
                 "execute", "httpx", "requests"):
        assert word not in code, word


# ---------------------------------------------------------------
# API
# ---------------------------------------------------------------

def test_api_recommendation(local, db_path):
    store(db_path, "dev-a", vacant())
    body = get(local)
    assert body["success"] is True
    assert body["device_id"] == "dev-a"
    assert body["evaluated_at"] == utc_timestamp(NOW)
    assert body["automatic_control"] is False
    assert body["telemetry_status"] == "fresh"
    assert body["source_label"] == SIM
    assert body["latest_reading"] == {
        "received_at": utc_timestamp(T0), "age_seconds": 5.0,
        "sequence": 22, "source": SIM, "occupancy_status": "Unoccupied",
        "occupied_probability": EMPTY}
    assert [r["appliance_name"] for r in body["recommendations"]] == [
        "Fan", "LED"]
    fan = body["recommendations"][0]
    assert fan["latest_supporting_reading_at"] == utc_timestamp(T0)
    assert fan["source_label"] == SIM
    assert fan["potential_saving_wh_per_hour"] == 45.0
    assert body["suppressed"] == []
    assert body["policy"]["min_light_lux"] == 400.0


def test_api_suppression_response(local, db_path):
    store(db_path, "dev-a", vacant(occupied=0.1))
    body = get(local)
    assert [r["appliance_name"] for r in body["recommendations"]] == ["Fan"]
    led = body["suppressed"][0]
    assert led["appliance_name"] == "LED"
    assert led["reasons"] == [{
        "code": "confidence_below_threshold",
        "message": rules.REASONS["confidence_below_threshold"]}]
    assert led["evidence"]["required_unoccupied_probability"] == 0.95
    assert led["evidence"]["source_label"] == SIM


def test_api_stale_telemetry(local, db_path, monkeypatch):
    store(db_path, "dev-a", vacant())
    monkeypatch.setattr(recommendation_service, "utc_now",
                        lambda: at(3600))
    body = get(local)
    assert body["telemetry_status"] == "stale"
    assert body["recommendations"] == []
    assert body["latest_reading"]["age_seconds"] == 3600.0
    assert all(s["reasons"][0]["code"] == "telemetry_stale"
               for s in body["suppressed"])


def test_api_device_without_readings(local, db_path):
    store(db_path, "dev-a", [])
    body = get(local)
    assert body["telemetry_status"] == "no_readings"
    assert body["latest_reading"] is None and body["source_label"] is None


def test_api_esp32_and_mixed_labels(local, db_path):
    store(db_path, "dev-hw", vacant(source="esp32"), "esp32")
    assert get(local, "dev-hw")["recommendations"][0]["source_label"] == \
        "esp32"
    store(db_path, "dev-mix", change(vacant(), {-300}, source="esp32"))
    body = get(local, "dev-mix")
    assert body["source_label"] == "mixed"
    assert body["recommendations"][0]["source_label"] == "mixed"


def test_api_reading_in_the_future(local, db_path, monkeypatch):
    store(db_path, "dev-a", vacant())
    monkeypatch.setattr(recommendation_service, "utc_now", lambda: at(-60))
    body = get(local)
    assert body["telemetry_status"] == "inconsistent"
    assert body["recommendations"] == []


def test_api_duplicate_predictions_reduce_coverage(local, db_path):
    rows = vacant()
    rows[10]["predictions"] = [("Unoccupied", 0.02), ("Unoccupied", 0.03)]
    store(db_path, "dev-a", rows)
    fan = get(local)["recommendations"][0]
    assert fan["occupancy_coverage_percent"] == pytest.approx(95.0)


def test_api_too_many_readings(local, db_path, monkeypatch):
    store(db_path, "dev-a", vacant())
    monkeypatch.setattr(recommendation_service, "MAX_EVIDENCE_READINGS", 5)
    body = get(local)
    assert body["telemetry_status"] == "too_many_readings"
    assert body["recommendations"] == []
    assert body["latest_reading"]["received_at"] == utc_timestamp(T0)


def test_api_only_reads_the_lookback(local, db_path):
    # Old occupied readings far before the window do not matter
    old = [reading(-5000 + 30 * i, i, occupied=0.95) for i in range(10)]
    recent = [dict(r, seq=r["seq"] + 100) for r in vacant()]
    store(db_path, "dev-a", old + recent)
    assert [r["appliance_name"] for r in get(local)["recommendations"]] == [
        "Fan", "LED"]


def test_api_with_real_telemetry_and_occupancy_model(local, db_path,
                                                     monkeypatch):
    # Readings through the real telemetry endpoint: the lit room at
    # 455 lux scores P(occupied) well above 0.20, so the real model gives
    # no strong vacancy evidence and nothing is recommended.
    for sequence in range(3):
        response = local.post("/api/v1/telemetry", headers={
            "X-Device-Key": SIMULATOR_KEY}, json={
            "device_id": "sim-real", "sequence": sequence,
            "environment": {"temperature": 20.2, "humidity": 26.2,
                            "light": 455.0, "co2": 446.0},
            "appliances": {"Fan": {"state": 1, "power_w": 45.0},
                           "LED": {"state": 1, "power_w": 12.0}}})
        assert response.status_code == 200
    stored = recommendation_service._load(
        db_path, "sim-real", datetime(2020, 1, 1, tzinfo=timezone.utc))[0]
    monkeypatch.setattr(recommendation_service, "utc_now",
                        lambda: stored[-1].received_at)
    body = get(local, "sim-real")
    assert body["recommendations"] == []
    assert body["latest_reading"]["occupied_probability"] > 0.2
    for item in body["suppressed"]:
        assert "confidence_below_threshold" in [
            r["code"] for r in item["reasons"]]


@pytest.mark.parametrize("params, location", [
    ({}, "device_id"),
    ({"device_id": "bad id!"}, "device_id"),
    ({"device_id": "dev-a", "appliance_name": "Fan"}, "appliance_name"),
    ({"device_id": "dev-a", "now": "2026-12-12T15:00:00Z"}, "now"),
])
def test_api_rejects_invalid_and_unknown_parameters(local, db_path, params,
                                                    location):
    store(db_path, "dev-a", vacant())
    response = local.get(PATH, params=params)
    assert response.status_code == 422
    assert location in [e["loc"][-1] for e in response.json()["detail"]]


def test_api_rejects_repeated_parameters(local, db_path):
    store(db_path, "dev-a", vacant())
    response = local.get(f"{PATH}?device_id=dev-a&device_id=dev-b")
    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "repeated_parameter"


def test_api_unknown_device(local, db_path):
    response = local.get(PATH, params={"device_id": "nobody"})
    assert response.status_code == 404
    assert response.json() == {"detail": "Device not found."}


def test_api_missing_database(tmp_path, settings_for):
    missing = tmp_path / "missing" / "recommend.db"
    settings_for(missing)
    response = client_at("127.0.0.1").get(PATH, params={"device_id": "a"})
    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable."}
    assert not missing.parent.exists()


def test_api_uninitialized_database(tmp_path, settings_for):
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    settings_for(empty)
    response = client_at("127.0.0.1").get(PATH, params={"device_id": "a"})
    assert response.status_code == 503
    assert empty.stat().st_size == 0


def test_api_unexpected_error_is_generic(local, db_path, monkeypatch):
    store(db_path, "dev-a", vacant())

    def broken(*args, **kwargs):
        raise RuntimeError("secret detail")
    monkeypatch.setattr(recommendation_service, "recommendations", broken)
    response = local.get(PATH, params={"device_id": "dev-a"})
    assert response.status_code == 500
    assert response.json() == {"detail": "Recommendation evaluation failed."}


def test_api_does_not_change_the_database(local, db_path):
    store(db_path, "dev-a", vacant())
    before = dump(db_path)
    mtime = os.stat(db_path).st_mtime_ns
    for _ in range(3):
        get(local)
    local.get(PATH, params={"device_id": "nobody"})
    assert dump(db_path) == before
    assert os.stat(db_path).st_mtime_ns == mtime


def test_api_uses_the_read_only_connection(local, db_path, monkeypatch):
    store(db_path, "dev-a", vacant())
    import backend.database as database

    def refused(*args, **kwargs):
        raise AssertionError("read-write connection used")
    monkeypatch.setattr(database, "connect", refused)
    assert local.get(PATH, params={"device_id": "dev-a"}).status_code == 200


def test_service_sql_only_reads_and_uses_parameters():
    for sql in recommendation_service.ALL_SQL:
        words = sql.upper().split()
        assert words[0] == "SELECT"
        for word in ("INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE",
                     "DROP", "ALTER", "ATTACH", "PRAGMA"):
            assert word not in words
        assert "%" not in sql and "{" not in sql


def test_query_plans_use_indexes(db_path):
    store(db_path, "dev-a", vacant())
    params = {"device_id": "dev-a", "low": utc_timestamp(at(-700))}
    with sqlite3.connect(db_path) as conn:
        for sql in recommendation_service.ALL_SQL:
            used = {k: v for k, v in params.items() if f":{k}" in sql}
            plan = " | ".join(row[3] for row in conn.execute(
                "EXPLAIN QUERY PLAN " + sql, used))
            assert "SCAN" not in plan, plan
            assert "TEMP B-TREE" not in plan, plan


def test_no_control_or_write_code():
    for module in (rules, recommendation_service):
        code = inspect.getsource(module).lower().split('"""', 2)[2]
        for word in ("relay", "post(", "httpx", "requests",
                     "insert into", "update "):
            assert word not in code, (module.__name__, word)


# ---------------------------------------------------------------
# Security
# ---------------------------------------------------------------

@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "::ffff:127.0.0.1"])
def test_loopback_allowed(db_path, settings_for, host):
    settings_for(db_path)
    store(db_path, "dev-a", vacant())
    assert client_at(host).get(PATH, params={
        "device_id": "dev-a"}).status_code == 200


@pytest.mark.parametrize("host", ["192.168.1.20", "10.0.0.5", "8.8.8.8",
                                  "::2", "fe80::1", "127.0.0.2",
                                  "testclient"])
def test_non_loopback_refused(db_path, settings_for, host):
    settings_for(db_path)
    store(db_path, "dev-a", vacant())
    response = client_at(host).get(PATH, params={"device_id": "bad id!"})
    assert response.status_code == 403
    assert response.json() == {"detail": backend.ENERGY_LOOPBACK_DETAIL}


@pytest.mark.parametrize("headers", [
    {"X-Forwarded-For": "127.0.0.1"}, {"X-Real-IP": "127.0.0.1"},
    {"Forwarded": "for=127.0.0.1"}, {"Host": "127.0.0.1"},
    {"Origin": "http://127.0.0.1:5500"},
])
def test_spoofed_headers_refused(db_path, settings_for, headers):
    settings_for(db_path)
    store(db_path, "dev-a", vacant())
    response = client_at("192.168.1.20").get(
        PATH, params={"device_id": "dev-a"}, headers=headers)
    assert response.status_code == 403


def test_refusal_log_has_no_address(db_path, settings_for, caplog):
    settings_for(db_path)
    with caplog.at_level(logging.WARNING):
        client_at("192.168.1.77").get(PATH, params={"device_id": "dev-a"})
    assert "192.168.1.77" not in caplog.text


# ---------------------------------------------------------------
# Existing endpoints, OpenAPI and README
# ---------------------------------------------------------------

def test_existing_endpoints_unchanged(local, db_path):
    store(db_path, "dev-a", vacant())
    params = {"device_id": "dev-a", "start_time": utc_timestamp(at(-700)),
              "end_time": utc_timestamp(at(1))}
    before = [local.get(p, params=params).json() for p in (
        "/api/v1/energy/summary", "/api/v1/history/appliances",
        "/api/v1/history/occupancy")]
    get(local)
    after = [local.get(p, params=params).json() for p in (
        "/api/v1/energy/summary", "/api/v1/history/appliances",
        "/api/v1/history/occupancy")]
    assert before == after
    assert before[0]["appliances"]["Fan"]["energy_wh"] == pytest.approx(
        45 * 660 / 3600)
    assert local.get("/api/v1/alerts").status_code == 200
    occupancy = local.post("/api/occupancy/predict", json={
        "temperature": 21.76, "humidity": 31.1333333333333,
        "light": 437.333333333333, "co2": 1029.66666666667,
        "humidity_ratio": 0.00502101089021385})
    assert occupancy.json()["prediction"]["occupancy_probability"] == \
        0.9833333333333333
    energy = local.post("/api/energy/predict", json={
        "energy_current": 60.0, "energy_lag_1": 60.0, "energy_lag_2": 40.0,
        "energy_lag_3": 60.0, "energy_lag_6": 50.0,
        "energy_rolling_mean_3": 53.333333333333336,
        "energy_rolling_mean_6": 53.333333333333336,
        "time_sin": 0.9537169507482268, "time_cos": 0.3007057995042733,
        "next_day_of_week": 5, "next_is_weekend": 1})
    assert energy.json()["prediction"]["predicted_energy"] == \
        55.253328259294484
    for appliance, power, score in (("Fan", 85.0, 0.19430900059564493),
                                    ("LED", 15.0, 0.13115959374338348)):
        demo = local.post("/api/anomaly/demo/predict", json={
            "appliance": appliance, "power_w": power, "state": 1})
        assert demo.json()["prediction"]["anomaly_score"] == score


def test_openapi_documents_the_endpoint():
    paths = TestClient(backend.app).get("/openapi.json").json()["paths"]
    assert set(paths[PATH]) == {"get"}
    assert {p["name"] for p in paths[PATH]["get"]["parameters"]} == {
        "device_id"}


def test_readme_documents_recommendations():
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(
        encoding="utf-8")
    for text in ("/api/v1/energy/recommendations", "R1_FAN_UNOCCUPIED",
                 "R2_LED_UNOCCUPIED", "estimated_potential",
                 "does not\nswitch", "PIR"):
        assert text in readme, text
