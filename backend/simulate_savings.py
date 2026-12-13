"""Command line: hypothetical energy-savings simulation (Task 15E).

    python -m backend.simulate_savings --device-id sim-living-room-01
    python -m backend.simulate_savings --device-id sim-living-room-01 --duration 120 --appliance Fan

Reads, through read-only connections, the current Task 15D
recommendations and the latest Fan/LED readings of the device, then
simulates the baseline and optimised scenarios in memory
(backend/services/savings_simulation.py) and prints JSON. The work is
done by backend/services/savings_service.py, which the API endpoint
GET /api/v1/energy/savings-simulation also uses.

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
from datetime import datetime, timezone

from backend.config import load_settings
from backend.services import savings_service, savings_simulation
from backend.services.history_service import HistoryError

BANNER = ("HYPOTHETICAL SIMULATION - potential savings, not measured. "
          "No appliance is switched and nothing is stored.")


def utc_now():
    return datetime.now(timezone.utc)


def _json(value):
    if isinstance(value, datetime):
        return savings_service.iso_z(value)
    raise TypeError(type(value).__name__)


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
        report = savings_service.simulation_report(
            load_settings().db_path, args.device_id, args.duration,
            utc_now(), names)
    except savings_simulation.SimulationInputError as error:
        print(f"Error: {error}", file=err)
        return 2
    except HistoryError as error:
        print(f"Error: {error.detail}", file=err)
        return 2
    print(json.dumps(report, indent=2, default=_json), file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
