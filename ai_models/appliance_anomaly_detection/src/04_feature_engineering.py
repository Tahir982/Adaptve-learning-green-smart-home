
import pandas as pd
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]

INPUT_PATH = BASE_DIR / "data" / "simulated_appliance_energy.csv"
OUTPUT_PATH = BASE_DIR / "data" / "engineered_appliance_energy.csv"

df = pd.read_csv(INPUT_PATH)
df["timestamp"] = pd.to_datetime(df["timestamp"])

df = df.sort_values(
    ["appliance", "timestamp"]
).reset_index(drop=True)

# Calculate features independently for each appliance
grouped = df.groupby("appliance")["power_w"]

df["power_lag_1"] = grouped.shift(1)

df["rolling_mean_5"] = grouped.transform(
    lambda x: x.rolling(window=5, min_periods=1).mean()
)

df["power_change"] = df["power_w"] - df["power_lag_1"]

# First observation has no previous reading
df["power_lag_1"] = df["power_lag_1"].fillna(df["power_w"])
df["power_change"] = df["power_change"].fillna(0)

# Save engineered dataset
df.to_csv(OUTPUT_PATH, index=False)

FEATURES = [
    "power_w",
    "power_lag_1",
    "rolling_mean_5",
    "power_change",
    "state"
]

print("\nFEATURE ENGINEERING COMPLETED")
print("=" * 55)

print("\nDataset shape:", df.shape)

print("\nModel input features:")
for feature in FEATURES:
    print("-", feature)

print("\nMissing values in features:")
print(df[FEATURES].isnull().sum())

print("\nSample engineered observations:")
print(
    df[
        ["appliance", "power_w", "power_lag_1",
         "rolling_mean_5", "power_change",
         "state", "label", "scenario"]
    ].head(10).to_string(index=False)
)

print("\nEngineered dataset saved to:")
print(OUTPUT_PATH)
