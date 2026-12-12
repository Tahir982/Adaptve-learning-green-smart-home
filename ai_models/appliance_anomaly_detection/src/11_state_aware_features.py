
import pandas as pd
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]

INPUT_PATH = BASE_DIR / "data" / "simulated_appliance_energy.csv"

OUTPUT_PATH = (
    BASE_DIR / "data" /
    "state_aware_appliance_energy.csv"
)

df = pd.read_csv(INPUT_PATH)

df["timestamp"] = pd.to_datetime(df["timestamp"])

df = df.sort_values(
    ["appliance", "timestamp"]
).reset_index(drop=True)

grouped = df.groupby("appliance", sort=False)

# Previous power and previous commanded state
df["power_lag_1"] = grouped["power_w"].shift(1)
df["state_lag_1"] = grouped["state"].shift(1)

# First observation handling
df["power_lag_1"] = df["power_lag_1"].fillna(
    df["power_w"]
)

df["state_lag_1"] = df["state_lag_1"].fillna(
    df["state"]
)

# Identify whether commanded state changed
df["state_transition"] = (
    df["state"] != df["state_lag_1"]
).astype(int)

# Ignore power changes caused by normal state transitions
df["power_change"] = (
    df["power_w"] - df["power_lag_1"]
)

df["power_change_same_state"] = (
    df["power_change"].where(
        df["state_transition"] == 0,
        0
    )
)

# Calculate rolling mean using ON-state readings only
df["power_on"] = df["power_w"].where(
    df["state"] == 1
)

df["rolling_mean_5_on"] = (
    df.groupby("appliance")["power_on"]
    .transform(
        lambda x: x.rolling(
            window=5,
            min_periods=1
        ).mean()
    )
)

df["rolling_mean_5_on"] = (
    df["rolling_mean_5_on"].fillna(0)
)

# Model features for the next experiment
FEATURES = [
    "power_w",
    "power_lag_1",
    "rolling_mean_5_on",
    "power_change_same_state",
    "state"
]

df.to_csv(OUTPUT_PATH, index=False)

print("\nSTATE-AWARE FEATURE ENGINEERING COMPLETED")
print("=" * 60)

print("\nDataset shape:", df.shape)

print("\nModel features:")
for feature in FEATURES:
    print("-", feature)

print("\nMissing values:")
print(df[FEATURES].isnull().sum())

print("\nState transition distribution:")
print(df["state_transition"].value_counts())

print("\nSample observations:")
print(
    df[
        [
            "appliance",
            "power_w",
            "power_lag_1",
            "state_lag_1",
            "state",
            "state_transition",
            "power_change_same_state",
            "rolling_mean_5_on",
            "label",
            "scenario"
        ]
    ].head(10).to_string(index=False)
)

print("\nOutput saved to:")
print(OUTPUT_PATH)
