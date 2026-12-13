"""Rule-based switch-off recommendations (pure functions, Task 15D).

Deterministic threshold rules, not a learned model: nothing here is
trained, tuned from data or able to control an appliance. The rules only
RECOMMEND switching the Fan or LED off when stored readings show that the
room has stayed unoccupied. False negatives are preferred to unsafe
recommendations: any missing, stale or contradictory evidence suppresses
the recommendation and says why.

Evidence window
---------------
The window is the 10 minutes (min_unoccupied_seconds) that end at the
latest reading. Occupancy evidence is held like power in the energy
engine: each reading's prediction counts from its time until the next
reading, for at most max_gap_seconds (60 s, the energy engine's G). So a
single prediction can cover at most 60 s, never 10 minutes, and many
readings close together add no more time than one (repeated, nearly
identical predictions are not counted as extra evidence).
A held interval counts only when the next reading has the next sequence
number. A missing sequence number (a reading that was lost or rejected)
or a missing/duplicated prediction leaves that time UNMEASURED: a missing
reading is never assumed to be unoccupied. A sequence number that does
not increase makes the data inconsistent and suppresses everything.

    coverage % = covered seconds in the window / window seconds * 100

Every reading that covers part of the window, and the latest reading,
must agree that the room is empty; one disagreeing reading suppresses the
recommendation (contradictions are never averaged away). Confidence is
the LOWEST unoccupied probability among them, never a product or an
average, so many similar readings cannot raise it.

The model returns P(occupied); P(unoccupied) = 1 - P(occupied).

Lit-room safeguard (both appliances)
------------------------------------
The occupancy model was trained on an office where 99 % of occupied
readings had at least 392.5 lux. It predicts "Unoccupied" for almost any
dark room: an occupied room at 0 lux and 950 ppm CO2 scores P(occupied)
0.02. A dark reading therefore says nothing about whether people are
present, so a reading below min_light_lux (400 lux, provisional) is not
evidence of vacancy, and the recommendation is suppressed as
insufficient evidence. Without a motion (PIR) sensor the system cannot
tell an empty dark room from an occupied one.

LED self-influence (LED rule)
-----------------------------
The light sensor also sees the LED's own light, and light is the model's
strongest input. What the safeguards do:
* The LED must be ON in every reading that covers the window, so all
  evidence was taken under the same lighting; LED-off (darker) readings
  cannot supply vacancy evidence for the LED.
* The lit-room rule still applies: a reading under 400 lux is not
  evidence even with the LED on.
* The LED's light pushes the model towards "Occupied" (at about 455 lux
  P(occupied) was never below 0.28 in the checks of Task 15D), so a
  confident "Unoccupied" with the LED on is reached despite its light,
  not because of it. The LED rule also needs a stricter probability
  (0.95 vs 0.80).
This reduces the risk; it does not solve it. No sensor independent of
the LED confirms that the room is empty, and every LED recommendation
says so.

Switching as a contradiction
----------------------------
Nothing in this system switches appliances, so a Fan or LED switching ON
or OFF inside the window means someone operated it: the window is then
not evidence of an empty room. (Appliance state is used only to REJECT
vacancy, never to infer it.)
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from backend.services.energy_calculation import DEFAULT_MAX_GAP_SECONDS

APPLIANCES = ("Fan", "LED")
RULE_IDS = {"Fan": "R1_FAN_UNOCCUPIED", "LED": "R2_LED_UNOCCUPIED"}


@dataclass(frozen=True)
class RecommendationPolicy:
    """Provisional engineering parameters: chosen for safety, NOT
    validated as optimal. Change them here, in one place, and only with
    a documented reason (not to make more recommendations appear)."""
    min_unoccupied_seconds: float = 600.0
    min_coverage_percent: float = 80.0
    max_telemetry_age_seconds: float = 30.0
    max_appliance_age_seconds: float = 30.0
    max_occupancy_age_seconds: float = 30.0
    fan_min_unoccupied_probability: float = 0.80
    led_min_unoccupied_probability: float = 0.95
    min_light_lux: float = 400.0
    max_gap_seconds: float = DEFAULT_MAX_GAP_SECONDS

    def min_probability(self, appliance):
        return (self.fan_min_unoccupied_probability if appliance == "Fan"
                else self.led_min_unoccupied_probability)

    def as_dict(self):
        return {name: getattr(self, name) for name in (
            "min_unoccupied_seconds", "min_coverage_percent",
            "max_telemetry_age_seconds", "max_appliance_age_seconds",
            "max_occupancy_age_seconds", "fan_min_unoccupied_probability",
            "led_min_unoccupied_probability", "min_light_lux",
            "max_gap_seconds")}


DEFAULT_POLICY = RecommendationPolicy()


@dataclass(frozen=True)
class ApplianceState:
    state: int          # 1 ON, 0 OFF
    power_w: float


@dataclass(frozen=True)
class EvidenceReading:
    """One stored reading of the device with what was stored for it.
    predictions: every stored (status, P(occupied)) for the reading;
    exactly one is expected. appliances: {"Fan": ApplianceState, ...}
    for the appliance rows that exist."""
    received_at: datetime
    sequence: Optional[int]
    source: str
    light: Optional[float]
    predictions: tuple = ()
    appliances: dict = field(default_factory=dict)

    def prediction(self):
        """(status, P(occupied)), or None if there is not exactly one."""
        return self.predictions[0] if len(self.predictions) == 1 else None


# Human-readable text for every suppression reason
REASONS = {
    "no_readings": "No telemetry has been stored for this device.",
    "telemetry_stale": "The latest telemetry is too old to act on.",
    "telemetry_in_future": "The latest telemetry is later than the "
                           "evaluation time (server clock problem).",
    "too_many_readings": "Too many readings in the evidence window to "
                         "evaluate safely.",
    "inconsistent_readings": "Stored sequence numbers do not increase "
                             "with time; the readings cannot be trusted.",
    "appliance_reading_missing": "The latest reading has no record for "
                                 "this appliance.",
    "appliance_reading_stale": "The latest reading of this appliance is "
                               "too old.",
    "appliance_off": "The appliance is already OFF.",
    "power_reading_inconsistent": "The appliance is reported ON but draws "
                                  "no power; the reading is not valid "
                                  "evidence.",
    "occupancy_prediction_missing": "The latest reading has no single "
                                    "occupancy prediction.",
    "occupancy_prediction_stale": "The latest occupancy prediction is "
                                  "too old.",
    "room_occupied": "The room is currently predicted to be occupied.",
    "occupied_during_window": "The room was predicted occupied during the "
                              "last 10 minutes.",
    "confidence_below_threshold": "At least one prediction in the last 10 "
                                  "minutes is not confident enough that "
                                  "the room is empty.",
    "dark_room_occupancy_unreliable": "The room was dark (below the light "
                                      "level the occupancy model needs); "
                                      "it cannot tell an empty dark room "
                                      "from an occupied one.",
    "appliance_switched_during_window": "The Fan or LED was switched "
                                        "during the last 10 minutes, "
                                        "which means someone operated it.",
    "led_off_during_window": "The LED was not ON for all of the last 10 "
                             "minutes, so the light readings are not "
                             "comparable.",
    "insufficient_duration": "Vacancy evidence does not reach back the "
                             "full 10 minutes.",
    "insufficient_coverage": "Too little of the last 10 minutes is "
                             "covered by occupancy predictions.",
}

LED_LIMITATION = (
    "The occupancy model relies mostly on the light sensor, which the LED "
    "itself illuminates; no independent sensor (such as a PIR motion "
    "sensor) confirms that the room is empty."
)
OCCUPANCY_LIMITATION = (
    "Occupancy is a model prediction from temperature, humidity, light "
    "and CO2, not a person-detection sensor."
)


def _seconds(delta):
    return delta.total_seconds()


def _reason(code):
    return {"code": code, "message": REASONS[code]}


def _continuous(previous, following):
    return (previous.sequence is not None and following.sequence is not None
            and following.sequence == previous.sequence + 1)


def _window_readings(readings, window_start, latest, gap):
    """Readings whose held evidence overlaps the window, with the
    covered part: [(reading, covered seconds in window)]; the latest
    reading is included with 0 s."""
    result = []
    for index, reading in enumerate(readings):
        if reading is latest:
            result.append((reading, 0.0))
            break
        following = readings[index + 1]
        inside = reading.received_at >= window_start
        if not _continuous(reading, following):
            # Lost or rejected reading in between: its prediction is
            # still checked if it lies in the window, but it covers
            # nothing.
            if inside:
                result.append((reading, 0.0))
            continue
        end = min(following.received_at, reading.received_at + gap)
        if end <= window_start:
            continue                     # held evidence ends before
        low = max(reading.received_at, window_start)
        result.append((reading, _seconds(end - low)))
    return result


def _evaluate_appliance(name, readings, latest, now, policy):
    """Return (recommendation or None, suppression or None)."""
    reasons = []
    window = timedelta(seconds=policy.min_unoccupied_seconds)
    gap = timedelta(seconds=policy.max_gap_seconds)
    threshold = policy.min_probability(name)

    # Latest appliance reading: must exist on the latest reading, be
    # fresh, ON and draw power.
    current = latest.appliances.get(name)
    rows = [r for r in readings if name in r.appliances]
    newest_row = rows[-1] if rows else None
    if current is None:
        reasons.append("appliance_reading_missing")
        if newest_row is not None and _seconds(
                now - newest_row.received_at) > policy.max_appliance_age_seconds:
            reasons.append("appliance_reading_stale")
    elif _seconds(now - latest.received_at) > policy.max_appliance_age_seconds:
        reasons.append("appliance_reading_stale")
    if current is not None:
        if current.state != 1:
            reasons.append("appliance_off")
        elif not current.power_w > 0:
            reasons.append("power_reading_inconsistent")

    # Latest occupancy prediction
    prediction = latest.prediction()
    if prediction is None:
        reasons.append("occupancy_prediction_missing")
    else:
        if _seconds(now - latest.received_at) > policy.max_occupancy_age_seconds:
            reasons.append("occupancy_prediction_stale")
        if prediction[0] == "Occupied":
            reasons.append("room_occupied")

    # The 10-minute window ending at the latest reading
    window_start = latest.received_at - window
    covering = _window_readings(readings, window_start, latest, gap)
    covered = 0.0
    supporting = 0
    lowest = None
    earliest_covered = None
    found = set()
    states = {appliance: set() for appliance in APPLIANCES}
    for reading, seconds in covering:
        for appliance, value in reading.appliances.items():
            states[appliance].add(value.state)
        if name == "LED":
            led = reading.appliances.get("LED")
            if led is None or led.state != 1:
                found.add("led_off_during_window")
        own = reading.prediction()
        if own is None:
            continue                     # unknown: not evidence
        status, occupied = own
        unoccupied = 1.0 - occupied
        lowest = unoccupied if lowest is None else min(lowest, unoccupied)
        if status == "Occupied":
            found.add("occupied_during_window")
        elif unoccupied < threshold:
            found.add("confidence_below_threshold")
        if reading.light is None or reading.light < policy.min_light_lux:
            found.add("dark_room_occupancy_unreliable")
        if seconds > 0:
            covered += seconds
            supporting += 1
            start = max(reading.received_at, window_start)
            if earliest_covered is None or start < earliest_covered:
                earliest_covered = start
    if any(len(values) > 1 for values in states.values()):
        found.add("appliance_switched_during_window")
    window_seconds = _seconds(window)
    coverage = 100.0 * covered / window_seconds
    if earliest_covered is None or earliest_covered > window_start:
        found.add("insufficient_duration")
    if coverage < policy.min_coverage_percent:
        found.add("insufficient_coverage")
    if "room_occupied" in reasons:
        found.discard("occupied_during_window")
    if "appliance_off" in reasons:
        found.discard("led_off_during_window")
    reasons += [code for code in REASONS if code in found]

    sources = sorted({r.source for r, _ in covering})
    evidence = {
        "window_seconds": window_seconds,
        "unoccupied_duration_seconds": covered,
        "supporting_readings": supporting,
        "occupancy_coverage_percent": coverage,
        "lowest_unoccupied_probability": lowest,
        "required_unoccupied_probability": threshold,
        "latest_supporting_reading_at": latest.received_at,
        "sources": sources,
    }
    if reasons:
        return None, {"appliance_name": name, "rule_id": RULE_IDS[name],
                      "reasons": [_reason(code) for code in reasons],
                      "evidence": evidence}
    limitations = [OCCUPANCY_LIMITATION]
    if name == "LED":
        limitations.append(LED_LIMITATION)
    minutes = window_seconds / 60
    return {
        "appliance_name": name,
        "recommendation": "switch_off",
        "rule_id": RULE_IDS[name],
        "current_state": "ON",
        "current_power_w": current.power_w,
        "current_occupancy_status": prediction[0],
        "current_unoccupied_probability": 1.0 - prediction[1],
        "reason": (
            f"The room has been predicted unoccupied for the last "
            f"{minutes:g} minutes ({coverage:.0f}% of that time covered by "
            f"predictions, lowest unoccupied probability {lowest:.2f}, "
            f"required {threshold:.2f}) while the {name} is ON at "
            f"{current.power_w:g} W."),
        "potential_saving_wh_per_hour": current.power_w,
        "saving_type": "estimated_potential",
        "limitations": limitations,
        **evidence,
    }, None


def evaluate(readings, now, policy=DEFAULT_POLICY):
    """Evaluate the rules for one device.

    readings: EvidenceReading objects of the device in time order, from
    at least min_unoccupied_seconds + max_gap_seconds before the latest
    reading; now: aware evaluation time. Returns a dict with
    telemetry_status, latest, recommendations and suppressed."""
    if not readings:
        return {"telemetry_status": "no_readings", "latest": None,
                "recommendations": [], "suppressed": [
                    {"appliance_name": name, "rule_id": RULE_IDS[name],
                     "reasons": [_reason("no_readings")], "evidence": None}
                    for name in APPLIANCES]}
    for previous, following in zip(readings, readings[1:]):
        if (following.received_at < previous.received_at
                or (previous.sequence is not None
                    and following.sequence is not None
                    and following.sequence <= previous.sequence)):
            return suppress_all(readings[-1], "inconsistent_readings",
                                   "inconsistent")
    latest = readings[-1]
    age = _seconds(now - latest.received_at)
    if age < 0:
        return suppress_all(latest, "telemetry_in_future", "inconsistent")
    if age > policy.max_telemetry_age_seconds:
        return suppress_all(latest, "telemetry_stale", "stale")
    recommendations, suppressed = [], []
    for name in APPLIANCES:
        recommendation, suppression = _evaluate_appliance(
            name, readings, latest, now, policy)
        if recommendation is not None:
            recommendations.append(recommendation)
        else:
            suppressed.append(suppression)
    return {"telemetry_status": "fresh", "latest": latest,
            "recommendations": recommendations, "suppressed": suppressed}


def suppress_all(latest, code, status):
    return {"telemetry_status": status, "latest": latest,
            "recommendations": [], "suppressed": [
                {"appliance_name": name, "rule_id": RULE_IDS[name],
                 "reasons": [_reason(code)], "evidence": None}
                for name in APPLIANCES]}
