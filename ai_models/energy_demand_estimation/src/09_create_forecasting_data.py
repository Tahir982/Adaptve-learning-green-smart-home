
import pandas as pd
import numpy as np
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

df = pd.read_csv(DATA_DIR / "energydata_complete.csv")

df["date"] = pd.to_datetime(df["date"])
df = df.sort_values("date").reset_index(drop=True)

# Predict consumption in the next 10-minute interval.
df["target_next_10min"] = df["Appliances"].shift(-1)

# Current and historical energy readings.
df["energy_current"] = df["Appliances"]

for lag in [1, 2, 3, 6]:
    df[f"energy_lag_{lag}"] = df["Appliances"].shift(lag)

# Rolling averages include the current reading.
df["energy_rolling_mean_3"] = (
    df["Appliances"].rolling(3).mean()
)

df["energy_rolling_mean_6"] = (
    df["Appliances"].rolling(6).mean()
)

# Features for the next prediction interval.
next_time = df["date"] + pd.Timedelta(minutes=10)

minutes = (
    next_time.dt.hour * 60
    + next_time.dt.minute
)

df["time_sin"] = np.sin(2 * np.pi * minutes / 1440)
df["time_cos"] = np.cos(2 * np.pi * minutes / 1440)

df["next_day_of_week"] = next_time.dt.day_of_week
df["next_is_weekend"] = (
    next_time.dt.day_of_week >= 5
).astype(int)

# Current environmental readings.
environment_features = [
    col for col in df.columns
    if col.startswith("T") or col.startswith("RH_")
]

history_features = [
    "energy_current",
    "energy_lag_1",
    "energy_lag_2",
    "energy_lag_3",
    "energy_lag_6",
    "energy_rolling_mean_3",
    "energy_rolling_mean_6",
    "time_sin",
    "time_cos",
    "next_day_of_week",
    "next_is_weekend"
]

feature_sets = {
    "history_only": history_features,
    "history_plus_environment": (
        history_features + environment_features
    )
}

df = df.dropna().reset_index(drop=True)

# Chronological 70/15/15 split.
n = len(df)

train_end = int(n * 0.70)
val_end = int(n * 0.85)

for name, features in feature_sets.items():

    df.iloc[:train_end][features].to_csv(
        DATA_DIR / f"{name}_X_train.csv",
        index=False
    )

    df.iloc[train_end:val_end][features].to_csv(
        DATA_DIR / f"{name}_X_val.csv",
        index=False
    )

    df.iloc[val_end:][features].to_csv(
        DATA_DIR / f"{name}_X_test.csv",
        index=False
    )

# Save targets.
for name, start, end in [
    ("train", 0, train_end),
    ("val", train_end, val_end),
    ("test", val_end, n)
]:
    df.iloc[start:end][["target_next_10min"]].to_csv(
        DATA_DIR / f"forecast_y_{name}.csv",
        index=False
    )

print("\nCORRECTED FORECASTING DATASET")
print("=" * 60)

print("Total observations:", n)
print("Training:", train_end)
print("Validation:", val_end - train_end)
print("Testing:", n - val_end)

print("\nPrediction horizon: 10 minutes")

for name, features in feature_sets.items():
    print(f"{name}: {len(features)} features")

print("\nTraining period:")
print(df.iloc[0]["date"], "to",
      df.iloc[train_end - 1]["date"])

print("\nValidation period:")
print(df.iloc[train_end]["date"], "to",
      df.iloc[val_end - 1]["date"])

print("\nTesting period:")
print(df.iloc[val_end]["date"], "to",
      df.iloc[-1]["date"])

print("\nDataset files saved successfully.")
