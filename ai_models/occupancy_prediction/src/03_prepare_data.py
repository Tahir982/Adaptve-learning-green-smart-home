
import pandas as pd
from pathlib import Path

# Define paths
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

# Load training dataset
df = pd.read_csv(DATA_DIR / "datatraining.txt")

# Convert date column into datetime
df["date"] = pd.to_datetime(df["date"])

# Sort records chronologically
df = df.sort_values("date").reset_index(drop=True)

# Define input features and target
features = [
    "Temperature",
    "Humidity",
    "Light",
    "CO2",
    "HumidityRatio"
]

target = "Occupancy"

X = df[features]
y = df[target]

# Chronological 80/20 split
split_index = int(len(df) * 0.80)

X_train = X.iloc[:split_index]
X_val = X.iloc[split_index:]

y_train = y.iloc[:split_index]
y_val = y.iloc[split_index:]

# Display results
print("\nDATA PREPARATION RESULTS")
print("-" * 40)

print("Total records:", len(df))
print("Training records:", len(X_train))
print("Validation records:", len(X_val))

print("\nTraining date range:")
print(df.iloc[:split_index]["date"].min())
print(df.iloc[:split_index]["date"].max())

print("\nValidation date range:")
print(df.iloc[split_index:]["date"].min())
print(df.iloc[split_index:]["date"].max())

print("\nTraining class distribution:")
print(y_train.value_counts())

print("\nValidation class distribution:")
print(y_val.value_counts())

print("\nFeature columns:")
print(X_train.columns.tolist())

print("\nData preparation completed.")
