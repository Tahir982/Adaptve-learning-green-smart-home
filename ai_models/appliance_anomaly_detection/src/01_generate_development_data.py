 
import numpy as np
import pandas as pd
from pathlib import Path

# Reproducibility
np.random.seed(42)

# Configuration
N = 10_000
START_TIME = "2026-01-01 00:00:00"

OUTPUT_PATH = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "simulated_appliance_energy.csv"
)

APPLIANCES = {
    "Fan": {
        "normal_power": 45,
        "power_std": 3.0,
        "on_duration": (180, 600),
        "off_duration": (20, 90),
        "high_power": 100,
        "unusual_power": 75,
    },
    "LED": {
        "normal_power": 12,
        "power_std": 0.8,
        "on_duration": (240, 900),
        "off_duration": (30, 120),
        "high_power": 35,
        "unusual_power": 25,
    },
}


def generate_normal_states(config, n):
    """Generate continuous ON/OFF operating cycles."""
    states = np.zeros(n, dtype=int)
    position = 0
    current_state = 1

    while position < n:
        if current_state == 1:
            duration = np.random.randint(
                config["on_duration"][0],
                config["on_duration"][1] + 1
            )
        else:
            duration = np.random.randint(
                config["off_duration"][0],
                config["off_duration"][1] + 1
            )

        end = min(position + duration, n)
        states[position:end] = current_state

        position = end
        current_state = 1 - current_state

    return states


def generate_appliance(appliance, config):
    states = generate_normal_states(config, N)

    power = np.zeros(N)

    # Normal operating power
    on_mask = states == 1

    power[on_mask] = np.random.normal(
        config["normal_power"],
        config["power_std"],
        on_mask.sum()
    )

    power = np.maximum(power, 0)

    labels = np.zeros(N, dtype=int)
    scenarios = np.full(N, "normal", dtype=object)

    # Independent anomaly event positions for each appliance
    anomaly_definitions = [
        ("high_consumption", 21, config["high_power"]),
        ("unexpected_shutdown", 21, 0),
        ("unusual_consumption", 31, config["unusual_power"]),
    ]

    used_positions = set()

    for scenario, count, anomaly_power in anomaly_definitions:

        injected = 0

        while injected < count:
            # Events must occur during normal ON periods.
            start = np.random.randint(100, N - 30)
            duration = min(
    np.random.randint(1, 4),
    count - injected
)
            end = min(start + duration, N)

            positions = range(start, end)

            # Avoid overlapping events and ensure the appliance
            # was operating normally throughout the event.
            if any(p in used_positions for p in positions):
                continue

            if not np.all(states[start:end] == 1):
                continue

            selected = np.arange(start, end)

            labels[selected] = 1
            scenarios[selected] = scenario
            used_positions.update(selected)

            if scenario == "unexpected_shutdown":
                power[selected] = 0
            else:
                power[selected] = np.random.normal(
                    anomaly_power,
                    config["power_std"],
                    len(selected)
                )
                power[selected] = np.maximum(power[selected], 0)

            injected += len(selected)

    timestamps = pd.date_range(
        start=START_TIME,
        periods=N,
        freq="min"
    )

    return pd.DataFrame({
        "timestamp": timestamps,
        "appliance": appliance,
        "power_w": power.round(3),
        "state": states,
        "label": labels,
        "scenario": scenarios,
    })


# Generate both appliances independently
data = []

for appliance, config in APPLIANCES.items():
    data.append(generate_appliance(appliance, config))

df = pd.concat(data, ignore_index=True)

# Save dataset
OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
df.to_csv(OUTPUT_PATH, index=False)

# Summary
print("\nSIMULATED APPLIANCE DATA GENERATED")
print("=" * 55)

print("Total observations:", len(df))

print("\nAppliance distribution:")
print(df["appliance"].value_counts())

print("\nAnomaly distribution:")
print(df["label"].value_counts())

print("\nAnomalies by appliance:")
print(pd.crosstab(df["appliance"], df["label"]))

print("\nScenario distribution:")
print(df["scenario"].value_counts())

print("\nOperating state distribution:")
print(pd.crosstab(df["appliance"], df["state"]))

print("\nPower consumption summary:")
print(
    df.groupby("appliance")["power_w"]
    .agg(["count", "mean", "std", "min", "median", "max"])
    .round(2)
)

print("\nDataset saved to:")
print(OUTPUT_PATH)
