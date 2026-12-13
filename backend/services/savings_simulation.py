"""Hypothetical energy-savings simulation (Task 15E).

Compares, for the Fan and/or LED:

* baseline:  the appliance stays ON at its supplied power for the whole
             simulation duration;
* optimised: the appliance is hypothetically switched OFF at the start
             of the simulation, ONLY if a valid Task 15D recommendation
             exists for it.

potential savings = baseline energy - optimised energy

This is arithmetic on stated assumptions, NOT a measurement:
* power is constant during the baseline (the supplied current power);
* power is 0 W after the hypothetical switch-off (no standby power;
  standby is not supported);
* no before/after readings exist, nothing is measured or verified;
* nothing is switched: this module has no database, network or device
  access. Results are returned only; they are never stored and never
  enter energy history.

Calculation: the Task 15B engine (energy_calculation.py) is the only
energy calculation. Each scenario is two synthetic readings, at the
start and at start + duration, held for max_gap_seconds = duration, so
the engine holds the power over exactly [start, start + duration).
The engine's gap limit (at most 86,400 s) sets the 1440-minute
maximum. The readings are labelled "simulated" and exist only in
memory.

Deterministic: no randomness and no clock. The start time only places
the scenario in time; it does not change the energy.
"""

import math
import numbers
from datetime import datetime, timedelta, timezone

from pydantic import ValidationError

from backend.api.recommendation_schemas import Recommendation
from backend.services.energy_calculation import (
    MAX_ALLOWED_GAP_SECONDS, PowerReading, build_intervals, combine_energy,
    summarize_energy)
from backend.services.recommendation_rules import (
    DEFAULT_POLICY, RULE_IDS)

APPLIANCES = ("Fan", "LED")
MIN_DURATION_MINUTES = 1
MAX_DURATION_MINUTES = int(MAX_ALLOWED_GAP_SECONDS // 60)   # 1440
MAX_POWER_W = 5000.0
SIMULATION_SOURCE = "simulated"
# Used only when neither a start nor a recommendation time is given
DEFAULT_START = datetime(2026, 1, 1, tzinfo=timezone.utc)

ASSUMPTIONS = (
    "Hypothetical simulation, not a measurement.",
    "Baseline: the appliance stays ON at the supplied power for the whole "
    "duration (constant power).",
    "Optimised: the appliance is switched OFF at the start, only when a "
    "valid Task 15D recommendation exists; 0 W afterwards (no standby "
    "power).",
    "No appliance is switched and no command is sent.",
    "No measured before/after data; savings are potential, not verified.",
    "Results are not stored and are not part of energy history.",
)

STATUS_SIMULATED = "simulated"
STATUS_NO_RECOMMENDATION = "baseline_only_no_valid_recommendation"
STATUS_OFF = "not_applicable_appliance_off"


class SimulationInputError(ValueError):
    """An input is invalid; nothing was simulated."""


def _number(name, value, minimum_exclusive, maximum):
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise SimulationInputError(f"{name} must be a number.")
    value = float(value)
    if not math.isfinite(value):
        raise SimulationInputError(f"{name} must be a finite number.")
    if value <= minimum_exclusive:
        raise SimulationInputError(
            f"{name} must be greater than {minimum_exclusive:g}.")
    if value > maximum:
        raise SimulationInputError(f"{name} cannot be greater than {maximum:g}.")
    return value


def validate_duration(minutes):
    """Whole minutes, 1 to 1440."""
    if isinstance(minutes, bool) or not isinstance(minutes, numbers.Integral):
        raise SimulationInputError(
            "duration_minutes must be a whole number of minutes.")
    if not MIN_DURATION_MINUTES <= minutes <= MAX_DURATION_MINUTES:
        raise SimulationInputError(
            f"duration_minutes must be between {MIN_DURATION_MINUTES} and "
            f"{MAX_DURATION_MINUTES}.")
    return int(minutes)


def _start(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise SimulationInputError("start must be a timezone-aware datetime.")
    return value.astimezone(timezone.utc)


def _parse_time(text):
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        raise SimulationInputError(
            "recommendation.latest_supporting_reading_at is not a "
            "timestamp.") from None


def validate_recommendation(appliance, recommendation, power_w):
    """Check that recommendation is a Task 15D switch-off recommendation
    for this appliance and power, and that it meets the Task 15D
    thresholds. Returns it, or raises SimulationInputError. This is a
    consistency check of a recommendation produced by Task 15D; it never
    creates one."""
    if not isinstance(recommendation, dict):
        raise SimulationInputError("recommendation must be a Task 15D "
                                   "recommendation object.")
    try:
        checked = Recommendation.model_validate(recommendation)
    except ValidationError:
        raise SimulationInputError("recommendation is not a valid Task 15D "
                                   "recommendation.") from None
    problems = []
    if checked.appliance_name != appliance:
        problems.append("it is for another appliance")
    if checked.rule_id != RULE_IDS[appliance]:
        problems.append("its rule does not match the appliance")
    if checked.current_power_w != power_w:
        problems.append("its power differs from the supplied power")
    if checked.required_unoccupied_probability != \
            DEFAULT_POLICY.min_probability(appliance):
        problems.append("its threshold is not the Task 15D threshold")
    if (checked.lowest_unoccupied_probability is None
            or checked.lowest_unoccupied_probability
            < checked.required_unoccupied_probability):
        problems.append("its confidence is below the threshold")
    if checked.occupancy_coverage_percent < \
            DEFAULT_POLICY.min_coverage_percent:
        problems.append("its coverage is below the Task 15D minimum")
    if not checked.current_power_w > 0:
        problems.append("its power is not positive")
    if problems:
        raise SimulationInputError(
            "recommendation is not valid for this simulation: "
            + "; ".join(problems) + ".")
    return recommendation


def _energy(power_w, start, duration_seconds):
    """Engine calculation of constant power over [start, start + d)."""
    end = start + timedelta(seconds=duration_seconds)
    readings = [PowerReading(start, power_w, SIMULATION_SOURCE),
                PowerReading(end, power_w, SIMULATION_SOURCE)]
    return summarize_energy(build_intervals(readings, duration_seconds),
                            start, end)


def _energy_dict(summary):
    if summary is None:
        return None
    return {"energy_wh": summary.energy_wh, "energy_kwh": summary.energy_kwh}


def _percent(saved, baseline):
    return 100.0 * saved / baseline if baseline > 0 else None


def simulate_appliance(appliance, power_w, state, duration_minutes,
                       recommendation=None, unavailable_reason=None,
                       start=None):
    """Simulate one appliance; see the module docstring.

    state: "ON" or "OFF". Give either recommendation (a Task 15D
    recommendation for this appliance) or unavailable_reason (why there
    is none, e.g. the Task 15D suppression reasons), not both."""
    if appliance not in APPLIANCES:
        raise SimulationInputError("appliance must be Fan or LED.")
    if state not in ("ON", "OFF"):
        raise SimulationInputError('state must be "ON" or "OFF".')
    minutes = validate_duration(duration_minutes)
    if (recommendation is None) == (unavailable_reason is None):
        raise SimulationInputError(
            "Give either a recommendation or the reason why none is "
            "available, not both.")
    if unavailable_reason is not None and not (
            isinstance(unavailable_reason, (str, list, tuple))
            and unavailable_reason):
        raise SimulationInputError("unavailable_reason must not be empty.")
    if state == "OFF":
        if recommendation is not None:
            raise SimulationInputError(
                "An appliance that is OFF cannot have a switch-off "
                "recommendation.")
        if not (isinstance(power_w, numbers.Real)
                and not isinstance(power_w, bool)):
            raise SimulationInputError("power_w must be a number.")
        if not (math.isfinite(power_w) and power_w >= 0):
            raise SimulationInputError("power_w must be a finite number >= 0.")
    else:
        power_w = _number("power_w", power_w, 0.0, MAX_POWER_W)
    if recommendation is not None:
        validate_recommendation(appliance, recommendation, power_w)
    if start is not None:
        start = _start(start)
    elif recommendation is not None:
        start = _parse_time(recommendation["latest_supporting_reading_at"])
    else:
        start = DEFAULT_START
    duration_seconds = minutes * 60.0
    end = start + timedelta(seconds=duration_seconds)

    result = {
        "appliance_name": appliance,
        "simulation_type": "hypothetical",
        "source_label": SIMULATION_SOURCE,
        "recommendation_source_label": (
            recommendation.get("source_label") if recommendation else None),
        "rule_id": recommendation["rule_id"] if recommendation else None,
        "current_state": state,
        "assumed_power_w": float(power_w),
        "standby_power_w": 0.0,
        "duration_minutes": minutes,
        "duration_seconds": duration_seconds,
        "start": start,
        "end": end,
        "baseline": None,
        "optimized": None,
        "potential_savings": None,
        "percentage_reduction": None,
        "unavailable_reason": unavailable_reason,
        "_baseline_summary": None,
        "_optimized_summary": None,
    }
    if state == "OFF":
        result["status"] = STATUS_OFF
        result["unavailable_reason"] = (
            unavailable_reason or "The appliance is already OFF.")
        return result
    baseline = _energy(power_w, start, duration_seconds)
    result["baseline"] = _energy_dict(baseline)
    result["_baseline_summary"] = baseline
    if recommendation is None:
        # No valid recommendation: the appliance stays ON in both
        # scenarios; no optimised scenario is invented.
        result["status"] = STATUS_NO_RECOMMENDATION
        result["_optimized_summary"] = baseline
        return result
    optimized = _energy(0.0, start, duration_seconds)
    saved = baseline.energy_wh - optimized.energy_wh
    result.update({
        "status": STATUS_SIMULATED,
        "optimized": _energy_dict(optimized),
        "potential_savings": {"energy_wh": saved,
                              "energy_kwh": saved / 1000.0},
        "percentage_reduction": _percent(saved, baseline.energy_wh),
        "_optimized_summary": optimized,
    })
    return result


def _public(result):
    return {key: value for key, value in result.items()
            if not key.startswith("_")}


def simulate(appliances, duration_minutes, start=None):
    """Simulate Fan and/or LED together.

    appliances: list of dicts with the simulate_appliance arguments
    (appliance, power_w, state, recommendation or unavailable_reason).
    Each appliance is simulated on its own; an appliance without a valid
    recommendation stays ON in the optimised scenario too. Totals add
    the individual engine results (combine_energy)."""
    if not isinstance(appliances, (list, tuple)) or not appliances:
        raise SimulationInputError("Give at least one appliance.")
    names = [item.get("appliance") if isinstance(item, dict) else None
             for item in appliances]
    if any(name not in APPLIANCES for name in names):
        raise SimulationInputError("appliance must be Fan or LED.")
    if len(set(names)) != len(names):
        raise SimulationInputError("Each appliance may appear only once.")
    minutes = validate_duration(duration_minutes)
    if start is None:
        times = [_parse_time(item["recommendation"]
                             ["latest_supporting_reading_at"])
                 for item in appliances if item.get("recommendation")]
        start = max(times) if times else DEFAULT_START
    start = _start(start)
    allowed = {"appliance", "power_w", "state", "recommendation",
               "unavailable_reason"}
    results = []
    for item in appliances:
        unknown = set(item) - allowed
        if unknown:
            raise SimulationInputError(
                f"Unknown field(s): {', '.join(sorted(unknown))}.")
        results.append(simulate_appliance(
            item["appliance"], item.get("power_w"), item.get("state"),
            minutes, item.get("recommendation"),
            item.get("unavailable_reason"), start))

    simulated = [r for r in results if r["_baseline_summary"] is not None]
    totals = None
    if simulated:
        baseline = combine_energy({r["appliance_name"]: r["_baseline_summary"]
                                   for r in simulated})
        optimized = combine_energy({r["appliance_name"]:
                                    r["_optimized_summary"]
                                    for r in simulated})
        saved = baseline.energy_wh - optimized.energy_wh
        totals = {
            "baseline": {"energy_wh": baseline.energy_wh,
                         "energy_kwh": baseline.energy_kwh},
            "optimized": {"energy_wh": optimized.energy_wh,
                          "energy_kwh": optimized.energy_kwh},
            "potential_savings": {"energy_wh": saved,
                                  "energy_kwh": saved / 1000.0},
            "percentage_reduction": _percent(saved, baseline.energy_wh),
            "appliances_switched_off_hypothetically": [
                r["appliance_name"] for r in simulated
                if r["status"] == STATUS_SIMULATED],
        }
    statuses = {r["status"] for r in results}
    if STATUS_SIMULATED in statuses:
        status = STATUS_SIMULATED
    elif STATUS_NO_RECOMMENDATION in statuses:
        status = STATUS_NO_RECOMMENDATION
    else:
        status = STATUS_OFF
    return {
        "simulation_type": "hypothetical",
        "status": status,
        "source_label": SIMULATION_SOURCE,
        "savings_type": "simulated_potential",
        "automatic_control": False,
        "stored": False,
        "duration_minutes": minutes,
        "start": start,
        "end": start + timedelta(minutes=minutes),
        "assumptions": list(ASSUMPTIONS),
        "appliances": [_public(r) for r in results],
        "totals": totals,
    }
