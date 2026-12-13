"""Command line: hypothetical energy-savings simulation (Task 15E).

    python -m backend.simulate_savings --device-id sim-living-room-01
    python -m backend.simulate_savings --device-id sim-living-room-01 --duration 120 --appliance Fan

Reads, through read-only connections, the current Task 15D
recommendations and the latest Fan/LED readings of the device, then
simulates the baseline and optimised scenarios in memory
(backend/services/savings_simulation.py) and prints JSON.

It never switches an appliance, sends nothing to any device, does not
send telemetry, and writes nothing to the database: results are
printed only. An appliance without a valid Task 15D recommendation is
never switched off in the simulation.

Exit codes: 0 printed; 2 invalid input, unknown device or database
unavailable.
"""

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone

from backend.config import load_settings
from backend.services import (
    energy_monitoring_service, recommendation_service, savings_simulation)
from backend.services.history_service import HistoryError

BANNER = ("HYPOTHETICAL SIMULATION - potential savings, not measured. "
          "No appliance is switched and nothing is stored.")


def utc_now():
    return datetime.now(timezone.utc)


def _json(value):
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat().replace(
            "+00:00", "Z")
    raise TypeError(type(value).__name__)


def build_inputs(db_path, device_id, appliances, now):
    """Simulation inputs from stored data (read-only). Returns
    (inputs, not_simulated)."""
    result = recommendation_service.recommendations(db_path, device_id, now)
    recommended = {r["appliance_name"]: r for r in result["recommendations"]}
    suppressed = {s["appliance_name"]: s for s in result["suppressed"]}
    summary = energy_monitoring_service.energy_summary(
        db_path, device_id, now - timedelta(minutes=1), now)
    inputs, not_simulated = [], []
    for name in appliances:
        if name in recommended:
            item = recommended[name]
            inputs.append({"appliance": name, "state": "ON",
                           "power_w": item["current_power_w"],
                           "recommendation": item})
            continue
        reasons = [r["code"] for r in suppressed[name]["reasons"]]
        stored = summary["appliances"][name]
        latest = stored["latest_reading"]
        if latest is None or stored["current_power_w"] is None:
            not_simulated.append({
                "appliance_name": name,
                "reason": "No current reading of this appliance; its "
                          "power is unknown.",
                "recommendation_reasons": reasons})
            continue
        inputs.append({"appliance": name, "state": latest["state"],
                       "power_w": stored["current_power_w"],
                       "unavailable_reason": reasons})
    return inputs, not_simulated, result["evaluated_at"]


def main(argv=None, out=sys.stdout, err=sys.stderr):
    parser = argparse.ArgumentParser(
        prog="python -m backend.simulate_savings",
        description="Hypothetical Fan/LED energy-savings simulation based "
                    "on the current Task 15D recommendations.")
    parser.add_argument("--device-id", required=True)
    parser.add_argument("--duration", type=int, default=60,
                        help="simulation duration in whole minutes, "
                             "1 to 1440 (default 60)")
    parser.add_argument("--appliance", choices=("Fan", "LED", "both"),
                        default="both")
    args = parser.parse_args(argv)
    names = ("Fan", "LED") if args.appliance == "both" else (args.appliance,)
    print(BANNER, file=err)
    try:
        savings_simulation.validate_duration(args.duration)
        inputs, not_simulated, evaluated_at = build_inputs(
            load_settings().db_path, args.device_id, names, utc_now())
        report = (savings_simulation.simulate(inputs, args.duration)
                  if inputs else {"simulation_type": "hypothetical",
                                  "status": "not_simulated",
                                  "automatic_control": False,
                                  "stored": False, "appliances": [],
                                  "totals": None})
    except savings_simulation.SimulationInputError as error:
        print(f"Error: {error}", file=err)
        return 2
    except HistoryError as error:
        print(f"Error: {error.detail}", file=err)
        return 2
    report = {"device_id": args.device_id,
              "recommendations_evaluated_at": evaluated_at,
              **report, "not_simulated": not_simulated}
    print(json.dumps(report, indent=2, default=_json), file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
