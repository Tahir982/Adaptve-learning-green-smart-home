
import pandas as pd

path = (
    "ai_models/appliance_anomaly_detection/"
    "data/simulated_appliance_energy.csv"
)

df = pd.read_csv(path)
df["timestamp"] = pd.to_datetime(df["timestamp"])

print("ANOMALY VALIDATION")
print("=" * 55)

for appliance, group in df.groupby("appliance", sort=False):

    group = group.reset_index(drop=True)

    print(f"\n{'=' * 20} {appliance} {'=' * 20}")

    print("\nAnomaly counts:")
    print(group["scenario"].value_counts())

    print("\nAnomaly positions across timeline:")

    anomaly_positions = group.index[group["label"] == 1]

    bins = pd.cut(
        anomaly_positions,
        bins=[-1, 1999, 3999, 5999, 7999, 9999],
        labels=[
            "0-1999",
            "2000-3999",
            "4000-5999",
            "6000-7999",
            "8000-9999"
        ]
    )

    print(pd.Series(bins).value_counts().sort_index())

    print("\nPower statistics by scenario:")
    print(
        group.groupby("scenario")["power_w"]
        .agg(["count", "mean", "min", "max"])
        .round(2)
    )

    print("\nState by scenario:")
    print(pd.crosstab(group["scenario"], group["state"]))

    print("\nUnexpected shutdown observations:")
    print(
        group[
            group["scenario"] == "unexpected_shutdown"
        ][["timestamp", "power_w", "state", "label"]]
        .head(5)
        .to_string(index=False)
    )

print("\nVALIDATION COMPLETED")
