"""Command line for the software telemetry simulator.

    python -m simulator.main --list
    python -m simulator.main --scenario A
    python -m simulator.main --scenario all
    python -m simulator.main --scenario C --once
    python -m simulator.main --scenario F --continuous      (Ctrl+C stops)

See README, "Software telemetry simulator", for set-up.

Exit codes: 0 every reading stored; 1 the run stopped on a rejected or
unconfirmed reading; 2 configuration error; 130 interrupted (Ctrl+C).
"""

import argparse
import sys
import time
from dataclasses import dataclass, field

from simulator import scenarios as scenario_module
from simulator.client import TelemetryClient
from simulator.config import (
    SimulatorConfigError,
    load_config,
    parse_device_id,
    parse_interval
)
from simulator.device import (
    SequenceLookupError,
    SimulatedDevice,
    initial_sequence
)

BANNER = ("SOFTWARE SIMULATOR - synthetic readings, not hardware data. "
          "No ESP32 or physical sensor is involved.")


@dataclass
class RunSummary:
    submitted: int = 0
    stored: int = 0
    stored_without_response: int = 0
    rejected: int = 0
    failed: int = 0
    anomalies: int = 0
    occupancy: dict = field(default_factory=dict)
    interrupted: bool = False
    stopped_reason: str = ""

    @property
    def exit_code(self):
        if self.interrupted:
            return 130
        if self.rejected or self.failed:
            return 1
        return 0


def _state(value):
    return "ON " if value == 1 else "OFF"


def describe_submitted(payload):
    env = payload["environment"]
    fan = payload["appliances"]["Fan"]
    led = payload["appliances"]["LED"]
    return (f"T {env['temperature']:.2f} degC | RH {env['humidity']:.2f} % | "
            f"Light {env['light']:.1f} lux | CO2 {env['co2']:.1f} ppm | "
            f"Fan {_state(fan['state'])} {fan['power_w']:.2f} W | "
            f"LED {_state(led['state'])} {led['power_w']:.2f} W")


def describe_appliance(name, result):
    status = "ANOMALY" if result["is_anomaly"] else "Normal"
    comparison = ">=" if result["is_anomaly"] else "<"
    text = (f"{name} {status} (score {result['anomaly_score']:+.3f} "
            f"{comparison} threshold {result['threshold']:.3f}")
    if result.get("anomaly_event_id") is not None:
        text += f", event #{result['anomaly_event_id']}"
    return text + ")"


def describe_prediction(body):
    occupancy = body["occupancy"]
    appliances = body["appliances"]
    return (f"Occupancy {occupancy['status']} (probability "
            f"{occupancy['occupancy_probability']:.3f}, threshold "
            f"{occupancy['threshold']:.2f}) | "
            f"{describe_appliance('Fan', appliances['Fan'])} | "
            f"{describe_appliance('LED', appliances['LED'])}")


def describe_records(records):
    parts = [f"{records['sensor_readings']} sensor reading",
             f"{records['occupancy_predictions']} occupancy prediction",
             f"{records['appliance_readings']} appliance readings",
             f"{records['anomaly_events']} anomaly event(s)"]
    if records["devices_registered"]:
        parts.insert(0, "device registered")
    return f"{records['total']} records: " + ", ".join(parts)


def run(device, client, readings, interval=0.0, out=print,
        sleep=time.sleep):
    """Send readings one by one. Stops at the first reading that is not
    confirmed as stored, or on Ctrl+C. Returns a RunSummary."""
    summary = RunSummary()
    first = True
    try:
        for scenario, step_number, step in readings:
            if not first and interval:
                sleep(interval)
            first = False

            payload = device.build(step)
            summary.submitted += 1
            heading = (f"[SIMULATED] {payload['device_id']}  seq "
                       f"{payload['sequence']}  scenario {scenario.key}: "
                       f"{scenario.name}  (step {step_number}/"
                       f"{len(scenario.steps)})")
            out(heading)
            if step.note:
                out(f"  Scenario  : {step.note}")
            out(f"  Submitted : {describe_submitted(payload)}")

            result = client.submit(payload)
            retries = (f" after {result.attempts} attempts"
                       if result.attempts > 1 else "")

            if result.outcome == "stored":
                device.mark_stored(payload["sequence"])
                summary.stored += 1
                body = result.body
                out(f"  HTTP 200  : ACCEPTED, stored{retries} "
                    f"({describe_records(body['records_persisted'])}); "
                    f"source={body['source']}")
                out(f"  Predicted : {describe_prediction(body)}")
                status = body["occupancy"]["status"]
                summary.occupancy[status] = summary.occupancy.get(status, 0) + 1
                summary.anomalies += body["records_persisted"]["anomaly_events"]
            elif result.outcome == "stored_before":
                device.mark_stored(payload["sequence"])
                summary.stored_without_response += 1
                out(f"  HTTP 409  : STORED EARLIER{retries}. {result.message}")
            else:
                label = (f"HTTP {result.status_code}" if result.status_code
                         else "NO ANSWER")
                verdict = "REJECTED" if result.outcome == "rejected" \
                    else "NOT CONFIRMED"
                out(f"  {label:<10}: {verdict}{retries}. {result.message}")
                out("  Not stored. The sequence number was not used up. "
                    "Stopping this run.")
                if result.outcome == "rejected":
                    summary.rejected += 1
                else:
                    summary.failed += 1
                summary.stopped_reason = result.message
                break
            out("")
    except KeyboardInterrupt:
        summary.interrupted = True
        out("")
        out("Interrupted (Ctrl+C). A reading in progress may or may not have "
            "been stored; the next run reads the last stored sequence from "
            "the database.")
    return summary


def print_summary(summary, device, out=print):
    out("-" * 72)
    out(f"Submitted {summary.submitted} | stored {summary.stored} "
        f"(+{summary.stored_without_response} confirmed only by duplicate) | "
        f"rejected {summary.rejected} | not confirmed {summary.failed}")
    if summary.stored:
        occupancy = ", ".join(f"{k} {v}" for k, v in
                              sorted(summary.occupancy.items()))
        out(f"Model results for stored readings: occupancy {occupancy}; "
            f"{summary.anomalies} anomaly event(s) stored")
    out(f"Next sequence for {device.device_id}: {device.next_sequence}")
    out("All readings were synthetic (software simulator).")


def list_scenarios(out=print):
    for s in scenario_module.SCENARIOS.values():
        out(f"{s.key} ({s.slug}): {s.name} - {len(s.steps)} steps")
        out(f"    Purpose : {s.purpose}")
        out(f"    Values  : {s.values}")
        out(f"    Expected: {s.expected}")
        out(f"    Limits  : {s.limitations}")


def build_parser():
    parser = argparse.ArgumentParser(
        prog="python -m simulator.main",
        description="Send synthetic telemetry to POST /api/v1/telemetry.")
    parser.add_argument("--scenario", default="A",
                        help="A-F, a scenario name (occupied, unoccupied, "
                             "fan-high, led-high, shutdown, transition) or "
                             "all. Default: A")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true",
                      help="send a single reading (the scenario's first step)")
    mode.add_argument("--count", type=int,
                      help="readings per scenario (repeats its steps); "
                           "default: all of its steps")
    mode.add_argument("--continuous", action="store_true",
                      help="repeat until Ctrl+C")
    parser.add_argument("--interval", help="seconds between readings "
                        "(default SMART_HOME_SIMULATOR_INTERVAL or 2)")
    parser.add_argument("--device-id", help="default "
                        "SMART_HOME_SIMULATOR_DEVICE_ID or sim-room-01")
    parser.add_argument("--vary", action="store_true",
                        help="add small seeded noise to the fixed values")
    parser.add_argument("--seed", type=int, help="noise seed (default "
                        "SMART_HOME_SIMULATOR_SEED or 42)")
    parser.add_argument("--start-sequence", type=int,
                        help="first sequence number (default: last stored "
                             "+ 1, read from the database)")
    parser.add_argument("--list", action="store_true",
                        help="describe the scenarios and exit")
    return parser


def main(argv=None, env=None, http=None, out=print, sleep=time.sleep):
    args = build_parser().parse_args(argv)
    if args.list:
        list_scenarios(out)
        return 0
    try:
        config = load_config(env)
        device_id = parse_device_id(args.device_id or config.device_id)
        interval = (parse_interval(args.interval) if args.interval is not None
                    else config.interval)
        if args.count is not None and args.count < 1:
            raise SimulatorConfigError("--count must be at least 1")
        chosen = (list(scenario_module.SCENARIOS.values())
                  if args.scenario.lower() == "all"
                  else [scenario_module.get_scenario(args.scenario)])
        start, how = initial_sequence(config.db_path, device_id,
                                      args.start_sequence)
    except (SimulatorConfigError, SequenceLookupError, ValueError) as error:
        out(f"Configuration error: {error}")
        return 2

    seed = config.seed if args.seed is None else args.seed
    count = 1 if args.once else args.count
    readings = scenario_module.generate(
        chosen, count=count, continuous=args.continuous,
        variation=args.vary, seed=seed)

    out(BANNER)
    out(f"Device {device_id} | API {config.api_url} | key: set (hidden) | "
        f"interval {interval:g} s | "
        + (f"variation on (seed {seed})" if args.vary else "fixed values"))
    out(f"Start sequence: {how}")
    out("")

    device = SimulatedDevice(device_id, start)
    client = TelemetryClient(
        config.api_url, config.api_key, config.connect_timeout,
        config.read_timeout, config.max_attempts, http=http, sleep=sleep)
    try:
        summary = run(device, client, readings, interval, out, sleep)
    finally:
        client.close()
    print_summary(summary, device, out)
    return summary.exit_code


if __name__ == "__main__":
    sys.exit(main())
