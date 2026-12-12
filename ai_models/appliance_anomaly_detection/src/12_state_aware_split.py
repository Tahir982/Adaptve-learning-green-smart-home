
import pandas as pd
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
INPUT_PATH = BASE_DIR / "data" / "state_aware_appliance_energy.csv"

df = pd.read_csv(INPUT_PATH)
df["timestamp"] = pd.to_datetime(df["timestamp"])

train_parts = []
validation_parts = []
test_parts = []

for appliance, group in df.groupby("appliance", sort=False):

    group = group.sort_values("timestamp").reset_index(drop=True)

    total = len(group)

    train_end = int(total * 0.70)
    validation_end = int(total * 0.85)

    train_parts.append(group.iloc[:train_end])
    validation_parts.append(group.iloc[train_end:validation_end])
    test_parts.append(group.iloc[validation_end:])

train = pd.concat(train_parts).sort_values(
    ["appliance", "timestamp"]
)

validation = pd.concat(validation_parts).sort_values(
    ["appliance", "timestamp"]
)

test = pd.concat(test_parts).sort_values(
    ["appliance", "timestamp"]
)

train_path = BASE_DIR / "data" / "train_state_aware.csv"
validation_path = BASE_DIR / "data" / "validation_state_aware.csv"
test_path = BASE_DIR / "data" / "test_state_aware.csv"

train.to_csv(train_path, index=False)
validation.to_csv(validation_path, index=False)
test.to_csv(test_path, index=False)

print("\nSTATE-AWARE CHRONOLOGICAL SPLIT")
print("=" * 60)

for name, dataset in [
    ("TRAINING", train),
    ("VALIDATION", validation),
    ("TEST", test)
]:
    print(f"\n{name}")
    print("-" * 40)

    print("Total rows:", len(dataset))
    print("Normal rows:", (dataset["label"] == 0).sum())
    print("Anomaly rows:", (dataset["label"] == 1).sum())

    print("\nScenario distribution:")
    print(dataset["scenario"].value_counts())

    print("\nAppliance distribution:")
    print(dataset.groupby(
        ["appliance", "scenario"]
    ).size())

print("\nFiles saved successfully.")
print(train_path)
print(validation_path)
print(test_path)
