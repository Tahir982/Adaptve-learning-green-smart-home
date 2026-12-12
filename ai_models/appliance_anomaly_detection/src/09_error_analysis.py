
import pandas as pd
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]

INPUT_PATH = BASE_DIR / "data" / "test_predictions.csv"
OUTPUT_PATH = BASE_DIR / "data" / "error_analysis.csv"

df = pd.read_csv(INPUT_PATH)

print("\nANOMALY DETECTION ERROR ANALYSIS")
print("=" * 65)

all_errors = []

for appliance in ["Fan", "LED"]:

    data = df[df["appliance"] == appliance].copy()

    false_positives = data[
        (data["label"] == 0) &
        (data["predicted_label"] == 1)
    ].copy()

    false_negatives = data[
        (data["label"] == 1) &
        (data["predicted_label"] == 0)
    ].copy()

    true_positives = data[
        (data["label"] == 1) &
        (data["predicted_label"] == 1)
    ].copy()

    print(f"\n{'=' * 20} {appliance.upper()} {'=' * 20}")

    print("\nFalse positives:", len(false_positives))
    print("False negatives:", len(false_negatives))
    print("True positives:", len(true_positives))

    print("\nFalse Positive Feature Statistics:")
    if len(false_positives) > 0:
        print(
            false_positives[
                ["power_w", "power_lag_1",
                 "rolling_mean_5", "power_change", "state",
                 "anomaly_score"]
            ].describe().round(3)
        )

    print("\nFalse Negative Observations:")
    if len(false_negatives) > 0:
        print(
            false_negatives[
                ["timestamp", "power_w", "power_lag_1",
                 "rolling_mean_5", "power_change",
                 "state", "scenario", "anomaly_score"]
            ].to_string(index=False)
        )
    else:
        print("No false negatives.")

    print("\nFalse Positive Scenario Distribution:")
    if len(false_positives) > 0:
        print(false_positives["scenario"].value_counts())

    false_positives["error_type"] = "false_positive"
    false_negatives["error_type"] = "false_negative"

    all_errors.append(false_positives)
    all_errors.append(false_negatives)

errors_df = pd.concat(all_errors, ignore_index=True)

errors_df.to_csv(OUTPUT_PATH, index=False)

print("\nERROR ANALYSIS COMPLETED")
print("=" * 65)

print("Total classification errors:", len(errors_df))
print("Saved to:", OUTPUT_PATH)
