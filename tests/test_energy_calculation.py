"""Task 15B: timestamp-based appliance energy calculation.

Expected values are worked out by hand in the comments, from
E (Wh) = P (W) * counted seconds / 3600, with counted = min(gap, G).
Stored-data tests use a temporary database; the development database is
never used.
"""

import dataclasses
import inspect
import math
import random
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from backend import main as backend
from backend.database import connect, connect_readonly, initialize_database
from backend.services import energy_calculation as ec
from backend.services.energy_calculation import (
    DEFAULT_MAX_GAP_SECONDS, LOCAL_TIMEZONE, PowerReading, build_intervals,
    calculate_energy, combine_energy, daily_energy, local_day_bounds,
    parse_db_timestamp, summarize_energy)
from simulator import main as sim_main

T0 = datetime(2026, 12, 12, 6, 0, 0, tzinfo=timezone.utc)
SIM = "simulated"


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def series(points, source=SIM, start_sequence=1, session_id=None):
    """points: [(seconds after T0, watts)] -> readings with sequences."""
    return [PowerReading(at(s), w, source, start_sequence + i, session_id)
            for i, (s, w) in enumerate(points)]


# ---------------------------------------------------------------
# Required hand-calculated examples
# ---------------------------------------------------------------

def test_45_watts_for_60_seconds_is_0_75_wh():
    # 45 * 60 / 3600 = 0.75 Wh
    result = calculate_energy(series([(0, 45.0), (60, 45.0)]))
    assert result.energy_wh == pytest.approx(0.75, abs=1e-12)
    assert result.energy_kwh == pytest.approx(0.00075, abs=1e-15)
    assert result.measured_seconds == 60.0
    assert result.unmeasured_seconds == 0.0
    assert result.coverage_percent == 100.0
    assert result.average_power_w == pytest.approx(45.0)


def test_12_watts_for_300_seconds_is_1_wh():
    # 12 * 300 / 3600 = 1 Wh = 0.001 kWh (G raised so 300 s counts)
    result = calculate_energy(series([(0, 12.0), (300, 12.0)]),
                              max_gap_seconds=300)
    assert result.energy_wh == pytest.approx(1.0, abs=1e-12)
    assert result.energy_kwh == pytest.approx(0.001, abs=1e-15)


def test_zero_watts_adds_no_energy_but_is_measured_time():
    result = calculate_energy(series([(0, 0.0), (30, 0.0), (60, 0.0)]))
    assert result.energy_wh == 0.0
    assert result.measured_seconds == 60.0
    assert result.coverage_percent == 100.0
    assert result.average_power_w == 0.0


def test_long_gap_is_capped_and_the_rest_is_unmeasured():
    # 45 W, next reading 300 s later, G = 60 s:
    # counted 60 s -> 45 * 60 / 3600 = 0.75 Wh; unmeasured 240 s; 20 %
    result = calculate_energy(series([(0, 45.0), (300, 45.0)]))
    assert result.energy_wh == pytest.approx(0.75)
    assert result.measured_seconds == 60.0
    assert result.unmeasured_seconds == 240.0
    assert result.period_seconds == 300.0
    assert result.coverage_percent == pytest.approx(20.0)
    assert build_intervals(series([(0, 45.0), (300, 45.0)])).capped_gaps == 1


def test_midnight_split_conserves_energy():
    # Karachi midnight is 19:00 UTC. 45 W from 18:58 to 19:02 UTC (G 300):
    # 120 s each side: 45 * 120 / 3600 = 1.5 Wh per day, 3 Wh in total.
    start = datetime(2026, 12, 12, 18, 58, tzinfo=timezone.utc)
    end = start + timedelta(minutes=4)
    readings = [PowerReading(start, 45.0, SIM, 1),
                PowerReading(end, 45.0, SIM, 2)]
    intervals = build_intervals(readings, max_gap_seconds=300)
    days = daily_energy(intervals, start, end)
    assert [d.day for d in days] == [date(2026, 12, 12), date(2026, 12, 13)]
    assert [d.summary.energy_wh for d in days] == [
        pytest.approx(1.5), pytest.approx(1.5)]
    total = summarize_energy(intervals, start, end).energy_wh
    assert total == pytest.approx(3.0)
    assert sum(d.summary.energy_wh for d in days) == pytest.approx(total)


def test_combined_fan_and_led_equals_their_separate_sum():
    # Fan 45 W for 60 s = 0.75 Wh. LED readings at other times:
    # 12 W for 20 s + 9 W for 40 s = (240 + 360) / 3600 = 0.16667 Wh.
    start, end = at(0), at(60)
    fan = calculate_energy(series([(0, 45.0), (60, 45.0)]), start, end)
    led = calculate_energy(series([(0, 12.0), (20, 9.0), (60, 9.0)]),
                           start, end)
    combined = combine_energy({"Fan": fan, "LED": led})
    assert fan.energy_wh == pytest.approx(0.75)
    assert led.energy_wh == pytest.approx(600 / 3600)
    assert combined.energy_wh == pytest.approx(fan.energy_wh + led.energy_wh)
    assert combined.energy_kwh == pytest.approx(combined.energy_wh / 1000)
    assert combined.appliances["Fan"] is fan
    assert combined.appliances["LED"] is led


# ---------------------------------------------------------------
# Regular and irregular intervals
# ---------------------------------------------------------------

def test_regular_intervals():
    # 10 readings, 2 s apart, 45 W: 9 intervals, 18 s, 45*18/3600 = 0.225
    result = calculate_energy(series([(2 * i, 45.0) for i in range(10)]))
    assert result.energy_wh == pytest.approx(0.225)
    assert result.measured_seconds == 18.0


def test_irregular_intervals_use_actual_elapsed_time():
    # 45 W for 1.5 s, 0 W for 2.5 s, 45 W for 6 s; the last 12 W reading
    # adds nothing: (67.5 + 0 + 270) / 3600 = 0.09375 Wh over 10 s.
    result = calculate_energy(series(
        [(0, 45.0), (1.5, 0.0), (4.0, 45.0), (10.0, 12.0)]))
    assert result.energy_wh == pytest.approx(0.09375)
    assert result.measured_seconds == 10.0
    assert result.average_power_w == pytest.approx(33.75)


def test_energy_does_not_depend_on_the_number_of_readings():
    sparse = calculate_energy(series([(0, 45.0), (60, 45.0)]))
    dense = calculate_energy(series([(2 * i, 45.0) for i in range(31)]))
    assert sparse.energy_wh == pytest.approx(dense.energy_wh)
    assert sparse.energy_wh == pytest.approx(0.75)


def test_power_is_held_not_averaged():
    # 0 W for 60 s, then 100 W for 60 s: 100*60/3600 = 1.6667 Wh.
    # The trapezoid rule would give (50*60 + 100*60)/3600 = 2.5 Wh.
    result = calculate_energy(series([(0, 0.0), (60, 100.0), (120, 100.0)]))
    assert result.energy_wh == pytest.approx(6000 / 3600)
    assert result.energy_wh != pytest.approx(2.5)


def test_millisecond_timestamps():
    # 45 W for 0.25 s: 45 * 0.25 / 3600 = 0.003125 Wh
    result = calculate_energy(series([(0, 45.0), (0.25, 45.0)]))
    assert result.energy_wh == pytest.approx(0.003125)
    assert result.measured_seconds == 0.25
    assert result.period_seconds == 0.25
    assert result.coverage_percent == 100.0


# ---------------------------------------------------------------
# Maximum gap G
# ---------------------------------------------------------------

def test_default_gap_is_60_seconds():
    assert DEFAULT_MAX_GAP_SECONDS == 60.0
    assert inspect.signature(calculate_energy).parameters[
        "max_gap_seconds"].default == DEFAULT_MAX_GAP_SECONDS
    assert inspect.signature(build_intervals).parameters[
        "max_gap_seconds"].default == DEFAULT_MAX_GAP_SECONDS


@pytest.mark.parametrize("gap, counted, unmeasured, capped", [
    (59.999, 59.999, 0.0, 0),     # just below G: all measured
    (60.0, 60.0, 0.0, 0),         # exactly G: all measured
    (60.001, 60.0, 0.001, 1),     # just above G: 1 ms unmeasured
])
def test_gap_boundary_below_at_and_above_g(gap, counted, unmeasured, capped):
    readings = series([(0, 36.0), (gap, 36.0)])
    result = calculate_energy(readings)
    assert result.measured_seconds == pytest.approx(counted, abs=1e-9)
    assert result.unmeasured_seconds == pytest.approx(unmeasured, abs=1e-9)
    assert result.energy_wh == pytest.approx(36.0 * counted / 3600)
    assert build_intervals(readings).capped_gaps == capped


@pytest.mark.parametrize("gap, energy, coverage", [
    (30, 45 * 30 / 3600, 10.0),
    (60, 45 * 60 / 3600, 20.0),
    (300, 45 * 300 / 3600, 100.0),
])
def test_g_changes_coverage_and_energy(gap, energy, coverage):
    result = calculate_energy(series([(0, 45.0), (300, 45.0)]),
                              max_gap_seconds=gap)
    assert result.energy_wh == pytest.approx(energy)
    assert result.coverage_percent == pytest.approx(coverage)


@pytest.mark.parametrize("bad", [0, -1, 0.0, math.nan, math.inf, True,
                                 "60", None, 86_400.001])
def test_invalid_max_gap_is_rejected(bad):
    with pytest.raises(ValueError, match="max_gap_seconds"):
        calculate_energy(series([(0, 1.0), (1, 1.0)]), max_gap_seconds=bad)


def test_largest_allowed_gap():
    result = calculate_energy(series([(0, 10.0), (86_400, 10.0)]),
                              max_gap_seconds=86_400)
    assert result.energy_wh == pytest.approx(240.0)


# ---------------------------------------------------------------
# Equal, duplicate and out-of-order readings
# ---------------------------------------------------------------

def test_equal_timestamps_form_no_interval_and_the_last_one_is_held():
    # Sequences 1 and 2 at the same time; 2 (0 W) is held for 60 s.
    readings = [PowerReading(at(0), 45.0, SIM, 1),
                PowerReading(at(0), 0.0, SIM, 2),
                PowerReading(at(60), 0.0, SIM, 3)]
    result = calculate_energy(readings)
    assert result.energy_wh == 0.0
    assert result.measured_seconds == 60.0
    assert len(build_intervals(readings).intervals) == 1


def test_equal_timestamps_without_sequences_add_no_energy():
    one = [PowerReading(at(0), 45.0, SIM), PowerReading(at(60), 45.0, SIM)]
    doubled = [one[0], one[0], one[1]]
    assert calculate_energy(doubled).energy_wh == pytest.approx(
        calculate_energy(one).energy_wh)


def test_exact_duplicate_reading_is_ignored_and_counted():
    readings = series([(0, 45.0), (60, 45.0)])
    intervals = build_intervals([readings[0], readings[0], readings[1]])
    assert intervals.duplicate_readings == 1
    assert intervals.reading_count == 3
    assert summarize_energy(intervals).energy_wh == pytest.approx(0.75)


def test_duplicate_timestamp_with_reused_sequence_and_other_power_is_an_error():
    readings = [PowerReading(at(0), 45.0, SIM, 1),
                PowerReading(at(0), 50.0, SIM, 1),
                PowerReading(at(60), 45.0, SIM, 2)]
    with pytest.raises(ValueError, match="appears twice"):
        build_intervals(readings)


def test_out_of_order_input_gives_the_same_result():
    readings = series([(0, 45.0), (1.5, 0.0), (4.0, 45.0), (10.0, 12.0),
                       (11.0, 30.0)])
    shuffled = readings[:]
    random.Random(15).shuffle(shuffled)
    assert shuffled != readings
    assert calculate_energy(shuffled) == calculate_energy(readings)


def test_sequence_going_down_in_time_is_rejected_not_treated_as_restart():
    readings = [PowerReading(at(0), 45.0, SIM, 5),
                PowerReading(at(10), 45.0, SIM, 3)]
    with pytest.raises(ValueError, match="not accepted as a restart"):
        build_intervals(readings)


# ---------------------------------------------------------------
# Missing sequence numbers and sessions
# ---------------------------------------------------------------

def test_missing_sequence_numbers_are_counted():
    # Sequences 1, 2, 5, 6: 3 and 4 are missing. Time decides the energy:
    # 45 W for 3 * 10 s = 0.375 Wh.
    readings = [PowerReading(at(s), 45.0, SIM, q)
                for s, q in [(0, 1), (10, 2), (20, 5), (30, 6)]]
    intervals = build_intervals(readings)
    assert intervals.missing_sequence_numbers == 2
    assert summarize_energy(intervals).energy_wh == pytest.approx(0.375)


def test_no_interval_crosses_a_session_boundary():
    # Session a: 45 W for 30 s; session b (sequence restarts at 0, which is
    # allowed only because the boundary is given): 45 W for 30 s.
    # 45 * 60 / 3600 = 0.75 Wh; 30..100 s is unmeasured (70 s).
    readings = (series([(0, 45.0), (30, 45.0)], session_id="boot-a")
                + series([(100, 45.0), (130, 45.0)], start_sequence=0,
                         session_id="boot-b"))
    intervals = build_intervals(readings)
    result = summarize_energy(intervals)
    assert intervals.session_count == 2
    assert result.energy_wh == pytest.approx(0.75)
    assert result.measured_seconds == 60.0
    assert result.unmeasured_seconds == 70.0
    # Without the boundary the same readings are one session, and the
    # sequence reset is an error rather than a guessed restart.
    plain = [dataclasses.replace(r, session_id=None) for r in readings]
    with pytest.raises(ValueError, match="restart"):
        build_intervals(plain)


def test_session_boundary_stops_the_hold_even_within_g():
    # Gap of 20 s (< G) across a boundary is still unmeasured.
    readings = (series([(0, 60.0), (10, 60.0)], session_id=1)
                + series([(30, 60.0), (40, 60.0)], start_sequence=3,
                         session_id=2))
    result = calculate_energy(readings)
    assert result.measured_seconds == 20.0
    assert result.unmeasured_seconds == 20.0
    single = [dataclasses.replace(r, session_id=None) for r in readings]
    assert calculate_energy(single).measured_seconds == 40.0


def test_overlapping_sessions_are_rejected():
    readings = (series([(0, 1.0), (50, 1.0)], session_id="a")
                + series([(20, 1.0), (60, 1.0)], start_sequence=10,
                         session_id="b"))
    with pytest.raises(ValueError, match="overlap"):
        build_intervals(readings)


def test_sessions_of_different_id_types():
    readings = (series([(0, 1.0), (10, 1.0)], session_id="a")
                + series([(10, 1.0), (20, 1.0)], start_sequence=5,
                         session_id=7))
    assert calculate_energy(readings).measured_seconds == 20.0


# ---------------------------------------------------------------
# Periods, final reading, coverage and average power
# ---------------------------------------------------------------

def test_final_reading_adds_no_energy():
    assert calculate_energy(series([(0, 45.0)])).energy_wh == 0.0
    result = calculate_energy(series([(0, 45.0)]), at(0), at(60))
    assert result.energy_wh == 0.0
    assert result.measured_seconds == 0.0
    assert result.unmeasured_seconds == 60.0
    assert result.coverage_percent == 0.0
    assert result.average_power_w is None


def test_single_reading_without_period_has_no_coverage():
    result = calculate_energy(series([(0, 45.0)]))
    assert result.period_seconds == 0.0
    assert result.coverage_percent is None


def test_no_readings():
    result = calculate_energy([])
    assert (result.energy_wh, result.period_start, result.coverage_percent,
            result.average_power_w) == (0.0, None, None, None)
    window = calculate_energy([], at(0), at(100))
    assert window.unmeasured_seconds == 100.0
    assert window.coverage_percent == 0.0


def test_period_clips_held_intervals_and_counts_reading_before_start():
    # 45 W held from -30 s to +30 s (G 60): only 0..30 s is inside.
    # Then 0 W from 30 s; nothing after the last reading at 60 s.
    readings = series([(-30, 45.0), (30, 0.0), (60, 0.0)])
    result = calculate_energy(readings, at(0), at(100))
    assert result.energy_wh == pytest.approx(45 * 30 / 3600)
    assert result.measured_seconds == 60.0
    assert result.unmeasured_seconds == 40.0
    assert result.coverage_percent == pytest.approx(60.0)


def test_average_power_is_over_measured_time_only():
    # 45 W for 60 s, 0 W for 60 s (capped from 300 s), last 12 W adds
    # nothing: 0.75 Wh over 120 s measured = 22.5 W; coverage 120/360.
    result = calculate_energy(series([(0, 45.0), (60, 0.0), (360, 12.0)]))
    assert result.energy_wh == pytest.approx(0.75)
    assert result.measured_seconds == 120.0
    assert result.average_power_w == pytest.approx(22.5)
    assert result.coverage_percent == pytest.approx(100 * 120 / 360)


def test_unmeasured_plus_measured_is_the_period():
    rng = random.Random(7)
    points, t = [], 0.0
    for _ in range(200):
        t += rng.choice([0.0, 0.5, 2.0, 7.0, 59.0, 61.0, 400.0])
        points.append((round(t, 3), rng.choice([0.0, 9.0, 45.0, 101.0])))
    result = calculate_energy(series(points), at(-50), at(t + 50))
    assert result.measured_seconds + result.unmeasured_seconds == \
        pytest.approx(result.period_seconds, abs=1e-6)
    assert 0 <= result.coverage_percent <= 100


# ---------------------------------------------------------------
# Data source labels
# ---------------------------------------------------------------

def test_energy_is_reported_per_source():
    readings = [PowerReading(at(0), 36.0, "esp32", 1),
                PowerReading(at(10), 72.0, SIM, 2),
                PowerReading(at(20), 0.0, SIM, 3)]
    result = calculate_energy(readings)
    assert dict(result.energy_wh_by_source) == {
        "esp32": pytest.approx(0.1), SIM: pytest.approx(0.2)}
    assert dict(result.measured_seconds_by_source) == {"esp32": 10.0,
                                                       SIM: 10.0}


def test_simulated_energy_is_never_labelled_as_hardware():
    result = calculate_energy(series([(0, 45.0), (60, 45.0)]))
    assert list(result.energy_wh_by_source) == [SIM]
    combined = combine_energy({"Fan": result})
    assert list(combined.energy_wh_by_source) == [SIM]


def test_results_are_read_only():
    result = calculate_energy(series([(0, 45.0), (60, 45.0)]))
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.energy_wh = 1.0
    with pytest.raises(TypeError):
        result.energy_wh_by_source["esp32"] = 1.0


# ---------------------------------------------------------------
# Combined energy
# ---------------------------------------------------------------

def test_combined_reports_lowest_coverage_and_sources():
    start, end = at(0), at(100)
    fan = calculate_energy(series([(0, 45.0), (100, 45.0)]), start, end)
    led = calculate_energy(series([(0, 12.0), (50, 12.0)]), start, end)
    combined = combine_energy({"Fan": fan, "LED": led})
    assert fan.coverage_percent == 60.0 and led.coverage_percent == 50.0
    assert combined.lowest_coverage_percent == 50.0
    assert combined.energy_wh_by_source[SIM] == pytest.approx(
        fan.energy_wh + led.energy_wh)


def test_combine_rejects_different_periods_and_unknown_names():
    a = calculate_energy(series([(0, 1.0), (10, 1.0)]), at(0), at(10))
    b = calculate_energy(series([(0, 1.0), (10, 1.0)]), at(0), at(20))
    with pytest.raises(ValueError, match="same period"):
        combine_energy({"Fan": a, "LED": b})
    with pytest.raises(ValueError, match="Unknown appliance"):
        combine_energy({"Heater": a})
    with pytest.raises(ValueError, match="EnergySummary"):
        combine_energy({"Fan": 0.75})
    with pytest.raises(ValueError, match="empty"):
        combine_energy({})


# ---------------------------------------------------------------
# Days in Asia/Karachi
# ---------------------------------------------------------------

def test_local_timezone_is_karachi():
    assert ec.LOCAL_TIMEZONE_NAME == "Asia/Karachi"
    assert LOCAL_TIMEZONE == ZoneInfo("Asia/Karachi")
    start, end = local_day_bounds(date(2026, 12, 12))
    assert start == datetime(2026, 12, 11, 19, tzinfo=timezone.utc)
    assert end == datetime(2026, 12, 12, 19, tzinfo=timezone.utc)


def test_utc_midnight_is_not_a_day_boundary():
    # 23:59 to 00:01 UTC is 04:59 to 05:01 in Karachi: one local day.
    start = datetime(2026, 12, 12, 23, 59, tzinfo=timezone.utc)
    readings = [PowerReading(start, 45.0, SIM, 1),
                PowerReading(start + timedelta(minutes=2), 45.0, SIM, 2)]
    intervals = build_intervals(readings, max_gap_seconds=120)
    days = daily_energy(intervals, start, start + timedelta(minutes=2))
    assert [d.day for d in days] == [date(2026, 12, 13)]
    assert days[0].summary.energy_wh == pytest.approx(1.5)


@pytest.mark.parametrize("day, hours", [
    (date(2026, 12, 12), 24),
    (date(2008, 6, 1), 23),      # Pakistan daylight saving time began
    (date(2008, 10, 31), 25),    # and ended (clocks back at midnight)
    (date(2009, 4, 15), 23),
])
def test_local_day_lengths_follow_the_timezone_database(day, hours):
    start, end = local_day_bounds(day)
    assert end - start == timedelta(hours=hours)
    # 10 W, one reading per hour from an hour before to an hour after.
    readings = [PowerReading(start + timedelta(hours=h), 10.0, SIM, h + 1)
                for h in range(-1, hours + 2)]
    intervals = build_intervals(readings, max_gap_seconds=3600)
    days = daily_energy(intervals, start, end)
    assert [d.day for d in days] == [day]
    assert days[0].summary.energy_wh == pytest.approx(10.0 * hours)


def test_daily_split_conserves_energy_over_several_days():
    rng = random.Random(3)
    points, t = [], 0.0
    while t < 3 * 86_400:
        t += rng.choice([1.0, 2.0, 30.0, 59.9, 60.0, 600.0, 7200.0])
        points.append((t, rng.choice([0.0, 9.0, 12.0, 45.0, 101.0])))
    intervals = build_intervals(series(points), max_gap_seconds=7200)
    start, end = at(-3600), at(t + 3600)
    days = daily_energy(intervals, start, end)
    total = summarize_energy(intervals, start, end)
    assert len(days) >= 3
    assert sum(d.summary.energy_wh for d in days) == pytest.approx(
        total.energy_wh, rel=1e-12)
    assert sum(d.summary.measured_seconds for d in days) == pytest.approx(
        total.measured_seconds, abs=1e-6)
    assert sum(d.summary.period_seconds for d in days) == pytest.approx(
        total.period_seconds, abs=1e-6)
    assert days[0].summary.period_start == start
    assert days[-1].summary.period_end == end


def test_daily_energy_of_a_period_inside_one_day():
    intervals = build_intervals(series([(0, 45.0), (60, 45.0)]))
    days = daily_energy(intervals, at(0), at(60))
    assert len(days) == 1 and days[0].day == date(2026, 12, 12)
    assert days[0].summary.energy_wh == pytest.approx(0.75)


def test_daily_energy_accepts_another_zone():
    start = datetime(2026, 12, 12, 23, 30, tzinfo=timezone.utc)
    intervals = build_intervals([PowerReading(start, 60.0, SIM, 1),
                                 PowerReading(start + timedelta(hours=1),
                                              60.0, SIM, 2)],
                                max_gap_seconds=3600)
    days = daily_energy(intervals, start, start + timedelta(hours=1),
                        zone=ZoneInfo("UTC"))
    assert [d.summary.energy_wh for d in days] == [pytest.approx(30.0),
                                                   pytest.approx(30.0)]


# ---------------------------------------------------------------
# Time zones of the input
# ---------------------------------------------------------------

def test_offset_timestamps_are_the_same_instants():
    pkt = timezone(timedelta(hours=5))
    utc_readings = series([(0, 45.0), (60, 45.0)])
    local_readings = [dataclasses.replace(r, timestamp=r.timestamp.astimezone(
        pkt)) for r in utc_readings]
    assert calculate_energy(local_readings) == calculate_energy(utc_readings)
    result = calculate_energy(local_readings, at(0).astimezone(pkt),
                              at(60).astimezone(pkt))
    assert result.period_start.tzinfo == timezone.utc
    assert result.energy_wh == pytest.approx(0.75)


def test_naive_timestamps_are_rejected():
    naive = PowerReading(datetime(2026, 12, 12, 6), 45.0, SIM, 1)
    with pytest.raises(ValueError, match="timezone-aware"):
        calculate_energy([naive])
    with pytest.raises(ValueError, match="timezone-aware"):
        calculate_energy(series([(0, 1.0)]), datetime(2026, 12, 12),
                         at(10))


# ---------------------------------------------------------------
# Invalid input
# ---------------------------------------------------------------

@pytest.mark.parametrize("change, message", [
    ({"power_w": -0.1}, "power_w"),
    ({"power_w": math.nan}, "power_w"),
    ({"power_w": math.inf}, "power_w"),
    ({"power_w": True}, "power_w"),
    ({"power_w": "45"}, "power_w"),
    ({"power_w": None}, "power_w"),
    ({"source": "live"}, "source"),
    ({"source": None}, "source"),
    ({"sequence": -1}, "sequence"),
    ({"sequence": 1.0}, "sequence"),
    ({"sequence": True}, "sequence"),
    ({"timestamp": "2026-12-12T06:00:00.000Z"}, "timestamp"),
    ({"session_id": ["boot"]}, "session_id"),
])
def test_invalid_readings_are_rejected(change, message):
    reading = dataclasses.replace(series([(0, 45.0)])[0], **change)
    with pytest.raises(ValueError, match=message):
        calculate_energy([reading])


def test_invalid_reading_objects_and_periods():
    readings = series([(0, 1.0), (10, 1.0)])
    with pytest.raises(ValueError, match="PowerReading"):
        calculate_energy([(at(0), 1.0)])
    with pytest.raises(ValueError, match="both"):
        calculate_energy(readings, start=at(0))
    with pytest.raises(ValueError, match="later"):
        calculate_energy(readings, at(10), at(10))
    with pytest.raises(ValueError, match="later"):
        calculate_energy(readings, at(10), at(0))
    intervals = build_intervals(readings)
    with pytest.raises(ValueError, match="start and end"):
        daily_energy(intervals, None, at(10))
    with pytest.raises(ValueError, match="ZoneInfo"):
        daily_energy(intervals, at(0), at(10), zone=timezone.utc)
    with pytest.raises(ValueError, match="build_intervals"):
        summarize_energy(readings)
    with pytest.raises(ValueError, match="build_intervals"):
        daily_energy(readings, at(0), at(10))


def test_error_messages_contain_no_power_values():
    with pytest.raises(ValueError) as error:
        calculate_energy([dataclasses.replace(series([(0, 1.0)])[0],
                                              power_w=-123.456)])
    assert "123" not in str(error.value)


# ---------------------------------------------------------------
# Stored timestamps
# ---------------------------------------------------------------

def test_parse_db_timestamp():
    assert parse_db_timestamp("2026-12-12T10:15:00.123Z") == datetime(
        2026, 12, 12, 10, 15, 0, 123000, tzinfo=timezone.utc)
    assert parse_db_timestamp("2026-12-12T10:15:00Z") == datetime(
        2026, 12, 12, 10, 15, tzinfo=timezone.utc)


@pytest.mark.parametrize("bad", [
    "2026-12-12 10:15:00.000Z", "2026-12-12T10:15:00.12Z",
    "2026-12-12T10:15:00.000", "2026-12-12T10:15:00+00:00",
    "2026-02-30T00:00:00.000Z", "2026-12-12T24:00:00.000Z",
    "２026-12-12T10:15:00.000Z", " 2026-12-12T10:15:00.000Z",
    "2026-12-12T10:15:00.000Z\n", "", None, 1765534500,
])
def test_parse_db_timestamp_rejects_other_formats(bad):
    with pytest.raises(ValueError):
        parse_db_timestamp(bad)


# ---------------------------------------------------------------
# Stored readings (temporary database)
# ---------------------------------------------------------------

STORED_ROWS = """
SELECT r.received_at, r.sequence, r.source, a.power_w
FROM appliance_readings a JOIN sensor_readings r ON r.id = a.sensor_reading_id
WHERE r.device_id = :device_id AND a.appliance_name = :appliance
ORDER BY r.received_at, r.id
"""


def stored_readings(db_path, device_id, appliance):
    with connect_readonly(db_path) as conn:
        rows = conn.execute(STORED_ROWS, {"device_id": device_id,
                                          "appliance": appliance}).fetchall()
    return [PowerReading(parse_db_timestamp(row["received_at"]),
                         row["power_w"], row["source"], row["sequence"])
            for row in rows]


def test_stored_rows_give_hand_calculated_energy(tmp_path):
    # Fan 45 W at 0 s, 0 W at 90 s (held 60 s by G), 45 W at 100 s and
    # 160.5 s. Fan: 45*60 + 0*10 + 45*60(capped from 60.5) = 5400 W s
    # = 1.5 Wh. LED 12 W throughout: 12 * (60 + 10 + 60) / 3600 Wh.
    db_path = str(tmp_path / "energy.db")
    initialize_database(db_path)
    times = ["2026-12-12T06:00:00.000Z", "2026-12-12T06:01:30.000Z",
             "2026-12-12T06:01:40.000Z", "2026-12-12T06:02:40.500Z"]
    fan = [45.0, 0.0, 45.0, 45.0]
    with connect(db_path) as conn:
        conn.execute("INSERT INTO devices (device_id, name, device_type) "
                     "VALUES ('sim-e', 'Simulator', 'simulator')")
        for sequence, (moment, watts) in enumerate(zip(times, fan)):
            reading_id = conn.execute(
                "INSERT INTO sensor_readings (device_id, sequence, "
                "received_at, source) VALUES ('sim-e', ?, ?, 'simulated')",
                (sequence, moment)).lastrowid
            for name, power in (("Fan", watts), ("LED", 12.0)):
                conn.execute(
                    "INSERT INTO appliance_readings (sensor_reading_id, "
                    "appliance_name, state, power_w, received_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (reading_id, name, int(power > 0), power, moment))
        conn.commit()
    start = parse_db_timestamp(times[0])
    end = parse_db_timestamp(times[-1])
    fan_energy = calculate_energy(stored_readings(db_path, "sim-e", "Fan"),
                                  start, end)
    led_energy = calculate_energy(stored_readings(db_path, "sim-e", "LED"),
                                  start, end)
    assert fan_energy.energy_wh == pytest.approx(1.5)
    assert fan_energy.measured_seconds == 130.0
    assert fan_energy.unmeasured_seconds == pytest.approx(30.5)
    assert led_energy.energy_wh == pytest.approx(12 * 130 / 3600)
    combined = combine_energy({"Fan": fan_energy, "LED": led_energy})
    assert combined.energy_wh == pytest.approx(1.5 + 12 * 130 / 3600)
    assert list(combined.energy_wh_by_source) == [SIM]


def test_simulator_energy_comes_from_received_times_not_the_interval(
        tmp_path, monkeypatch):
    # The simulator is configured for 2 s, but with --interval 0 the
    # readings arrive milliseconds apart. Energy must follow the stored
    # times, not 2 s per reading.
    db_path = str(tmp_path / "sim.db")
    initialize_database(db_path)
    key = "test-simulator-key-for-energy-01"
    monkeypatch.setattr(backend, "settings", dataclasses.replace(
        backend.settings, db_path=db_path, simulator_api_key=key))
    http = TestClient(backend.app, raise_server_exceptions=False,
                      client=("127.0.0.1", 50000))
    code = sim_main.main(
        ["--scenario", "A", "--interval", "0", "--device-id", "sim-energy"],
        env={"SMART_HOME_SIMULATOR_API_KEY": key,
             "SMART_HOME_DB_PATH": db_path},
        http=http, out=lambda *args: None, sleep=lambda seconds: None)
    assert code == 0
    readings = stored_readings(db_path, "sim-energy", "Fan")
    assert len(readings) >= 2
    by_hand = sum(a.power_w * min((b.timestamp - a.timestamp)
                                  .total_seconds(), 60.0)
                  for a, b in zip(readings, readings[1:])) / 3600
    assumed = sum(a.power_w * 2.0 for a in readings[:-1]) / 3600
    result = calculate_energy(readings)
    assert result.energy_wh == pytest.approx(by_hand, abs=1e-9)
    assert result.energy_wh < assumed
    assert list(result.energy_wh_by_source) == [SIM]


# ---------------------------------------------------------------
# The engine is pure
# ---------------------------------------------------------------

def test_engine_has_no_database_or_model_access():
    source = inspect.getsource(ec)
    code = source.split('"""', 2)[2]
    for word in ("sqlite3", "connect", "execute", "joblib", "open(",
                 "requests", "httpx", "logging", "os.environ"):
        assert word not in code, word


def test_engine_does_not_modify_its_input():
    readings = series([(0, 12.0), (5, 0.0), (10, 45.0)])
    readings = [readings[2], readings[0], readings[1]]
    copy = list(readings)
    calculate_energy(readings)
    assert readings == copy
