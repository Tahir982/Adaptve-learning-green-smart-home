
import pandas as pd
import joblib

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]

DATA_PATH = BASE_DIR / "data" / "validation_data.csv"
THRESHOLD_PATH = BASE_DIR / "models" / "anomaly_thresholds.csv"
MODEL_DIR = BASE_DIR / "models"

FEATURES = [
    "power_w",
    "power_lag_1",
    "rolling_mean_5",
    "power_change",
    "state"
]

df = pd.read_csv(DATA_PATH)
thresholds = pd.read_csv(THRESHOLD_PATH)

print("\nVALIDATION ANOMALY SCORE ANALYSIS")
print("=" * 65)

for appliance in ["Fan", "LED"]:

    print(f"\n{'=' * 20} {appliance.upper()} {'=' * 20}")

    model_name = (
        "fan_isolation_forest.pkl"
        if appliance == "Fan"
        else "led_isolation_forest.pkl"
    )

    model = joblib.load(MODEL_DIR / model_name)

    threshold = thresholds.loc[
        thresholds["appliance"] == appliance,
        "threshold"
    ].iloc[0]

    data = df[df["appliance"] == appliance].copy()

    data["anomaly_score"] = -model.score_samples(
        data[FEATURES]
    )

    print("\nSelected threshold:", round(threshold, 6))

    print("\nScore statistics by scenario:")

    print(
        data.groupby("scenario")["anomaly_score"]
        .agg(["count", "mean", "min", "max"])
        .round(5)
    )

    print("\nNormal observations with highest anomaly scores:")

    normal = data[data["label"] == 0]

    print(
        normal.nlargest(10, "anomaly_score")[
            ["timestamp", "power_w", "power_lag_1",
             "rolling_mean_5", "power_change",
             "state", "anomaly_score"]
        ].to_string(index=False)
    )

    print("\nActual anomalies with lowest anomaly scores:")

    anomalies = data[data["label"] == 1]

    print(
        anomalies.nsmallest(10, "anomaly_score")[
            ["timestamp", "power_w", "power_lag_1",
             "rolling_mean_5", "power_change",
             "state", "scenario", "anomaly_score"]
        ].to_string(index=False)
    )

print("\nVALIDATION SCORE ANALYSIS COMPLETED")
