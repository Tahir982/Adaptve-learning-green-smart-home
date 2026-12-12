"""Timestamp-based appliance energy calculation (pure functions).

Nothing here reads or writes the database, calls a model or keeps state.
The caller supplies the power readings of ONE appliance of ONE device
(for example the Fan rows of appliance_readings, joined to their
sensor_readings row) and gets energy figures back.

Method: zero-order hold (step), never trapezoidal
--------------------------------------------------
A reading's power is held from its timestamp until the next reading of
the same session, but for at most max_gap_seconds (G):

    counted_i   = min(t_next - t_i, G)                       (seconds)
    unmeasured  = (t_next - t_i) - counted_i
    E_i (Wh)    = P_i (W) * counted_i (s) / 3600
    E (kWh)     = E (Wh) / 1000

Fan and LED are switched loads: the power jumps when they switch, so
averaging the two ends of an interval (trapezoid rule) would invent
half-power periods. The reading's power is held instead.

* The last reading of a session has no following reading, so it adds no
  energy: nothing is known about how long it lasted.
* Time is taken only from the timestamps. The number of readings and the
  simulator's configured interval are never used.
* Time that is not covered by a held reading is reported as UNMEASURED.
  Nothing is interpolated or filled in across it.
* Readings with equal timestamps form a zero-length interval (no energy);
  the last of them (highest sequence) is the one that is held.

Maximum gap G (DEFAULT_MAX_GAP_SECONDS = 60 s, provisional)
------------------------------------------------------------
G is the longest time a reading is trusted to describe the appliance.
It is a design choice, not a measured property, and must be reviewed
once real hardware sends data.
* Simulator: its default interval is 2 s, so 60 s still counts a run in
  which up to 29 consecutive readings were lost.
* ESP32: the firmware interval is not fixed yet; at 10 to 30 s, 60 s
  allows one or more lost readings before time becomes unmeasured.
* Cost of a larger G: more time counts as measured (higher coverage),
  but a switch between two far-apart readings is missed for longer. The
  largest possible error from one gap is P * G / 3600 Wh (for example
  45 W: 0.75 Wh; the Fan's 250 W maximum: 4.17 Wh).
* Cost of a smaller G: less risk of a missed switch, but more time is
  reported as unmeasured and less energy is counted.
A gap of exactly G is counted in full; only the time beyond G is
unmeasured.

Session boundaries (explicit input, never guessed)
---------------------------------------------------
PowerReading.session_id marks readings that belong to one continuous
run of a device. No interval is formed across a change of session: the
last reading before the boundary adds no energy and the time up to the
next session's first reading is unmeasured.
The engine never DETECTS a restart. A lower sequence number is not
treated as a restart: telemetry ingestion rejects lower sequence
numbers, so finding one here means the input is inconsistent and a
ValueError is raised.
The database has no session or boot column today, so stored readings
all belong to one session (session_id None). Future firmware can report
a verified boot identifier with each reading; once that is stored, the
caller passes it as session_id.

Sequence numbers
----------------
Within a session, readings ordered by time must have strictly increasing
sequence numbers (when given). Exact repeats of a reading (same session,
sequence, time, power and source) are ignored and counted; a sequence
number reused with different values is an error. Missing sequence
numbers (for example 4 followed by 7) are counted and reported. They do
not stop the hold: the time rule G alone decides what is measured.

Days (Asia/Karachi)
-------------------
daily_energy() splits every held interval at local midnight in
LOCAL_TIMEZONE, in proportion to time, so the daily totals add up to the
total for the whole period. Day lengths come from the time-zone database
(Pakistan used daylight saving time in 2008 and 2009). The tzdata
package used on Windows is installed with pandas.

Data source
-----------
Energy and measured time are also reported per data source ("esp32",
"simulated", "dataset"), taken from the reading being held. Callers must
label simulated energy as simulated: today all stored readings are
simulated, so none of the energy is measured hardware energy.
"""

import math
import numbers
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from types import MappingProxyType
from typing import Hashable, Mapping, Optional
from zoneinfo import ZoneInfo

from backend.database import APPLIANCES, SOURCES

DEFAULT_MAX_GAP_SECONDS = 60.0
# Upper limit for G: one day. Holding a reading longer than that has no
# basis for a switched appliance.
MAX_ALLOWED_GAP_SECONDS = 86_400.0

LOCAL_TIMEZONE_NAME = "Asia/Karachi"
LOCAL_TIMEZONE = ZoneInfo(LOCAL_TIMEZONE_NAME)

SECONDS_PER_HOUR = 3600.0
WH_PER_KWH = 1000.0
_MICROSECONDS = 1_000_000
_DB_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{3})?Z")


# ------------------------------------------------------------------
# Input
# ------------------------------------------------------------------

@dataclass(frozen=True)
class PowerReading:
    """One stored power reading of one appliance.

    timestamp: timezone-aware time of the reading (for stored rows:
        sensor_readings.received_at, see parse_db_timestamp).
    power_w: measured power in watts (appliance_readings.power_w).
    source: "esp32", "simulated" or "dataset".
    sequence: the device's sequence number, or None.
    session_id: verified session (boot) identifier, or None. Readings
        with different session_id values are never joined.
    """
    timestamp: datetime
    power_w: float
    source: str
    sequence: Optional[int] = None
    session_id: Optional[Hashable] = None


def parse_db_timestamp(value):
    """Parse a stored timestamp (2026-12-12T10:15:00.000Z, or without
    milliseconds) into an aware UTC datetime. Anything else is an
    error."""
    if not isinstance(value, str) or not _DB_TIMESTAMP.fullmatch(value):
        raise ValueError(f"Not a stored UTC timestamp: {value!r}")
    try:
        moment = datetime.strptime(value[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        raise ValueError(f"Not a stored UTC timestamp: {value!r}") from None
    millis = int(value[20:23]) if len(value) == 24 else 0
    return moment.replace(microsecond=millis * 1000, tzinfo=timezone.utc)


def _require_aware(name, value):
    if not isinstance(value, datetime):
        raise ValueError(f"{name} must be a datetime.")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware.")
    return value.astimezone(timezone.utc)


def _require_number(name, value, minimum=None, maximum=None,
                     minimum_exclusive=False):
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise ValueError(f"{name} must be a number.")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number.")
    if minimum is not None:
        if minimum_exclusive and value <= minimum:
            raise ValueError(f"{name} must be greater than {minimum:g}.")
        if not minimum_exclusive and value < minimum:
            raise ValueError(f"{name} cannot be less than {minimum:g}.")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} cannot be greater than {maximum:g}.")
    return value


def validate_max_gap(max_gap_seconds):
    """Return G as a float, or raise ValueError."""
    return _require_number("max_gap_seconds", max_gap_seconds,
                           minimum=0, minimum_exclusive=True,
                           maximum=MAX_ALLOWED_GAP_SECONDS)


def _validate_reading(index, reading):
    where = f"readings[{index}]"
    if not isinstance(reading, PowerReading):
        raise ValueError(f"{where} must be a PowerReading.")
    moment = _require_aware(f"{where}.timestamp", reading.timestamp)
    power = _require_number(f"{where}.power_w", reading.power_w, minimum=0)
    if reading.source not in SOURCES:
        raise ValueError(f"{where}.source must be one of {', '.join(SOURCES)}.")
    sequence = reading.sequence
    if sequence is not None and (isinstance(sequence, bool)
                                 or not isinstance(sequence, int)
                                 or sequence < 0):
        raise ValueError(f"{where}.sequence must be a whole number >= 0 or None.")
    try:
        hash(reading.session_id)
    except TypeError:
        raise ValueError(f"{where}.session_id must be hashable.") from None
    return PowerReading(moment, power, reading.source, sequence,
                        reading.session_id)


# ------------------------------------------------------------------
# Held intervals
# ------------------------------------------------------------------

@dataclass(frozen=True)
class HeldInterval:
    """A period in which one reading's power is held (counted time)."""
    start: datetime
    end: datetime
    power_w: float
    source: str


@dataclass(frozen=True)
class IntervalSet:
    """Result of build_intervals: counted periods plus data checks."""
    intervals: tuple
    max_gap_seconds: float
    reading_count: int
    session_count: int
    duplicate_readings: int
    missing_sequence_numbers: int
    capped_gaps: int
    first_reading: Optional[datetime]
    last_reading: Optional[datetime]


def _order_key(item):
    index, reading = item
    sequence = -1 if reading.sequence is None else reading.sequence
    return (reading.timestamp, sequence, index)


def build_intervals(readings, max_gap_seconds=DEFAULT_MAX_GAP_SECONDS):
    """Turn the readings of one appliance into held intervals.

    Readings may be given in any order; they are ordered by time (then
    sequence). Raises ValueError for invalid values, overlapping
    sessions, a sequence number that goes down or repeats with
    different values within a session.
    """
    gap = validate_max_gap(max_gap_seconds)
    gap_delta = timedelta(seconds=gap)
    clean = [_validate_reading(i, r) for i, r in enumerate(readings)]
    ordered = [r for _, r in sorted(enumerate(clean), key=_order_key)]

    sessions = {}          # session_id -> list of readings, in time order
    order = []             # session ids in order of first appearance
    for reading in ordered:
        if reading.session_id not in sessions:
            sessions[reading.session_id] = []
            order.append(reading.session_id)
        sessions[reading.session_id].append(reading)

    # Sessions must follow one another; overlapping runs of one device
    # cannot both be true.
    spans = sorted(((s[0].timestamp, s[-1].timestamp, key)
                    for key, s in sessions.items()),
                   key=lambda span: (span[0], span[1]))
    for (_, end, first), (start, _, second) in zip(spans, spans[1:]):
        if start < end:
            raise ValueError(
                f"Sessions {first!r} and {second!r} overlap in time.")

    intervals = []
    duplicates = missing = capped = 0
    for key in order:
        kept = []
        for reading in sessions[key]:
            previous = kept[-1] if kept else None
            if (previous is not None and reading.sequence is not None
                    and previous.sequence is not None):
                if reading.sequence == previous.sequence:
                    if reading == previous:
                        duplicates += 1
                        continue
                    raise ValueError(
                        f"Sequence {reading.sequence} appears twice with "
                        "different values.")
                if reading.sequence < previous.sequence:
                    raise ValueError(
                        f"Sequence goes down ({previous.sequence} then "
                        f"{reading.sequence}) within one session; a lower "
                        "sequence is not accepted as a restart.")
                missing += reading.sequence - previous.sequence - 1
            kept.append(reading)
        for current, following in zip(kept, kept[1:]):
            elapsed = following.timestamp - current.timestamp
            if elapsed > gap_delta:
                capped += 1
            counted = min(elapsed, gap_delta)
            if counted > timedelta(0):
                intervals.append(HeldInterval(
                    current.timestamp, current.timestamp + counted,
                    current.power_w, current.source))

    return IntervalSet(
        intervals=tuple(intervals),
        max_gap_seconds=gap,
        reading_count=len(clean),
        session_count=len(sessions),
        duplicate_readings=duplicates,
        missing_sequence_numbers=missing,
        capped_gaps=capped,
        first_reading=ordered[0].timestamp if ordered else None,
        last_reading=ordered[-1].timestamp if ordered else None,
    )


# ------------------------------------------------------------------
# Summaries
# ------------------------------------------------------------------

def _seconds(delta):
    return (delta // timedelta(microseconds=1)) / _MICROSECONDS


@dataclass(frozen=True)
class EnergySummary:
    """Energy of one appliance over [period_start, period_end)."""
    period_start: Optional[datetime]
    period_end: Optional[datetime]
    energy_wh: float
    energy_kwh: float
    period_seconds: float
    measured_seconds: float
    unmeasured_seconds: float
    coverage_percent: Optional[float]
    average_power_w: Optional[float]
    energy_wh_by_source: Mapping = field(default_factory=dict)
    measured_seconds_by_source: Mapping = field(default_factory=dict)


def _summarize(intervals, start, end):
    energy = 0.0
    measured = timedelta(0)
    energy_by_source = {}
    seconds_by_source = {}
    for interval in intervals:
        lo = max(interval.start, start)
        hi = min(interval.end, end)
        if hi <= lo:
            continue
        span = hi - lo
        seconds = _seconds(span)
        wh = interval.power_w * seconds / SECONDS_PER_HOUR
        measured += span
        energy += wh
        energy_by_source[interval.source] = (
            energy_by_source.get(interval.source, 0.0) + wh)
        seconds_by_source[interval.source] = (
            seconds_by_source.get(interval.source, 0.0) + seconds)
    period = _seconds(end - start)
    measured_seconds = _seconds(measured)
    return EnergySummary(
        period_start=start,
        period_end=end,
        energy_wh=energy,
        energy_kwh=energy / WH_PER_KWH,
        period_seconds=period,
        measured_seconds=measured_seconds,
        unmeasured_seconds=_seconds((end - start) - measured),
        coverage_percent=(100.0 * measured_seconds / period
                          if period > 0 else None),
        average_power_w=(energy * SECONDS_PER_HOUR / measured_seconds
                         if measured_seconds > 0 else None),
        energy_wh_by_source=MappingProxyType(dict(sorted(
            energy_by_source.items()))),
        measured_seconds_by_source=MappingProxyType(dict(sorted(
            seconds_by_source.items()))),
    )


def _period(interval_set, start, end):
    if (start is None) != (end is None):
        raise ValueError("Give both start and end, or neither.")
    if start is None:
        return interval_set.first_reading, interval_set.last_reading
    start = _require_aware("start", start)
    end = _require_aware("end", end)
    if end <= start:
        raise ValueError("end must be later than start.")
    return start, end


def summarize_energy(interval_set, start=None, end=None):
    """Energy of one appliance over [start, end).

    Without start and end the period runs from the first to the last
    reading. A reading before start still counts for the part of its
    held interval that falls inside the period, so callers should also
    supply the last reading before start. Time in the period that no
    held interval covers is unmeasured.
    """
    if not isinstance(interval_set, IntervalSet):
        raise ValueError("interval_set must come from build_intervals().")
    start, end = _period(interval_set, start, end)
    if start is None:
        return EnergySummary(None, None, 0.0, 0.0, 0.0, 0.0, 0.0,
                             None, None)
    return _summarize(interval_set.intervals, start, end)


def calculate_energy(readings, start=None, end=None,
                     max_gap_seconds=DEFAULT_MAX_GAP_SECONDS):
    """build_intervals() followed by summarize_energy()."""
    return summarize_energy(build_intervals(readings, max_gap_seconds),
                            start, end)


# ------------------------------------------------------------------
# Days in local time
# ------------------------------------------------------------------

def local_day_bounds(day, zone=LOCAL_TIMEZONE):
    """UTC start and end of a local calendar day. If local midnight does
    not exist (clocks moved forward at 00:00) the day starts at the
    first local time of that date."""
    start = datetime.combine(day, time(0), tzinfo=zone).astimezone(timezone.utc)
    end = datetime.combine(day + timedelta(days=1), time(0),
                           tzinfo=zone).astimezone(timezone.utc)
    return start, end


@dataclass(frozen=True)
class DailyEnergy:
    day: date
    summary: EnergySummary


def daily_energy(interval_set, start, end, zone=LOCAL_TIMEZONE):
    """Split [start, end) at local midnight and summarize each day.

    Every held interval that crosses midnight is divided in proportion
    to time, so the days add up to summarize_energy(start, end). The
    first and last day are cut to [start, end)."""
    if not isinstance(interval_set, IntervalSet):
        raise ValueError("interval_set must come from build_intervals().")
    if start is None or end is None:
        raise ValueError("daily_energy needs start and end.")
    start, end = _period(interval_set, start, end)
    if not isinstance(zone, ZoneInfo):
        raise ValueError("zone must be a zoneinfo.ZoneInfo.")
    days = []
    day = start.astimezone(zone).date()
    while True:
        day_start, day_end = local_day_bounds(day, zone)
        lo, hi = max(day_start, start), min(day_end, end)
        if lo >= end:
            break
        if hi > lo:
            days.append(DailyEnergy(day, _summarize(
                interval_set.intervals, lo, hi)))
        day += timedelta(days=1)
    return days


# ------------------------------------------------------------------
# Fan + LED
# ------------------------------------------------------------------

@dataclass(frozen=True)
class CombinedEnergy:
    """Total of separately calculated appliance summaries."""
    energy_wh: float
    energy_kwh: float
    energy_wh_by_source: Mapping
    appliances: Mapping
    lowest_coverage_percent: Optional[float]


def combine_energy(summaries):
    """Add appliance summaries that cover the same period.

    summaries maps an appliance name ("Fan", "LED") to its
    EnergySummary. Each appliance is calculated on its own first; this
    only adds the results. Coverage is not averaged: the lowest
    appliance coverage is reported, because the total is only as
    complete as its least covered part."""
    if not summaries:
        raise ValueError("summaries must not be empty.")
    periods = set()
    for name, summary in summaries.items():
        if name not in APPLIANCES:
            raise ValueError(f"Unknown appliance: {name!r}.")
        if not isinstance(summary, EnergySummary):
            raise ValueError(f"{name} must be an EnergySummary.")
        periods.add((summary.period_start, summary.period_end))
    if len(periods) != 1:
        raise ValueError("All summaries must cover the same period.")
    energy = sum(s.energy_wh for s in summaries.values())
    by_source = {}
    for summary in summaries.values():
        for source, wh in summary.energy_wh_by_source.items():
            by_source[source] = by_source.get(source, 0.0) + wh
    coverages = [s.coverage_percent for s in summaries.values()
                 if s.coverage_percent is not None]
    return CombinedEnergy(
        energy_wh=energy,
        energy_kwh=energy / WH_PER_KWH,
        energy_wh_by_source=MappingProxyType(dict(sorted(by_source.items()))),
        appliances=MappingProxyType(dict(summaries)),
        lowest_coverage_percent=min(coverages) if coverages else None,
    )
