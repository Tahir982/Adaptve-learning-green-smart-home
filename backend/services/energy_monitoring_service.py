"""Read-only appliance energy summary and history (Task 15C).

Energy comes only from backend/services/energy_calculation.py (Task 15B):
this module reads stored readings, turns them into PowerReading objects
and calls build_intervals, summarize_energy, daily_energy and
combine_energy. It contains no energy formula of its own and does not
use the UCI whole-house forecasting model.

Readings used for a period [start, end)
---------------------------------------
* Every reading of the device from start - G to end (G = the engine's
  DEFAULT_MAX_GAP_SECONDS, 60 s). A reading up to G before start is
  still held at start; an earlier one cannot reach it.
* Per appliance, the first reading at or after end. It is not counted
  in the period; it only tells the engine that the last reading before
  end was followed by another, so that reading is held up to end (at
  most G). Without it the last reading of the period would wrongly be
  treated as the final reading.
* The latest reading before end (per appliance), for current power.
Stored readings have no session information, so all readings of a
device form one session (session_id None).

Bounds: the caller limits the period (31 days); here, at most
MAX_READINGS sensor readings may fall in [start - G, end). The count
uses the (device_id, received_at) index only.

All SQL is fixed text with named parameters, run on a read-only
connection (connect_readonly) in one read transaction, so every query of
a request sees the same committed data.
"""

import bisect
import dataclasses
import logging
import sqlite3
from datetime import datetime, timedelta, timezone

from backend.database import connect_readonly, utc_timestamp
from backend.services.energy_calculation import (
    DEFAULT_MAX_GAP_SECONDS, LOCAL_TIMEZONE, PowerReading, build_intervals,
    combine_energy, daily_energy, local_day_bounds, parse_db_timestamp,
    summarize_energy)
from backend.services.history_service import (
    DEVICE_EXISTS_SQL, DeviceNotFound, HistoryError, HistoryUnavailable,
    STATE_LABELS)

logger = logging.getLogger(__name__)

APPLIANCE_NAMES = ("Fan", "LED")
MAX_READINGS = 100_000
GAP = timedelta(seconds=DEFAULT_MAX_GAP_SECONDS)
BUCKET_STEPS = {"15m": timedelta(minutes=15), "1h": timedelta(hours=1)}
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class EnergyDataInconsistent(HistoryError):
    """Stored readings break the sequence rules (for example the server
    clock moved backwards); energy cannot be calculated safely."""
    status_code = 500
    detail = "Stored readings are inconsistent; energy cannot be calculated."


class TooManyReadings(Exception):
    """The period holds more readings than one request may process."""

    def __init__(self, count):
        super().__init__(count)
        self.count = count


# ------------------------------------------------------------------
# SQL (fixed text; parameters only)
# ------------------------------------------------------------------

READING_COUNT_SQL = """
    SELECT COUNT(*) FROM sensor_readings r
    WHERE r.device_id = :device_id
      AND r.received_at >= :low AND r.received_at < :high
"""

# CROSS JOIN keeps sensor_readings as the outer table, so SQLite uses
# the (device_id, received_at) index; the appliance rows are found by
# their unique (sensor_reading_id, appliance_name) key.
READINGS_SQL = """
    SELECT a.appliance_name, r.received_at, r.sequence, r.source,
           a.power_w
    FROM sensor_readings r
    CROSS JOIN appliance_readings a ON a.sensor_reading_id = r.id
    WHERE r.device_id = :device_id
      AND r.received_at >= :low AND r.received_at < :high
    ORDER BY r.received_at ASC, r.id ASC
"""

NEXT_READING_SQL = """
    SELECT r.received_at, r.sequence, r.source, a.power_w
    FROM sensor_readings r
    CROSS JOIN appliance_readings a
        ON a.sensor_reading_id = r.id AND a.appliance_name = :appliance
    WHERE r.device_id = :device_id AND r.received_at >= :high
    ORDER BY r.received_at ASC, r.id ASC
    LIMIT 1
"""

LATEST_READING_SQL = """
    SELECT r.received_at, r.source, a.state, a.power_w
    FROM sensor_readings r
    CROSS JOIN appliance_readings a
        ON a.sensor_reading_id = r.id AND a.appliance_name = :appliance
    WHERE r.device_id = :device_id AND r.received_at < :high
    ORDER BY r.received_at DESC, r.id DESC
    LIMIT 1
"""

ALL_SQL = (DEVICE_EXISTS_SQL, READING_COUNT_SQL, READINGS_SQL,
           NEXT_READING_SQL, LATEST_READING_SQL)


# ------------------------------------------------------------------
# Reading the database
# ------------------------------------------------------------------

def _reading(row):
    return PowerReading(parse_db_timestamp(row["received_at"]),
                        row["power_w"], row["source"], row["sequence"])


def _read(db_path, device_id, work):
    """Run work(conn) in one read transaction after checking that the
    device exists. Database problems become HTTP 503."""
    try:
        with connect_readonly(db_path) as conn:
            conn.execute("BEGIN")
            if conn.execute(DEVICE_EXISTS_SQL,
                            {"device_id": device_id}).fetchone() is None:
                raise DeviceNotFound()
            result = work(conn)
            conn.execute("COMMIT")
    except sqlite3.OperationalError as error:
        # Missing file, locked past the timeout, or not initialized.
        logger.error("Energy database unavailable: %s: %s",
                     type(error).__name__, error)
        raise HistoryUnavailable() from None
    return result


def _load(db_path, device_id, start, end, latest=False):
    """Return {appliance: data} for [start, end). data holds the
    readings for the engine, the sources and count of readings inside
    the period and (latest=True) the latest reading before end."""
    params = {"device_id": device_id,
              "low": utc_timestamp(start - GAP),
              "high": utc_timestamp(end)}
    start_text = utc_timestamp(start)

    def work(conn):
        count = conn.execute(READING_COUNT_SQL, params).fetchone()[0]
        if count > MAX_READINGS:
            raise TooManyReadings(count)
        data = {name: {"readings": [], "sources": set(),
                       "in_period": 0, "latest": None}
                for name in APPLIANCE_NAMES}
        for row in conn.execute(READINGS_SQL, params):
            item = data[row["appliance_name"]]
            item["readings"].append(_reading(row))
            if row["received_at"] >= start_text:
                item["in_period"] += 1
                item["sources"].add(row["source"])
        for name in APPLIANCE_NAMES:
            lookup = {**params, "appliance": name}
            following = conn.execute(NEXT_READING_SQL,
                                     lookup).fetchone()
            if following is not None:
                data[name]["readings"].append(_reading(following))
            if latest:
                data[name]["latest"] = conn.execute(
                    LATEST_READING_SQL, lookup).fetchone()
        return data

    return _read(db_path, device_id, work)


def _intervals(readings):
    try:
        return build_intervals(readings)
    except ValueError as error:
        # The engine rejects readings whose sequence goes down as time
        # goes up; it never guesses a restart. Logged without values.
        logger.error("Energy calculation refused stored readings: %s",
                     type(error).__name__)
        raise EnergyDataInconsistent() from None


def _overlapping(interval_set, low, high):
    """The same IntervalSet limited to the held intervals that overlap
    [low, high), so that each bucket does not scan every interval.
    build_intervals returns the intervals in time order without overlap
    (sessions follow one another), so starts and ends are both sorted.
    summarize_energy still cuts them to [low, high)."""
    intervals = interval_set.intervals
    first = bisect.bisect_right(intervals, low, key=lambda i: i.end)
    last = bisect.bisect_left(intervals, high, key=lambda i: i.start)
    return dataclasses.replace(interval_set, intervals=intervals[first:last])


# ------------------------------------------------------------------
# Response pieces (values copied from the engine's results)
# ------------------------------------------------------------------

def _energy(summary):
    return {
        "energy_wh": summary.energy_wh,
        "energy_kwh": summary.energy_kwh,
        "average_power_w": summary.average_power_w,
        "measured_seconds": summary.measured_seconds,
        "unmeasured_seconds": summary.unmeasured_seconds,
        "coverage_percent": summary.coverage_percent,
        "energy_wh_by_source": dict(summary.energy_wh_by_source),
    }


def _combined(combined):
    return {
        "energy_wh": combined.energy_wh,
        "energy_kwh": combined.energy_kwh,
        "energy_wh_by_source": dict(combined.energy_wh_by_source),
        "lowest_coverage_percent": combined.lowest_coverage_percent,
    }


def source_label(sources):
    """One source name, "mixed", or None when there are no readings."""
    sources = sorted(sources)
    if not sources:
        return None
    return sources[0] if len(sources) == 1 else "mixed"


def _latest(row, end):
    if row is None:
        return None, None
    received = parse_db_timestamp(row["received_at"])
    age = end - received
    latest = {
        "received_at": row["received_at"],
        "state": STATE_LABELS[row["state"]],
        "power_w": row["power_w"],
        "source": row["source"],
        "age_seconds": age.total_seconds(),
    }
    # Current power is the power the engine would still be holding at
    # end: the latest reading, if it is at most G old. Older readings
    # say nothing about the present.
    current = row["power_w"] if age <= GAP else None
    return latest, current


# ------------------------------------------------------------------
# Summary
# ------------------------------------------------------------------

def energy_summary(db_path, device_id, start, end):
    """Energy of Fan, LED and both over [start, end) (aware datetimes)."""
    data = _load(db_path, device_id, start, end, latest=True)
    appliances, summaries, sources = {}, {}, set()
    for name in APPLIANCE_NAMES:
        item = data[name]
        intervals = _intervals(item["readings"])
        summary = summarize_energy(intervals, start, end)
        summaries[name] = summary
        names = item["sources"] | set(summary.energy_wh_by_source)
        sources |= names
        latest, current = _latest(item["latest"], end)
        appliances[name] = {
            **_energy(summary),
            "readings_in_period": item["in_period"],
            "capped_gaps": intervals.capped_gaps,
            "duplicate_readings": intervals.duplicate_readings,
            "missing_sequence_numbers": intervals.missing_sequence_numbers,
            "sources": sorted(names),
            "source_label": source_label(names),
            "current_power_w": current,
            "latest_reading": latest,
        }
    return {
        "max_gap_seconds": DEFAULT_MAX_GAP_SECONDS,
        "sources": sorted(sources),
        "source_label": source_label(sources),
        "appliances": appliances,
        "combined": _combined(combine_energy(summaries)),
    }


# ------------------------------------------------------------------
# History buckets
# ------------------------------------------------------------------

def bucket_bounds(bucket, start, end):
    """Every bucket that overlaps [start, end), oldest first, as
    (bucket_start, bucket_end, local_date or None). 15m and 1h are
    aligned to UTC (multiples of the bucket since 1970-01-01T00:00Z);
    1d is an Asia/Karachi calendar day (from local_day_bounds)."""
    bounds = []
    if bucket == "1d":
        day = start.astimezone(LOCAL_TIMEZONE).date()
        while True:
            day_start, day_end = local_day_bounds(day)
            if day_start >= end:
                break
            bounds.append((day_start, day_end, day))
            day += timedelta(days=1)
        return bounds
    step = BUCKET_STEPS[bucket]
    moment = start - (start - _EPOCH) % step
    while moment < end:
        bounds.append((moment, moment + step, None))
        moment += step
    return bounds


def energy_history(db_path, device_id, bucket, start, end, limit, offset,
                   appliance_name=None):
    """Bucketed energy, newest bucket first. Returns (items, total).

    total counts every bucket that overlaps [start, end); only the
    requested page is calculated and only its readings are read. The
    first and last bucket are cut to the period (is_partial)."""
    every = bucket_bounds(bucket, start, end)
    total = len(every)
    page = list(reversed(every))[offset:offset + limit]
    if not page:
        # Still checks that the database works and the device exists
        _read(db_path, device_id, lambda conn: None)
        return [], total
    page_start = max(start, page[-1][0])
    page_end = min(end, page[0][1])
    data = _load(db_path, device_id, page_start, page_end)
    names = [appliance_name] if appliance_name else list(APPLIANCE_NAMES)
    intervals = {name: _intervals(data[name]["readings"]) for name in names}
    days = {}
    if bucket == "1d":
        for name in names:
            for result in daily_energy(intervals[name], page_start,
                                       page_end):
                days[(name, result.day)] = result.summary
    items = []
    for bucket_start, bucket_end, day in page:
        low, high = max(start, bucket_start), min(end, bucket_end)
        summaries = {
            name: (days[(name, day)] if day is not None
                   else summarize_energy(
                       _overlapping(intervals[name], low, high), low, high))
            for name in names
        }
        items.append({
            "bucket_start": utc_timestamp(bucket_start),
            "bucket_end": utc_timestamp(bucket_end),
            "local_date": day.isoformat() if day is not None else None,
            "period_start": utc_timestamp(low),
            "period_end": utc_timestamp(high),
            "is_partial": (low, high) != (bucket_start, bucket_end),
            "appliances": {name: _energy(s) for name, s in summaries.items()},
            "combined": (None if appliance_name
                         else _combined(combine_energy(summaries))),
        })
    return items, total
