
import pandas as pd
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]

INPUT_PATH = BASE_DIR / "data" / "engineered_appliance_energy.csv"

TRAIN_PATH = BASE_DIR / "data" / "train_data.csv"
VALIDATION_PATH = BASE_DIR / "data" / "validation_data.csv"
TEST_PATH = BASE_DIR / "data" / "test_data.csv"

df = pd.read_csv(INPUT_PATH)
df["timestamp"] = pd.to_datetime(df["timestamp"])

df = df.sort_values(
    ["appliance", "timestamp"]
).reset_index(drop=True)

train_parts = []
validation_parts = []
test_parts = []

for appliance, group in df.groupby("appliance"):

    group = group.reset_index(drop=True)

    total = len(group)

    train_end = int(total * 0.70)
    validation_end = int(total * 0.85)

    train_parts.append(group.iloc[:train_end])
    validation_parts.append(
        group.iloc[train_end:validation_end]
    )
    test_parts.append(group.iloc[validation_end:])

train_df = pd.concat(train_parts).reset_index(drop=True)
validation_df = pd.concat(validation_parts).reset_index(drop=True)
test_df = pd.concat(test_parts).reset_index(drop=True)

train_df.to_csv(TRAIN_PATH, index=False)
validation_df.to_csv(VALIDATION_PATH, index=False)
test_df.to_csv(TEST_PATH, index=False)


def show_split(name, data):

    print(f"\n{name}")
    print("=" * 55)

    print("Total observations:", len(data))

    print("\nObservations by appliance:")
    print(data["appliance"].value_counts())

    print("\nScenario distribution:")
    print(data["scenario"].value_counts())

    print("\nLabel distribution:")
    print(data["label"].value_counts())


print("\nCHRONOLOGICAL SPLITTING COMPLETED")

show_split("TRAINING DATA", train_df)
show_split("VALIDATION DATA", validation_df)
show_split("TEST DATA", test_df)

print("\nSaved files:")
print(TRAIN_PATH)
print(VALIDATION_PATH)
print(TEST_PATH)
