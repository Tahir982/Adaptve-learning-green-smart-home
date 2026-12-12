
import pandas as pd
from pathlib import Path

# Project paths
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

# Load dataset
df = pd.read_csv(DATA_DIR / "energydata_complete.csv")

# Parse date
df["date"] = pd.to_datetime(df["date"])
df = df.sort_values("date").reset_index(drop=True)

print("\nENERGY DEMAND FEATURE ANALYSIS")
print("=" * 45)

# 1. Date information
print("\n1. Dataset Time Period")
print("Start:", df["date"].min())
print("End:", df["date"].max())

print("\n2. Time Interval Distribution")
print(df["date"].diff().value_counts().head())

# 2. Check random variables
print("\n3. Random Variable Check")
print("Are rv1 and rv2 identical?", df["rv1"].equals(df["rv2"]))

# 3. Correlation with target
print("\n4. Feature Correlation With Appliances")

correlations = (
    df.select_dtypes(include="number")
    .corr()["Appliances"]
    .drop("Appliances")
    .sort_values(key=abs, ascending=False)
)

print(correlations.round(4).to_string())

# 4. Strongest positive and negative relationships
print("\n5. Strongest Positive Relationships")
print(correlations.sort_values(ascending=False).head(10).round(4))

print("\n6. Strongest Negative Relationships")
print(correlations.sort_values().head(10).round(4))

# 5. Target distribution
print("\n7. Appliances Consumption Distribution")
print("Mean:", round(df["Appliances"].mean(), 3))
print("Median:", round(df["Appliances"].median(), 3))
print("Standard Deviation:", round(df["Appliances"].std(), 3))
print("Skewness:", round(df["Appliances"].skew(), 3))

# 6. Check whether the date intervals are consistent
intervals = df["date"].diff().dropna()

print("\n8. Most Common Recording Interval")
print("Most common interval:", intervals.mode().iloc[0])
print("Number of different intervals:", intervals.nunique())

print("\nFeature analysis completed.")
