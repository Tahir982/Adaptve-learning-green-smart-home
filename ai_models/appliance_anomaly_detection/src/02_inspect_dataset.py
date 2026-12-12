
import pandas as pd

path = (
    "ai_models/appliance_anomaly_detection/"
    "data/simulated_appliance_energy.csv"
)

df = pd.read_csv(path)
df["timestamp"] = pd.to_datetime(df["timestamp"])

print("DATASET QUALITY INSPECTION")
print("=" * 55)

print("\n1. Missing values:")
print(df.isnull().sum())

print("\n2. Duplicate rows:")
print(df.duplicated().sum())

print("\n3. Timestamp range:")
print("Start:", df["timestamp"].min())
print("End:", df["timestamp"].max())

print("\n4. Sampling interval:")
for appliance, group in df.groupby("appliance"):
    intervals = group["timestamp"].sort_values().diff().dropna()
    print(f"\n{appliance}")
    print(intervals.value_counts().head())

print("\n5. Operating state distribution:")
print(pd.crosstab(df["appliance"], df["state"]))

print("\n6. Zero power while appliance is ON:")
print(
    df[(df["state"] == 1) & (df["power_w"] == 0)]
    .groupby("appliance").size()
)

print("\n7. Scenario distribution by appliance:")
print(pd.crosstab(df["appliance"], df["scenario"]))

print("\n8. Normal power statistics:")
print(
    df[df["label"] == 0]
    .groupby("appliance")["power_w"]
    .describe()
)

print("\n9. First 10 observations:")
print(df.head(10).to_string(index=False))
