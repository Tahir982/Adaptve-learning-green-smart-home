
import pandas as pd
from pathlib import Path

# Project paths
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

# Load dataset
df = pd.read_csv(DATA_DIR / "energydata_complete.csv")

# Parse and sort chronologically
df["date"] = pd.to_datetime(df["date"])
df = df.sort_values("date").reset_index(drop=True)

# Create time-based features
df["hour"] = df["date"].dt.hour
df["day_of_week"] = df["date"].dt.day_of_week
df["is_weekend"] = (df["day_of_week"] >= 5).astype(int)

# Exclude target, timestamp, and redundant random variables
excluded_columns = [
    "Appliances",
    "date",
    "rv1",
    "rv2"
]

X = df.drop(columns=excluded_columns)
y = df["Appliances"]

# Chronological 80/20 split
split_index = int(len(df) * 0.80)

X_train = X.iloc[:split_index]
X_test = X.iloc[split_index:]

y_train = y.iloc[:split_index]
y_test = y.iloc[split_index:]

# Save prepared data
X_train.to_csv(DATA_DIR / "X_train.csv", index=False)
X_test.to_csv(DATA_DIR / "X_test.csv", index=False)
y_train.to_csv(DATA_DIR / "y_train.csv", index=False)
y_test.to_csv(DATA_DIR / "y_test.csv", index=False)

# Display split information
print("\nENERGY DEMAND DATA PREPARATION")
print("=" * 40)

print("Total observations:", len(df))
print("Training observations:", len(X_train))
print("Testing observations:", len(X_test))

print("\nTraining period:")
print(df["date"].iloc[0], "to", df["date"].iloc[split_index - 1])

print("\nTesting period:")
print(df["date"].iloc[split_index], "to", df["date"].iloc[-1])

print("\nNumber of input features:", X_train.shape[1])
print("Input features:", X_train.columns.tolist())

print("\nTraining target mean:", round(y_train.mean(), 3))
print("Testing target mean:", round(y_test.mean(), 3))

print("\nPrepared data saved successfully.")
