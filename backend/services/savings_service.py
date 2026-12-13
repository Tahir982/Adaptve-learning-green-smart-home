"""Read stored data and run the savings simulation (Task 15F-B).

Shared by the command line (python -m backend.simulate_savings) and
GET /api/v1/energy/savings-simulation, so both use one implementation:

1. Task 15D recommendations from recommendation_service (read-only);
2. the latest Fan/LED readings from energy_monitoring_service
   (read-only), for appliances without a recommendation;
3. the Task 15E in-memory simulation, savings_simulation.simulate().

Recommendations, power values and appliance states always come from the
stored data, never from a caller. Nothing is written to the database,
no telemetry is sent and no appliance is switched; the result is only
returned.
"""

from datetime import datetime, timedelta, timezone

from backend.services import (
    energy_monitoring_service, recommendation_service, savings_simulation)

APPLIANCES = ("Fan", "LED")


def utc_now():
    """Evaluation time for the API endpoint (tests replace this)."""
    return datetime.now(timezone.utc)


def iso_z(value):
    """UTC time as text, e.g. 2026-12-12T15:00:00Z (the command line's
    existing output format)."""
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def json_ready(value):
    """Copy of a report with every datetime written by iso_z, exactly as
    the command line prints it."""
    if isinstance(value, datetime):
        return iso_z(value)
    if isinstance(value, dict):
        return {key: json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_ready(item) for item in value]
    return value


def build_inputs(db_path, device_id, appliances, now):
    """Simulation inputs from stored data (read-only). Returns
    (inputs, not_simulated, recommendations evaluated_at)."""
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


def simulation_report(db_path, device_id, duration_minutes, now,
                      appliances=APPLIANCES):
    """The full simulation report for a device at time now.

    Raises savings_simulation.SimulationInputError for an invalid
    duration (or stored values the simulation cannot use) and the
    history_service errors for an unknown device or an unavailable
    database. start and end are datetimes (the caller formats them)."""
    savings_simulation.validate_duration(duration_minutes)
    inputs, not_simulated, evaluated_at = build_inputs(
        db_path, device_id, appliances, now)
    report = (savings_simulation.simulate(inputs, duration_minutes)
              if inputs else {"simulation_type": "hypothetical",
                              "status": "not_simulated",
                              "automatic_control": False,
                              "stored": False, "appliances": [],
                              "totals": None})
    return {"device_id": device_id,
            "recommendations_evaluated_at": evaluated_at,
            **report, "not_simulated": not_simulated}
