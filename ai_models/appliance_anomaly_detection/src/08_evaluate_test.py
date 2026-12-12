
import pandas as pd
import joblib

from pathlib import Path
from sklearn.metrics import (
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    confusion_matrix,
    classification_report,
    roc_auc_score,
    average_precision_score
)

BASE_DIR = Path(__file__).resolve().parents[1]

TEST_PATH = BASE_DIR / "data" / "test_data.csv"
THRESHOLD_PATH = BASE_DIR / "models" / "anomaly_thresholds.csv"
MODEL_DIR = BASE_DIR / "models"

PREDICTIONS_PATH = BASE_DIR / "data" / "test_predictions.csv"

FEATURES = [
    "power_w",
    "power_lag_1",
    "rolling_mean_5",
    "power_change",
    "state"
]

test_df = pd.read_csv(TEST_PATH)
thresholds_df = pd.read_csv(THRESHOLD_PATH)

all_predictions = []

print("\nFINAL TEST EVALUATION")
print("=" * 65)

for appliance in ["Fan", "LED"]:

    print(f"\n{'=' * 20} {appliance.upper()} {'=' * 20}")

    model_path = MODEL_DIR / (
        "fan_isolation_forest.pkl"
        if appliance == "Fan"
        else "led_isolation_forest.pkl"
    )

    model = joblib.load(model_path)

    threshold = thresholds_df.loc[
        thresholds_df["appliance"] == appliance,
        "threshold"
    ].iloc[0]

    data = test_df[
        test_df["appliance"] == appliance
    ].copy()

    X = data[FEATURES]
    y_true = data["label"].astype(int)

    # Higher scores indicate greater anomaly likelihood.
    anomaly_scores = -model.score_samples(X)

    y_pred = (
        anomaly_scores >= threshold
    ).astype(int)

    data["anomaly_score"] = anomaly_scores
    data["predicted_label"] = y_pred
    data["threshold_used"] = threshold

    all_predictions.append(data)

    print("\nThreshold used:", round(threshold, 6))
    print("Test observations:", len(data))
    print("Actual anomalies:", int(y_true.sum()))
    print("Predicted anomalies:", int(y_pred.sum()))

    print("\nTest Metrics")
    print("-" * 45)

    print("Accuracy:", round(accuracy_score(y_true, y_pred), 4))
    print("Precision:", round(precision_score(y_true, y_pred, zero_division=0), 4))
    print("Recall:", round(recall_score(y_true, y_pred, zero_division=0), 4))
    print("F1-score:", round(f1_score(y_true, y_pred, zero_division=0), 4))

    print("ROC-AUC:", round(roc_auc_score(y_true, anomaly_scores), 4))
    print("PR-AUC:", round(average_precision_score(y_true, anomaly_scores), 4))

    print("\nConfusion Matrix:")
    print(confusion_matrix(y_true, y_pred))

    print("\nClassification Report:")
    print(
        classification_report(
            y_true,
            y_pred,
            target_names=["Normal", "Anomaly"],
            zero_division=0
        )
    )

    print("\nDetection by anomaly scenario:")

    anomaly_data = data[data["label"] == 1]

    if len(anomaly_data) > 0:
        scenario_results = (
            anomaly_data.groupby("scenario")
            .agg(
                actual=("label", "count"),
                detected=("predicted_label", "sum")
            )
        )

        scenario_results["detection_rate"] = (
            scenario_results["detected"]
            / scenario_results["actual"]
        )

        print(scenario_results)
    else:
        print("No anomalies in this appliance's test data.")

# Save all predictions for further analysis.
predictions_df = pd.concat(
    all_predictions,
    ignore_index=True
)

predictions_df.to_csv(PREDICTIONS_PATH, index=False)

print("\nTEST EVALUATION COMPLETED")
print("=" * 65)

print("Predictions saved to:")
print(PREDICTIONS_PATH)
