"""Deterministic simulation scenarios A to F.

Every scenario is a fixed list of steps (readings). Running a scenario
sends its steps in order; --count repeats the list from the start. With
variation switched on, small Gaussian noise from a seeded random
generator is added, so a run with the same seed is reproducible.

Where the values come from
--------------------------
Room (environment): medians of the UCI Occupancy training data that the
occupancy model was trained on (datatraining.txt):
    occupied    21.8 degC, 26.4 %RH, 454 lux, 944 ppm CO2
    unoccupied  20.2 degC, 26.2 %RH,   0 lux, 446 ppm CO2
The simulated room has no daylight (an evening scene), so the light
level follows the LED: about 455 lux with the LED ON, 0 lux with it OFF.

Appliances: the settings of the synthetic data generator that produced
the anomaly models' training data
(ai_models/appliance_anomaly_detection/src/01_generate_development_data.py):
    Fan  normal 45 W (sd 3),   faults: high 100 W, unusual 75 W, shutdown 0 W
    LED  normal 12 W (sd 0.8), faults: high 35 W,  unusual 25 W, shutdown 0 W
An appliance that is OFF reports 0 W.

Expected model behaviour (EXPECTED_BEHAVIOUR) was measured by running
these exact fixed profiles, each on a new device, through the backend
models. It is documentation only: the simulator always shows what the
API actually returns.

All values are SYNTHETIC. They are not measurements from sensors or
appliances.
"""

import itertools
import math
import random
from dataclasses import dataclass

# Plausible indoor limits used to clip noisy values. All lie inside the
# backend's accepted ranges (temperature -40..80, humidity 0..100,
# light 0..65535, CO2 0..10000, Fan 0..250 W, LED 0..100 W).
INDOOR_LIMITS = {
    "temperature": (15.0, 30.0),
    "humidity": (15.0, 60.0),
    "light": (0.0, 1000.0),
    "co2": (400.0, 2000.0),
}
POWER_LIMITS = {"Fan": (0.0, 150.0), "LED": (0.0, 50.0)}

# Standard deviation of the optional noise
NOISE = {"temperature": 0.05, "humidity": 0.2, "light": 3.0, "co2": 10.0,
         "Fan": 0.4, "LED": 0.08}

ON, OFF = 1, 0


@dataclass(frozen=True)
class Step:
    temperature: float
    humidity: float
    light: float
    co2: float
    fan_state: int
    fan_power: float
    led_state: int
    led_power: float
    note: str = ""

    @property
    def environment(self):
        return {"temperature": self.temperature, "humidity": self.humidity,
                "light": self.light, "co2": self.co2}

    @property
    def appliances(self):
        return {"Fan": {"state": self.fan_state, "power_w": self.fan_power},
                "LED": {"state": self.led_state, "power_w": self.led_power}}


@dataclass(frozen=True)
class Scenario:
    key: str
    slug: str
    name: str
    purpose: str
    values: str
    expected: str
    limitations: str
    steps: tuple


def _occupied(fan, led, co2=950.0, temperature=21.8, humidity=27.0,
              note=""):
    return Step(temperature, humidity, 455.0, co2,
                fan[0], fan[1], led[0], led[1], note)


FAN_NORMAL = [45.0, 44.6, 45.4, 44.8, 45.2, 44.9, 45.1]
LED_NORMAL = [12.0, 12.1, 11.9, 12.2, 12.0, 11.8, 12.1]

SCENARIOS = {}


def _add(scenario):
    SCENARIOS[scenario.key] = scenario


_add(Scenario(
    key="A", slug="occupied", name="Normal occupied room",
    purpose="Baseline: someone is in the room with the fan and LED on.",
    values=("21.8-21.9 degC, 27.0 %RH, 455 lux, CO2 950-980 ppm; Fan ON "
            "44.6-45.4 W; LED ON 11.9-12.2 W."),
    expected=("Occupied (probability 0.857-0.967); Fan and LED Normal "
              "(on a new device)."),
    limitations=("CO2 rises slowly; no daylight. Normal results depend on "
                 "the device's earlier readings (per-device history)."),
    steps=tuple(
        Step(21.8 + 0.02 * i, 27.0, 455.0, 950.0 + 6 * i,
             ON, FAN_NORMAL[i], ON, LED_NORMAL[i])
        for i in range(6)),
))

_add(Scenario(
    key="B", slug="unoccupied", name="Normal unoccupied room",
    purpose="Nobody in the room; fan and LED are OFF and draw 0 W.",
    values="20.2 degC, 26.0 %RH, 0 lux, CO2 446 ppm; Fan OFF 0 W; LED OFF 0 W.",
    expected=("Unoccupied (probability 0.000). On a device whose earlier "
              "readings were also OFF: Fan and LED Normal. Directly after "
              "ON readings (for example after scenario A on the same "
              "device) the models flag these normal OFF readings as "
              "Anomaly: a known false-alarm pattern."),
    limitations="Constant values; no daylight.",
    steps=tuple(Step(20.2, 26.0, 0.0, 446.0, OFF, 0.0, OFF, 0.0)
                for _ in range(6)),
))

_add(Scenario(
    key="C", slug="fan-high", name="Fan abnormal power",
    purpose=("Fan ON draws far more than normal (about 100 W instead of "
             "45 W, the generator's 'high consumption' fault); LED normal."),
    values=("Occupied room; Fan 45.0, 44.6, 45.4, 100.0, 101.0, 45.0, "
            "44.8 W (ON); LED ON 11.9-12.2 W."),
    expected=("Steps 4-5 (100 W, 101 W): Fan Anomaly. Step 6 (back to "
              "45 W) is also flagged, because the model compares it with "
              "the previous reading. LED Normal throughout."),
    limitations=("A single fault level. The models were trained on "
                 "synthetic faults, so detection of real faults is not "
                 "verified."),
    steps=tuple(
        _occupied((ON, power), (ON, LED_NORMAL[i]),
                  note=("Fan fault injected: about 100 W while ON"
                        if power >= 100 else ""))
        for i, power in enumerate([45.0, 44.6, 45.4, 100.0, 101.0, 45.0,
                                   44.8])),
))

_add(Scenario(
    key="D", slug="led-high", name="LED abnormal power",
    purpose=("LED ON draws far more than normal (about 35 W instead of "
             "12 W, the generator's 'high consumption' fault); Fan normal."),
    values=("Occupied room; LED 12.0, 12.1, 11.9, 35.0, 35.5, 12.0, "
            "12.1 W (ON); Fan ON 44.6-45.4 W."),
    expected=("Steps 4-5 (35 W): LED Anomaly; step 6 (back to 12 W) also "
              "flagged. Fan Normal throughout."),
    limitations="As scenario C.",
    steps=tuple(
        _occupied((ON, FAN_NORMAL[i]), (ON, power),
                  note=("LED fault injected: about 35 W while ON"
                        if power >= 35 else ""))
        for i, power in enumerate([12.0, 12.1, 11.9, 35.0, 35.5, 12.0,
                                   12.1])),
))

_add(Scenario(
    key="E", slug="shutdown", name="Unexpected appliance shutdown",
    purpose=("The fan is commanded ON but its power drops to 0 W (the "
             "generator's 'unexpected shutdown' fault); LED normal."),
    values=("Occupied room; Fan ON with 45.0, 44.6, 45.4, 0.0, 0.0, 45.0, "
            "44.8 W; LED ON 11.9-12.2 W."),
    expected=("Steps 4-5 (ON, 0 W): Fan Anomaly; step 6 (back to 45 W) "
              "also flagged. LED Normal."),
    limitations=("0 W is a valid reading for the API (power >= 0); the "
                 "state field is the commanded state, so ON with 0 W is "
                 "accepted and left to the anomaly model."),
    steps=tuple(
        _occupied((ON, power), (ON, LED_NORMAL[i]),
                  note=("Fan fault injected: ON but 0 W"
                        if power == 0 else ""))
        for i, power in enumerate([45.0, 44.6, 45.4, 0.0, 0.0, 45.0,
                                   44.8])),
))

# F: the occupant switches the LED off, then the fan, leaves (the room
# cools and CO2 falls), comes back and switches both on again.
_F_TEMPERATURE = [21.8, 21.8, 21.7, 21.5, 21.3, 21.1, 21.0, 21.1, 21.3, 21.5]
_F_HUMIDITY = [27.0, 27.0, 26.8, 26.6, 26.4, 26.3, 26.2, 26.4, 26.6, 26.8]
_F_CO2 = [950.0, 940.0, 860.0, 760.0, 660.0, 580.0, 520.0, 600.0, 700.0,
          800.0]
_F_FAN = [(ON, 45.0), (ON, 44.8), (ON, 45.2), (OFF, 0.0), (OFF, 0.0),
          (OFF, 0.0), (OFF, 0.0), (ON, 45.0), (ON, 44.9), (ON, 45.1)]
_F_LED = [(ON, 12.0), (ON, 12.1), (OFF, 0.0), (OFF, 0.0), (OFF, 0.0),
          (OFF, 0.0), (ON, 12.0), (ON, 12.0), (ON, 11.9), (ON, 12.1)]
_F_NOTES = ["", "", "LED switched OFF", "Fan switched OFF", "", "",
            "LED switched ON", "Fan switched ON", "", ""]

_add(Scenario(
    key="F", slug="transition", name="Normal operating transition",
    purpose=("Normal switching: LED off, fan off, room empties, then both "
             "back on. Environment changes gradually."),
    values=("Temperature 21.8 -> 21.0 -> 21.5 degC (at most 0.2 per step), "
            "humidity 27.0 -> 26.2 -> 26.8 %RH (at most 0.2 per step), "
            "CO2 950 -> 520 -> 800 ppm (at most 100 per step); light 455 "
            "lux with the LED ON, 0 lux with it OFF."),
    expected=("Occupied while lit (steps 1-2, 7-10), Unoccupied while dark "
              "(steps 3-6). The models flag every normal OFF reading that "
              "follows ON readings as Anomaly (LED steps 3-6, Fan steps "
              "4-7): known false alarms of the current models, not faults. "
              "Switching back ON is scored Normal."),
    limitations=("Light changes in one step when the LED is switched, as a "
                 "real lamp does. Switching false alarms come from the "
                 "anomaly models, which this task does not change."),
    steps=tuple(
        Step(_F_TEMPERATURE[i], _F_HUMIDITY[i],
             455.0 if _F_LED[i][0] == ON else 0.0, _F_CO2[i],
             _F_FAN[i][0], _F_FAN[i][1], _F_LED[i][0], _F_LED[i][1],
             _F_NOTES[i])
        for i in range(10)),
))

ALIASES = {s.slug: s.key for s in SCENARIOS.values()}


def get_scenario(name):
    """Scenario by letter (A-F) or name (occupied, fan-high, ...)."""
    key = ALIASES.get(name.lower(), name.upper())
    if key not in SCENARIOS:
        choices = ", ".join(f"{s.key} ({s.slug})" for s in SCENARIOS.values())
        raise ValueError(f"Unknown scenario {name!r}. Choose from: {choices}, "
                         "or all.")
    return SCENARIOS[key]


def _clip(value, limits):
    low, high = limits
    return min(max(value, low), high)


def vary(step, rng):
    """The step with small seeded noise. States are never changed; an
    appliance at 0 W (OFF or shutdown) stays at exactly 0 W, and a room
    at 0 lux stays at 0 lux."""
    def noisy(name, value, decimals):
        value = value + rng.gauss(0.0, NOISE[name])
        return round(_clip(value, INDOOR_LIMITS[name]), decimals)

    def noisy_power(appliance, value):
        if value == 0.0:
            return 0.0
        value = value + rng.gauss(0.0, NOISE[appliance])
        return round(_clip(value, POWER_LIMITS[appliance]), 2)

    return Step(
        temperature=noisy("temperature", step.temperature, 2),
        humidity=noisy("humidity", step.humidity, 2),
        light=noisy("light", step.light, 1) if step.light > 0 else 0.0,
        co2=noisy("co2", step.co2, 1),
        fan_state=step.fan_state,
        fan_power=noisy_power("Fan", step.fan_power),
        led_state=step.led_state,
        led_power=noisy_power("LED", step.led_power),
        note=step.note,
    )


def generate(scenarios, count=None, continuous=False, variation=False,
             seed=42):
    """Yield (scenario, step_number, step).

    scenarios: list of Scenario, run one after another.
    count: readings per scenario (repeats the steps); default: all steps.
    continuous: repeat everything until stopped.
    variation: add seeded noise (same seed -> same readings).
    """
    rng = random.Random(seed)
    rounds = itertools.count() if continuous else range(1)
    for _ in rounds:
        for scenario in scenarios:
            total = len(scenario.steps) if count is None else count
            for index in range(total):
                step = scenario.steps[index % len(scenario.steps)]
                if variation:
                    step = vary(step, rng)
                yield scenario, index % len(scenario.steps) + 1, step


def is_finite_number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))
