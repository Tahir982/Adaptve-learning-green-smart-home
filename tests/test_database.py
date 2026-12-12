"""Tests for the SQLite database foundation (Task 10).

Every test uses its own temporary database (pytest's tmp_path), never
the development database. The rows inserted here are test fixtures in
throw-away files, not sample data.
"""

import dataclasses
import logging
import math
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import database as db
from backend import main
from backend.config import PROJECT_ROOT, ConfigError, load_settings
from backend.logging_config import APP_LOGGER_NAME

TS = "2026-12-12T10:00:00Z"
TS_LATER = "2026-12-12T10:10:00.000Z"


# ------------------------------------------------------------------
# Fixtures and helpers
# ------------------------------------------------------------------

@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "nested" / "folder" / "test.db"
    db.initialize_database(path)
    return path


@pytest.fixture
def conn(db_path):
    with db.connect(db_path) as connection:
        yield connection


def add_device(conn, device_id="esp32-room-01", device_type="esp32"):
    conn.execute(
        "INSERT INTO devices (device_id, name, device_type) VALUES (?, ?, ?)",
        (device_id, "Test device", device_type),
    )
    return device_id


def add_reading(conn, device_id="esp32-room-01", **values):
    row = dict(device_id=device_id, source="simulated")
    row.update(values)
    columns = ", ".join(row)  # column names come from this test file
    marks = ", ".join("?" for _ in row)
    cursor = conn.execute(
        f"INSERT INTO sensor_readings ({columns}) VALUES ({marks})",
        tuple(row.values()),
    )
    return cursor.lastrowid


def add_appliance(conn, reading_id, appliance="Fan", state=1, power=45.0):
    cursor = conn.execute(
        "INSERT INTO appliance_readings "
        "(sensor_reading_id, appliance_name, state, power_w) "
        "VALUES (?, ?, ?, ?)",
        (reading_id, appliance, state, power),
    )
    return cursor.lastrowid


@pytest.fixture
def reading(conn):
    add_device(conn)
    return add_reading(conn)


def rejected(conn, sql, params):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql, params)


# ------------------------------------------------------------------
# Configuration
# ------------------------------------------------------------------

def test_default_db_path_is_in_project_data_folder():
    assert load_settings({}).db_path == (
        PROJECT_ROOT / "data" / "smart_home.db"
    ).resolve()


def test_relative_db_path_is_resolved_from_project_root(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)  # a different working directory
    settings = load_settings({"SMART_HOME_DB_PATH": "runtime/app.db"})
    assert settings.db_path == (PROJECT_ROOT / "runtime" / "app.db").resolve()


def test_absolute_db_path_is_supported(tmp_path):
    target = tmp_path / "elsewhere" / "smart.db"
    assert load_settings(
        {"SMART_HOME_DB_PATH": str(target)}
    ).db_path == target.resolve()


@pytest.mark.parametrize(
    "value, message",
    [
        (":memory:", "in-memory"),
        ("file:smart.db?mode=ro", "URIs"),
        ("data/", "file name"),
        ("data\\", "file name"),
        ("..", "file name"),
    ],
)
def test_invalid_db_path_is_rejected(value, message):
    with pytest.raises(ConfigError, match=message):
        load_settings({"SMART_HOME_DB_PATH": value})


def test_db_path_pointing_to_a_folder_is_rejected(tmp_path):
    with pytest.raises(ConfigError, match="existing folder"):
        load_settings({"SMART_HOME_DB_PATH": str(tmp_path)})


def test_loading_settings_creates_nothing(tmp_path):
    target = tmp_path / "new" / "smart.db"
    load_settings({"SMART_HOME_DB_PATH": str(target)})
    assert not target.parent.exists()


def test_tests_never_use_the_development_database():
    development_db = (PROJECT_ROOT / "data" / "smart_home.db").resolve()
    assert main.settings.db_path != development_db


# ------------------------------------------------------------------
# 1-5. Initialization, folders, tables, schema version, repeats
# ------------------------------------------------------------------

def test_initialization_creates_database(tmp_path):
    path = tmp_path / "smart.db"
    assert db.initialize_database(path) == db.SCHEMA_VERSION == 1
    assert path.is_file()


def test_parent_folders_are_created(tmp_path):
    path = tmp_path / "a" / "b" / "c" / "smart.db"
    assert not path.parent.exists()
    db.initialize_database(path)
    assert path.is_file()


def test_all_nine_tables_exist(conn):
    assert sorted(db.table_names(conn)) == sorted(db.TABLES)
    assert len(db.TABLES) == 9


def test_all_tables_are_strict(conn):
    rows = conn.execute("PRAGMA table_list").fetchall()
    strict = {row["name"]: row["strict"] for row in rows
              if row["name"] in db.TABLES}
    assert strict == {name: 1 for name in db.TABLES}


def test_schema_version_is_recorded(conn):
    rows = conn.execute("SELECT version, applied_at FROM schema_version")
    rows = rows.fetchall()
    assert [row["version"] for row in rows] == [1]
    datetime.strptime(rows[0]["applied_at"], "%Y-%m-%dT%H:%M:%S.%fZ")
    assert db.schema_version(conn) == 1


def test_repeated_initialization_is_safe_and_keeps_data(db_path):
    with db.connect(db_path) as conn:
        add_device(conn)

    for _ in range(3):
        assert db.initialize_database(db_path) == 1

    with db.connect(db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM schema_version"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT device_id FROM devices"
        ).fetchone()["device_id"] == "esp32-room-01"


def test_newer_schema_version_is_refused(db_path):
    with db.connect(db_path) as conn:
        conn.execute("INSERT INTO schema_version (version) VALUES (99)")
    with pytest.raises(db.DatabaseError, match="newer"):
        db.initialize_database(db_path)


def test_new_database_has_no_records(conn):
    for table in db.TABLES:
        if table == "schema_version":
            continue
        count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        assert count == 0, table


def test_initialization_failure_raises_and_changes_nothing(tmp_path):
    path = tmp_path / "not_a_database.db"
    path.write_bytes(b"this is not an SQLite file" * 100)
    with pytest.raises(sqlite3.DatabaseError):
        db.initialize_database(path)
    assert path.read_bytes() == b"this is not an SQLite file" * 100


# ------------------------------------------------------------------
# 6-7. Foreign keys
# ------------------------------------------------------------------

def test_foreign_keys_are_enabled_on_every_connection(db_path):
    for _ in range(2):
        with db.connect(db_path) as conn:
            assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_foreign_keys_restrict_delete_and_update(conn):
    expected = {
        "sensor_readings": "devices",
        "occupancy_predictions": "sensor_readings",
        "appliance_readings": "sensor_readings",
        "anomaly_events": "appliance_readings",
        "energy_readings": "devices",
        "energy_forecasts": "devices",
        "system_events": "devices",
    }
    for table, parent in expected.items():
        keys = conn.execute(f"PRAGMA foreign_key_list({table})").fetchall()
        assert [k["table"] for k in keys] == [parent], table
        assert keys[0]["on_delete"] == "RESTRICT"
        assert keys[0]["on_update"] == "RESTRICT"


def test_unknown_parent_rows_are_rejected(conn, reading):
    rejected(conn, "INSERT INTO sensor_readings (device_id, source) "
                   "VALUES (?, ?)", ("no-such-device", "simulated"))
    rejected(conn, "INSERT INTO appliance_readings "
                   "(sensor_reading_id, appliance_name, state, power_w) "
                   "VALUES (?, ?, ?, ?)", (9999, "Fan", 1, 45.0))
    rejected(conn, "INSERT INTO occupancy_predictions (sensor_reading_id, "
                   "predicted_status, occupancy_probability, threshold, "
                   "model_name) VALUES (?, ?, ?, ?, ?)",
             (9999, "Occupied", 0.9, 0.6, "rf"))
    rejected(conn, "INSERT INTO anomaly_events (appliance_reading_id, "
                   "anomaly_score, threshold, severity) VALUES (?, ?, ?, ?)",
             (9999, 0.2, 0.14, "warning"))
    rejected(conn, "INSERT INTO energy_forecasts (device_id, "
                   "predicted_energy_wh, horizon_minutes, model_name) "
                   "VALUES (?, ?, ?, ?)", ("no-such-device", 50.0, 10, "m"))
    rejected(conn, "INSERT INTO system_events (device_id, event_type, "
                   "severity) VALUES (?, ?, ?)",
             ("no-such-device", "offline", "warning"))


def test_history_is_not_deleted_with_its_parent(conn, reading):
    appliance_id = add_appliance(conn, reading)
    conn.execute(
        "INSERT INTO anomaly_events (appliance_reading_id, anomaly_score, "
        "threshold, severity) VALUES (?, ?, ?, ?)",
        (appliance_id, 0.2, 0.1439, "warning"),
    )
    rejected(conn, "DELETE FROM devices WHERE device_id = ?",
             ("esp32-room-01",))
    rejected(conn, "DELETE FROM sensor_readings WHERE id = ?", (reading,))
    rejected(conn, "DELETE FROM appliance_readings WHERE id = ?",
             (appliance_id,))
    rejected(conn, "UPDATE devices SET device_id = ? WHERE device_id = ?",
             ("renamed", "esp32-room-01"))
    # Everything is still there
    for table in ("devices", "sensor_readings", "appliance_readings",
                  "anomaly_events"):
        assert conn.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0] == 1


def test_optional_device_reference_may_be_null(conn):
    conn.execute(
        "INSERT INTO system_events (event_type, severity) VALUES (?, ?)",
        ("backend_started", "info"),
    )
    conn.execute(
        "INSERT INTO energy_forecasts (predicted_energy_wh, "
        "horizon_minutes, model_name) VALUES (?, ?, ?)",
        (55.25, 10, "HistGradientBoostingRegressor"),
    )


# ------------------------------------------------------------------
# 8-9. Uniqueness
# ------------------------------------------------------------------

def test_device_ids_are_unique(conn):
    add_device(conn)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        add_device(conn)


@pytest.mark.parametrize("device_id", ["", "   ", "x" * 65])
def test_blank_or_long_device_ids_are_rejected(conn, device_id):
    with pytest.raises(sqlite3.IntegrityError):
        add_device(conn, device_id)


@pytest.mark.parametrize("name, device_type, status", [
    ("Device", "laptop", "unknown"),
    ("Device", "esp32", "broken"),
    (" ", "esp32", "unknown"),
])
def test_device_fields_are_restricted(conn, name, device_type, status):
    rejected(conn, "INSERT INTO devices (device_id, name, device_type, "
                   "status) VALUES (?, ?, ?, ?)",
             ("d1", name, device_type, status))


def test_device_defaults(conn):
    add_device(conn, "sim-01", "simulator")
    row = conn.execute("SELECT * FROM devices").fetchone()
    assert row["status"] == "unknown"
    assert row["last_seen_at"] is None
    datetime.strptime(row["created_at"], "%Y-%m-%dT%H:%M:%S.%fZ")


def test_device_and_sequence_are_unique_together(conn):
    add_device(conn, "dev-a")
    add_device(conn, "dev-b")
    add_reading(conn, "dev-a", sequence=1)
    add_reading(conn, "dev-b", sequence=1)          # other device: allowed
    add_reading(conn, "dev-a", sequence=None)       # no sequence: allowed
    add_reading(conn, "dev-a", sequence=None)       # ... more than once
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        add_reading(conn, "dev-a", sequence=1)


def test_negative_sequence_is_rejected(conn):
    add_device(conn)
    add_reading(conn, sequence=0)
    with pytest.raises(sqlite3.IntegrityError):
        add_reading(conn, sequence=-1)


def test_one_reading_per_appliance_per_message(conn, reading):
    add_appliance(conn, reading, "Fan")
    add_appliance(conn, reading, "LED")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        add_appliance(conn, reading, "Fan")


def test_energy_interval_is_unique_per_device_and_appliance(conn):
    add_device(conn)
    sql = ("INSERT INTO energy_readings (device_id, appliance_name, "
           "energy_wh, interval_start, interval_end, source) "
           "VALUES (?, ?, ?, ?, ?, ?)")
    conn.execute(sql, ("esp32-room-01", "Fan", 7.5, TS, TS_LATER, "simulated"))
    conn.execute(sql, ("esp32-room-01", "LED", 1.5, TS, TS_LATER, "simulated"))
    conn.execute(sql, ("esp32-room-01", None, 9.0, TS, TS_LATER, "simulated"))
    for appliance in ("Fan", None):
        rejected(conn, sql, ("esp32-room-01", appliance, 1.0, TS, TS_LATER,
                             "simulated"))


# Energy uniqueness with a nullable appliance_name (Task 10.1).
# A plain UNIQUE(device_id, appliance_name, ...) would let SQLite store
# any number of NULL (whole-device) rows for the same interval, because
# NULLs never compare equal. The schema instead uses a unique expression
# index on ifnull(appliance_name, ''), so NULL counts as one value.

ENERGY_SQL = (
    "INSERT INTO energy_readings (device_id, appliance_name, energy_wh, "
    "interval_start, interval_end, source) VALUES (?, ?, ?, ?, ?, ?)"
)
NEXT_START = "2026-12-12T10:10:00Z"
NEXT_END = "2026-12-12T10:20:00Z"


def energy_row(device="esp32-room-01", appliance=None, start=TS,
               end=TS_LATER, energy=1.0):
    return (device, appliance, energy, start, end, "simulated")


def energy_count(conn):
    return conn.execute("SELECT COUNT(*) FROM energy_readings").fetchone()[0]


def test_duplicate_whole_device_energy_reading_is_rejected(conn):
    add_device(conn)
    conn.execute(ENERGY_SQL, energy_row(appliance=None))
    with pytest.raises(sqlite3.IntegrityError,
                       match="ux_energy_readings_device_appliance_interval"):
        conn.execute(ENERGY_SQL, energy_row(appliance=None, energy=2.0))
    assert energy_count(conn) == 1


def test_duplicate_fan_energy_reading_is_rejected(conn):
    add_device(conn)
    conn.execute(ENERGY_SQL, energy_row(appliance="Fan"))
    with pytest.raises(sqlite3.IntegrityError,
                       match="ux_energy_readings_device_appliance_interval"):
        conn.execute(ENERGY_SQL, energy_row(appliance="Fan", energy=2.0))
    assert energy_count(conn) == 1


def test_fan_led_and_whole_device_readings_can_coexist(conn):
    add_device(conn)
    for appliance in ("Fan", "LED", None):
        conn.execute(ENERGY_SQL, energy_row(appliance=appliance))
    assert energy_count(conn) == 3


@pytest.mark.parametrize("appliance", [None, "Fan"])
def test_different_intervals_can_coexist(conn, appliance):
    add_device(conn)
    conn.execute(ENERGY_SQL, energy_row(appliance=appliance))
    conn.execute(ENERGY_SQL, energy_row(appliance=appliance,
                                        start=NEXT_START, end=NEXT_END))
    assert energy_count(conn) == 2


@pytest.mark.parametrize("appliance", [None, "Fan", "LED"])
def test_different_devices_can_share_an_interval(conn, appliance):
    add_device(conn, "dev-a")
    add_device(conn, "dev-b", "simulator")
    conn.execute(ENERGY_SQL, energy_row(device="dev-a", appliance=appliance))
    conn.execute(ENERGY_SQL, energy_row(device="dev-b", appliance=appliance))
    assert energy_count(conn) == 2


@pytest.mark.parametrize("appliance", [None, "Fan"])
def test_same_start_with_different_end_is_rejected(conn, appliance):
    # The key is the interval start: a second row starting at the same
    # time (e.g. a 10- and a 60-minute total) would double-count energy.
    add_device(conn)
    conn.execute(ENERGY_SQL, energy_row(appliance=appliance))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(ENERGY_SQL, energy_row(
            appliance=appliance, end="2026-12-12T11:00:00Z"))


def test_null_placeholder_cannot_collide_with_a_real_name(conn):
    # ifnull() maps NULL to '', which can never be a stored appliance
    # name because of the Fan/LED CHECK constraint.
    add_device(conn)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        conn.execute(ENERGY_SQL, energy_row(appliance=""))


def test_energy_uniqueness_index_handles_null(conn):
    row = conn.execute(
        "SELECT sql FROM sqlite_schema WHERE name = ?",
        ("ux_energy_readings_device_appliance_interval",),
    ).fetchone()
    sql = " ".join(row["sql"].split())
    assert sql.startswith("CREATE UNIQUE INDEX")
    assert "ifnull(appliance_name, '')" in sql
    # No schema change was needed: still version 1
    assert db.schema_version(conn) == 1


# ------------------------------------------------------------------
# 10-11. Appliance names and states
# ------------------------------------------------------------------

@pytest.mark.parametrize("name", ["Fan", "LED"])
def test_valid_appliance_names(conn, reading, name):
    add_appliance(conn, reading, name)


@pytest.mark.parametrize("name", ["fan", "led", "Heater", "", None])
def test_invalid_appliance_names(conn, reading, name):
    with pytest.raises(sqlite3.IntegrityError):
        add_appliance(conn, reading, name)


def test_energy_appliance_name_is_optional_but_restricted(conn):
    add_device(conn)
    sql = ("INSERT INTO energy_readings (device_id, appliance_name, "
           "energy_wh, interval_start, interval_end, source) "
           "VALUES (?, ?, ?, ?, ?, ?)")
    conn.execute(sql, ("esp32-room-01", None, 1.0, TS, TS_LATER, "simulated"))
    rejected(conn, sql, ("esp32-room-01", "Heater", 1.0, TS, TS_LATER,
                         "simulated"))


@pytest.mark.parametrize("state", [0, 1])
def test_valid_states(conn, reading, state):
    add_appliance(conn, reading, state=state)


@pytest.mark.parametrize("state", [2, -1, None, "on"])
def test_invalid_states(conn, reading, state):
    with pytest.raises(sqlite3.IntegrityError):
        add_appliance(conn, reading, state=state)


def test_fractional_state_is_rejected(conn, reading):
    # STRICT tables refuse a REAL in an INTEGER column
    with pytest.raises(sqlite3.Error):
        add_appliance(conn, reading, state=0.5)


def test_zero_power_does_not_imply_off(conn, reading):
    # ON with 0 W (e.g. a measurement fault) and OFF with standby power
    # are both stored as measured; the schema does not link them.
    add_appliance(conn, reading, "Fan", state=1, power=0.0)
    add_appliance(conn, reading, "LED", state=0, power=0.4)


# ------------------------------------------------------------------
# 12-14. Energy, intervals, probabilities, thresholds
# ------------------------------------------------------------------

def test_negative_values_are_rejected(conn, reading):
    with pytest.raises(sqlite3.IntegrityError):
        add_appliance(conn, reading, power=-0.1)
    rejected(conn, "INSERT INTO energy_readings (device_id, energy_wh, "
                   "interval_start, interval_end, source) "
                   "VALUES (?, ?, ?, ?, ?)",
             ("esp32-room-01", -1.0, TS, TS_LATER, "simulated"))
    rejected(conn, "INSERT INTO energy_forecasts (predicted_energy_wh, "
                   "horizon_minutes, model_name) VALUES (?, ?, ?)",
             (-0.01, 10, "m"))


@pytest.mark.parametrize("horizon", [0, -10])
def test_forecast_horizon_must_be_positive(conn, horizon):
    rejected(conn, "INSERT INTO energy_forecasts (predicted_energy_wh, "
                   "horizon_minutes, model_name) VALUES (?, ?, ?)",
             (50.0, horizon, "m"))


@pytest.mark.parametrize("start, end", [
    (TS, TS),                                           # zero length
    (TS_LATER, TS),                                     # end before start
    ("2026-12-12T10:00:00.000Z", "2026-12-12T10:00:00Z"),  # same instant
])
def test_invalid_energy_intervals(conn, start, end):
    add_device(conn)
    rejected(conn, "INSERT INTO energy_readings (device_id, energy_wh, "
                   "interval_start, interval_end, source) "
                   "VALUES (?, ?, ?, ?, ?)",
             ("esp32-room-01", 1.0, start, end, "simulated"))


def test_valid_energy_reading_and_partial_flag(conn):
    add_device(conn)
    conn.execute(
        "INSERT INTO energy_readings (device_id, appliance_name, energy_wh, "
        "interval_start, interval_end, is_partial, source) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("esp32-room-01", "Fan", 7.5, TS, TS_LATER, 1, "simulated"),
    )
    row = conn.execute("SELECT * FROM energy_readings").fetchone()
    assert (row["energy_wh"], row["is_partial"]) == (7.5, 1)


OCC_SQL = (
    "INSERT INTO occupancy_predictions (sensor_reading_id, "
    "predicted_status, occupancy_probability, threshold, model_name) "
    "VALUES (?, ?, ?, ?, ?)"
)


@pytest.mark.parametrize("status, probability, threshold", [
    ("Occupied", 0.9833333333333333, 0.6),
    ("Occupied", 0.6, 0.6),          # equal to threshold: occupied
    ("Unoccupied", 0.0, 0.6),
    ("Occupied", 1.0, 0.0),
])
def test_valid_occupancy_predictions(conn, reading, status, probability,
                                     threshold):
    conn.execute(OCC_SQL, (reading, status, probability, threshold, "rf"))


@pytest.mark.parametrize("status, probability, threshold", [
    ("Occupied", 1.1, 0.6),
    ("Unoccupied", -0.1, 0.6),
    ("Occupied", 0.9, 1.5),
    ("Unoccupied", 0.1, -0.2),
    ("Occupied", 0.5, 0.6),          # inconsistent with the threshold
    ("Unoccupied", 0.7, 0.6),
    ("Maybe", 0.7, 0.6),
    ("Occupied", math.inf, 0.6),
    ("Occupied", math.nan, 0.6),     # NaN is stored as NULL -> NOT NULL
])
def test_invalid_occupancy_predictions(conn, reading, status, probability,
                                       threshold):
    rejected(conn, OCC_SQL, (reading, status, probability, threshold, "rf"))


ANOMALY_SQL = (
    "INSERT INTO anomaly_events (appliance_reading_id, anomaly_score, "
    "threshold, severity, acknowledged, acknowledged_at) "
    "VALUES (?, ?, ?, ?, ?, ?)"
)


def test_valid_anomaly_event(conn, reading):
    appliance_id = add_appliance(conn, reading, power=85.0)
    conn.execute(ANOMALY_SQL, (appliance_id, 0.19430900059564493, 0.1439,
                               "warning", 0, None))
    row = conn.execute("SELECT * FROM anomaly_events").fetchone()
    assert row["acknowledged"] == 0
    assert row["appliance_reading_id"] == appliance_id


@pytest.mark.parametrize("score, threshold, severity", [
    (0.10, 0.1439, "warning"),       # below threshold: not an anomaly
    (math.inf, 0.1439, "warning"),
    (0.2, math.inf, "warning"),
    (0.2, 0.1439, "urgent"),
])
def test_invalid_anomaly_events(conn, reading, score, threshold, severity):
    appliance_id = add_appliance(conn, reading)
    rejected(conn, ANOMALY_SQL,
             (appliance_id, score, threshold, severity, 0, None))


def test_one_event_per_triggering_reading(conn, reading):
    appliance_id = add_appliance(conn, reading)
    conn.execute(ANOMALY_SQL, (appliance_id, 0.2, 0.14, "warning", 0, None))
    rejected(conn, ANOMALY_SQL,
             (appliance_id, 0.3, 0.14, "critical", 0, None))


# ------------------------------------------------------------------
# 15. Booleans
# ------------------------------------------------------------------

@pytest.mark.parametrize("value", [2, -1, "yes", None])
def test_invalid_acknowledged_values(conn, reading, value):
    appliance_id = add_appliance(conn, reading)
    rejected(conn, ANOMALY_SQL,
             (appliance_id, 0.2, 0.14, "warning", value, TS))


def test_acknowledgement_time_must_match_flag(conn, reading):
    appliance_id = add_appliance(conn, reading)
    rejected(conn, ANOMALY_SQL,
             (appliance_id, 0.2, 0.14, "warning", 1, None))
    rejected(conn, ANOMALY_SQL,
             (appliance_id, 0.2, 0.14, "warning", 0, TS))
    conn.execute(ANOMALY_SQL, (appliance_id, 0.2, 0.14, "warning", 1, TS))


@pytest.mark.parametrize("value", [2, -1, "true"])
def test_invalid_is_partial_values(conn, value):
    add_device(conn)
    with pytest.raises(sqlite3.Error):
        conn.execute(
            "INSERT INTO energy_readings (device_id, energy_wh, "
            "interval_start, interval_end, is_partial, source) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("esp32-room-01", 1.0, TS, TS_LATER, value, "simulated"),
        )


# ------------------------------------------------------------------
# Numeric and timestamp constraints
# ------------------------------------------------------------------

@pytest.mark.parametrize("column, value", [
    ("temperature", math.inf), ("temperature", -math.inf),
    ("temperature", -300.0),
    ("humidity", 100.5), ("humidity", -1.0),
    ("light", -5.0), ("light", math.inf),
    ("co2", -1.0), ("co2", math.inf),
])
def test_invalid_sensor_values_are_rejected(conn, column, value):
    add_device(conn)
    with pytest.raises(sqlite3.IntegrityError):
        add_reading(conn, **{column: value})


def test_text_in_numeric_column_is_rejected(conn):
    add_device(conn)
    with pytest.raises(sqlite3.Error):
        add_reading(conn, temperature="warm")


def test_valid_sensor_reading_and_missing_values(conn):
    add_device(conn)
    reading_id = add_reading(conn, temperature=21.76, humidity=31.13,
                             light=437.33, co2=1029.67, sequence=5,
                             device_timestamp=TS, source="esp32")
    add_reading(conn)  # all sensor values missing (NULL)
    row = conn.execute("SELECT * FROM sensor_readings WHERE id = ?",
                       (reading_id,)).fetchone()
    assert (row["temperature"], row["co2"], row["source"]) == (
        21.76, 1029.67, "esp32")
    datetime.strptime(row["received_at"], "%Y-%m-%dT%H:%M:%S.%fZ")


def test_nan_in_optional_sensor_column_becomes_null(conn):
    # Documented SQLite limitation: NaN cannot be rejected by the schema
    # in an optional column; callers must validate readings first.
    add_device(conn)
    reading_id = add_reading(conn, temperature=math.nan)
    assert conn.execute("SELECT temperature FROM sensor_readings WHERE id=?",
                        (reading_id,)).fetchone()[0] is None


def test_nan_in_required_column_is_rejected(conn, reading):
    with pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
        add_appliance(conn, reading, power=math.nan)


@pytest.mark.parametrize("source", ["manual", "ESP32", "", None])
def test_invalid_sources_are_rejected(conn, source):
    add_device(conn)
    with pytest.raises(sqlite3.IntegrityError):
        add_reading(conn, source=source)


@pytest.mark.parametrize("timestamp", [
    "2026-12-12T10:00:00Z",
    "2026-12-12T10:00:00.123Z",
    "2028-02-29T23:59:59Z",          # leap day
])
def test_valid_timestamps(conn, timestamp):
    add_device(conn)
    add_reading(conn, device_timestamp=timestamp)


@pytest.mark.parametrize("timestamp", [
    "2026-12-12 10:00:00",           # space, no zone
    "2026-12-12T10:00:00",           # no Z: not marked as UTC
    "2026-12-12T10:00:00+05:00",     # local offset instead of UTC
    "2026-12-12T10:00:00.1Z",        # wrong fraction length
    "2026-02-30T00:00:00Z",          # impossible date
    "2027-02-29T00:00:00Z",          # not a leap year
    "2026-13-01T00:00:00Z",
    "2026-12-12T24:00:00Z",          # SQLite itself accepts hour 24
    "2026-12-12T23:60:00Z",
    "2026-12-12T23:59:60Z",
    "yesterday",
    "",
])
def test_invalid_timestamps_are_rejected(conn, timestamp):
    add_device(conn)
    with pytest.raises(sqlite3.IntegrityError):
        add_reading(conn, device_timestamp=timestamp)


def test_utc_timestamp_helper():
    moment = datetime(2026, 12, 12, 15, 0, 0, 123456,
                      tzinfo=timezone(timedelta(hours=5)))
    assert db.utc_timestamp(moment) == "2026-12-12T10:00:00.123Z"
    with pytest.raises(ValueError, match="timezone-aware"):
        db.utc_timestamp(datetime(2026, 12, 12, 10, 0, 0))


def test_utc_timestamp_output_is_accepted_by_schema(conn):
    add_device(conn)
    add_reading(conn, device_timestamp=db.utc_timestamp())


# ------------------------------------------------------------------
# 16-19. Transactions, closing, persistence, row access
# ------------------------------------------------------------------

def test_transaction_commits(db_path):
    with db.connect(db_path) as conn:
        with db.transaction(conn):
            add_device(conn)
            add_reading(conn)
        assert not conn.in_transaction

    with db.connect(db_path) as other:
        assert other.execute(
            "SELECT COUNT(*) FROM sensor_readings"
        ).fetchone()[0] == 1


def test_transaction_rolls_back_on_error(db_path):
    with db.connect(db_path) as conn:
        with pytest.raises(RuntimeError, match="stop"):
            with db.transaction(conn):
                add_device(conn)
                raise RuntimeError("stop")
        assert not conn.in_transaction
        assert conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0] == 0


def test_constraint_failure_rolls_back_whole_transaction(db_path):
    with db.connect(db_path) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            with db.transaction(conn):
                add_device(conn)
                add_reading(conn)
                add_reading(conn, humidity=150.0)  # violates a CHECK
        for table in ("devices", "sensor_readings"):
            assert conn.execute(
                f"SELECT COUNT(*) FROM {table}"
            ).fetchone()[0] == 0


def test_nested_transaction_is_refused(conn):
    with db.transaction(conn):
        with pytest.raises(db.DatabaseError, match="already open"):
            with db.transaction(conn):
                pass


def test_connection_is_closed_after_use(db_path):
    with db.connect(db_path) as conn:
        conn.execute("SELECT 1")
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        conn.execute("SELECT 1")


def test_connection_is_closed_after_error(db_path):
    with pytest.raises(RuntimeError):
        with db.connect(db_path) as conn:
            raise RuntimeError("fail")
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        conn.execute("SELECT 1")


def test_data_persists_after_reopening(db_path):
    with db.connect(db_path) as conn:
        with db.transaction(conn):
            add_device(conn, "sim-01", "simulator")
    db.initialize_database(db_path)  # e.g. a backend restart
    with db.connect(db_path) as conn:
        row = conn.execute("SELECT * FROM devices").fetchone()
    assert row["device_id"] == "sim-01"
    assert row["device_type"] == "simulator"


def test_rows_are_accessible_by_column_name(conn):
    add_device(conn)
    row = conn.execute("SELECT device_id, name FROM devices").fetchone()
    assert isinstance(row, sqlite3.Row)
    assert row["device_id"] == "esp32-room-01"
    assert row["name"] == "Test device"


def test_connections_are_not_shared(db_path):
    with db.connect(db_path) as first, db.connect(db_path) as second:
        assert first is not second


def test_get_connection_uses_configured_path_by_default(
    tmp_path, monkeypatch
):
    path = tmp_path / "configured.db"
    monkeypatch.setenv("SMART_HOME_DB_PATH", str(path))
    connection = db.get_connection()
    connection.close()
    assert path.is_file()


@pytest.mark.parametrize("timeout", [0, -1, math.nan, math.inf])
def test_invalid_timeout_is_rejected(tmp_path, timeout):
    with pytest.raises(ValueError, match="timeout"):
        db.get_connection(tmp_path / "x.db", timeout=timeout)
    assert not (tmp_path / "x.db").exists()


def test_busy_timeout_is_applied_and_locked_writer_waits(db_path):
    with db.connect(db_path, timeout=0.2) as writer, \
            db.connect(db_path, timeout=0.2) as other:
        assert other.execute("PRAGMA busy_timeout").fetchone()[0] == 200
        with db.transaction(writer):
            add_device(writer)
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                with db.transaction(other):
                    pass
        assert not other.in_transaction


# ------------------------------------------------------------------
# 20. Indexes
# ------------------------------------------------------------------

def test_indexes_exist(conn):
    names = {row["name"] for row in conn.execute(
        "SELECT name FROM sqlite_schema WHERE type = 'index'"
    )}
    assert set(db.INDEXES) <= names


@pytest.mark.parametrize("sql, index", [
    ("SELECT * FROM sensor_readings WHERE device_id = 'd' "
     "ORDER BY received_at DESC LIMIT 50",
     "ix_sensor_readings_device_received"),
    ("SELECT * FROM appliance_readings WHERE appliance_name = 'Fan' "
     "AND received_at >= '2026-12-12T00:00:00Z'",
     "ix_appliance_readings_appliance_received"),
    ("SELECT * FROM anomaly_events WHERE acknowledged = 0 "
     "ORDER BY created_at DESC",
     "ix_anomaly_events_acknowledged_created"),
    ("SELECT * FROM energy_forecasts WHERE device_id = 'd' "
     "ORDER BY created_at DESC",
     "ix_energy_forecasts_device_created"),
    ("SELECT * FROM system_events WHERE device_id = 'd' "
     "ORDER BY created_at DESC",
     "ix_system_events_device_created"),
])
def test_history_queries_use_indexes(conn, sql, index):
    plan = " ".join(row["detail"] for row in conn.execute(
        "EXPLAIN QUERY PLAN " + sql))
    assert index in plan


# ------------------------------------------------------------------
# 21. Importing creates nothing
# ------------------------------------------------------------------

@pytest.mark.parametrize("module", ["backend.database", "backend.main"])
def test_import_does_not_create_database(tmp_path, module):
    target = tmp_path / "import_check" / "smart.db"
    env = dict(os.environ, SMART_HOME_DB_PATH=str(target),
               SMART_HOME_LOG_TO_FILE="false")
    result = subprocess.run(
        [sys.executable, "-c", f"import {module}"],
        cwd=PROJECT_ROOT, env=env, capture_output=True, text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert not target.exists()
    assert not target.parent.exists()


# ------------------------------------------------------------------
# 22. WAL mode
# ------------------------------------------------------------------

def test_wal_mode_is_persistent(db_path):
    with db.connect(db_path) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_wal_reader_is_not_blocked_by_open_write(db_path):
    with db.connect(db_path) as writer, db.connect(db_path) as reader:
        with db.transaction(writer):
            add_device(writer)
            # Reader sees the last committed state, without waiting
            assert reader.execute(
                "SELECT COUNT(*) FROM devices").fetchone()[0] == 0
        assert reader.execute(
            "SELECT COUNT(*) FROM devices").fetchone()[0] == 1


def test_wal_files_are_cleaned_up_after_close(db_path):
    wal = Path(str(db_path) + "-wal")
    with db.connect(db_path) as conn:
        with db.transaction(conn):
            add_device(conn)
        assert wal.exists()
    # Last connection closed: SQLite checkpoints and removes the WAL
    assert not wal.exists()
    with db.connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0] == 1


# ------------------------------------------------------------------
# Application startup integration
# ------------------------------------------------------------------

@pytest.fixture
def captured_logs():
    logger = logging.getLogger(APP_LOGGER_NAME)
    records = []

    class Collect(logging.Handler):
        def emit(self, record):
            records.append(record)

    handler = Collect(level=logging.DEBUG)
    logger.addHandler(handler)
    yield records
    logger.removeHandler(handler)


def use_db_path(monkeypatch, path):
    monkeypatch.setattr(main, "settings",
                        dataclasses.replace(main.settings, db_path=path))


def test_startup_initializes_database_once(tmp_path, monkeypatch,
                                           captured_logs):
    path = tmp_path / "startup" / "smart.db"
    use_db_path(monkeypatch, path)

    with TestClient(main.app) as client:
        assert path.is_file()
        # Existing endpoints work with an empty database
        response = client.post("/api/occupancy/predict", json={
            "temperature": 21.76, "humidity": 31.1333333333333,
            "light": 437.333333333333, "co2": 1029.66666666667,
            "humidity_ratio": 0.00502101089021385})
        assert response.json()["prediction"]["occupancy_probability"] == (
            0.9833333333333333)

    with db.connect(path) as conn:
        assert db.schema_version(conn) == 1
        for table in ("devices", "sensor_readings", "occupancy_predictions"):
            # Prediction endpoints do not write to the database yet
            assert conn.execute(
                f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0

    messages = [r.getMessage() for r in captured_logs]
    assert sum(m.startswith("Applied database schema") for m in messages) == 1
    assert any(m.startswith("Database ready") for m in messages)
    assert any(m.startswith("Backend started") for m in messages)
    # WAL file removed: no connection left open after shutdown
    assert not Path(str(path) + "-wal").exists()


def test_startup_fails_when_database_cannot_be_initialized(
    tmp_path, monkeypatch, captured_logs
):
    path = tmp_path / "corrupt.db"
    path.write_bytes(b"not a database" * 200)
    use_db_path(monkeypatch, path)

    with pytest.raises(sqlite3.DatabaseError):
        with TestClient(main.app):
            pass

    critical = [r for r in captured_logs if r.levelno == logging.CRITICAL]
    assert len(critical) == 1
    assert "Database initialization failed" in critical[0].getMessage()
    assert critical[0].exc_info is not None
    assert not any(r.getMessage().startswith("Backend started")
                   for r in captured_logs)
