"""Read-only check of what the backend stored for a device.

    python -m simulator.verify [--device-id sim-room-01] [--last 10]

Opens the database file (SMART_HOME_DB_PATH, default
data/smart_home.db) in read-only mode: it cannot change anything.
"""

import argparse
import sqlite3
import sys

from simulator.config import (
    SimulatorConfigError,
    load_config,
    parse_device_id
)

COUNT_QUERIES = {
    "sensor_readings":
        "SELECT COUNT(*) FROM sensor_readings WHERE device_id = ?",
    "occupancy_predictions":
        "SELECT COUNT(*) FROM occupancy_predictions p "
        "JOIN sensor_readings r ON r.id = p.sensor_reading_id "
        "WHERE r.device_id = ?",
    "appliance_readings":
        "SELECT COUNT(*) FROM appliance_readings a "
        "JOIN sensor_readings r ON r.id = a.sensor_reading_id "
        "WHERE r.device_id = ?",
    "anomaly_events":
        "SELECT COUNT(*) FROM anomaly_events e "
        "JOIN appliance_readings a ON a.id = e.appliance_reading_id "
        "JOIN sensor_readings r ON r.id = a.sensor_reading_id "
        "WHERE r.device_id = ?",
}

LAST_READINGS_QUERY = """
SELECT r.sequence, r.received_at, r.source, r.temperature, r.humidity,
       r.light, r.co2, p.predicted_status, p.occupancy_probability,
       fan.state AS fan_state, fan.power_w AS fan_power,
       (SELECT COUNT(*) FROM anomaly_events e
         WHERE e.appliance_reading_id = fan.id) AS fan_anomaly,
       led.state AS led_state, led.power_w AS led_power,
       (SELECT COUNT(*) FROM anomaly_events e
         WHERE e.appliance_reading_id = led.id) AS led_anomaly
FROM sensor_readings r
JOIN occupancy_predictions p ON p.sensor_reading_id = r.id
JOIN appliance_readings fan ON fan.sensor_reading_id = r.id
     AND fan.appliance_name = 'Fan'
JOIN appliance_readings led ON led.sensor_reading_id = r.id
     AND led.appliance_name = 'LED'
WHERE r.device_id = ?
ORDER BY r.sequence DESC
LIMIT ?
"""


def open_read_only(db_path):
    if not db_path.exists():
        raise FileNotFoundError(f"No database at {db_path}")
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro",
                           uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


def collect(db_path, device_id, last=10):
    """Everything stored for the device, as plain data."""
    conn = open_read_only(db_path)
    try:
        device = conn.execute(
            "SELECT device_id, name, device_type, status, created_at, "
            "last_seen_at FROM devices WHERE device_id = ?",
            (device_id,)).fetchone()
        counts = {table: conn.execute(sql, (device_id,)).fetchone()[0]
                  for table, sql in COUNT_QUERIES.items()}
        sources = {row[0]: row[1] for row in conn.execute(
            "SELECT source, COUNT(*) FROM sensor_readings WHERE device_id = ? "
            "GROUP BY source", (device_id,))}
        highest = conn.execute(
            "SELECT MAX(sequence) FROM sensor_readings WHERE device_id = ?",
            (device_id,)).fetchone()[0]
        recent = [dict(row) for row in conn.execute(
            LAST_READINGS_QUERY, (device_id, last))]
    finally:
        conn.close()
    return {"device": dict(device) if device else None, "counts": counts,
            "sources": sources, "highest_sequence": highest,
            "recent": recent}


def report(data, out=print):
    device = data["device"]
    if device is None:
        out("Device not registered: nothing stored for it yet.")
        return
    out(f"Device {device['device_id']} ({device['device_type']}, "
        f"{device['name']}), created {device['created_at']}, last seen "
        f"{device['last_seen_at']}")
    out("Stored records: " + ", ".join(
        f"{table} {count}" for table, count in data["counts"].items()))
    out("Sources: " + ", ".join(f"{k} {v}" for k, v in
                                data["sources"].items())
        + f" | highest sequence {data['highest_sequence']}")
    out("")
    out(" seq  received_at               occupancy        Fan            "
        "LED")
    for row in data["recent"]:
        fan = (f"{'ON ' if row['fan_state'] else 'OFF'} {row['fan_power']:6.1f}"
               f"{' A' if row['fan_anomaly'] else '  '}")
        led = (f"{'ON ' if row['led_state'] else 'OFF'} {row['led_power']:5.1f}"
               f"{' A' if row['led_anomaly'] else '  '}")
        out(f"{row['sequence']:4d}  {row['received_at']}  "
            f"{row['predicted_status']:<10} {row['occupancy_probability']:.3f}"
            f"  {fan}  {led}")
    out("(A = anomaly event stored)")


def main(argv=None, env=None, out=print):
    parser = argparse.ArgumentParser(prog="python -m simulator.verify")
    parser.add_argument("--device-id")
    parser.add_argument("--last", type=int, default=10)
    args = parser.parse_args(argv)
    try:
        config = load_config(env, require_key=False)
        device_id = parse_device_id(args.device_id or config.device_id)
        data = collect(config.db_path, device_id, args.last)
    except (SimulatorConfigError, FileNotFoundError, sqlite3.Error) as error:
        out(f"Cannot verify: {error}")
        return 2
    out(f"Database (read-only): {config.db_path}")
    report(data, out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
