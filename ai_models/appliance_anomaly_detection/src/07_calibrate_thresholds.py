
import pandas as pd
import joblib

from pathlib import Path
from sklearn.metrics import (
    precision_recall_curve,
    confusion_matrix,
    classification_report,
    accuracy_score,
    precision_score,
    recall_score,
    f1_score
)

BASE_DIR = Path(__file__).resolve().parents[1]

VALIDATION_PATH = BASE_DIR / "data" / "validation_data.csv"
MODEL_DIR = BASE_DIR / "models"

OUTPUT_PATH = MODEL_DIR / "anomaly_thresholds.csv"

FEATURES = [
    "power_w",
    "power_lag_1",
    "rolling_mean_5",
    "power_change",
    "state"
]

validation_df = pd.read_csv(VALIDATION_PATH)

results = []

print("\nANOMALY THRESHOLD CALIBRATION")
print("=" * 65)

for appliance in ["Fan", "LED"]:

    print(f"\n{'=' * 20} {appliance.upper()} {'=' * 20}")

    model_path = MODEL_DIR / (
        "fan_isolation_forest.pkl"
        if appliance == "Fan"
        else "led_isolation_forest.pkl"
    )

    model = joblib.load(model_path)

    data = validation_df[
        validation_df["appliance"] == appliance
    ].copy()

    X = data[FEATURES]
    y_true = data["label"].astype(int)

    # Lower Isolation Forest scores indicate more anomalous data.
    anomaly_scores = -model.score_samples(X)

    # Find thresholds using validation labels only.
    precisions, recalls, thresholds = precision_recall_curve(
        y_true,
        anomaly_scores
    )

    f1_values = (
        2 * precisions[:-1] * recalls[:-1]
        / (precisions[:-1] + recalls[:-1] + 1e-10)
    )

    best_index = f1_values.argmax()
    best_threshold = thresholds[best_index]

    y_pred = (
        anomaly_scores >= best_threshold
    ).astype(int)

    print("\nSelected threshold:", round(best_threshold, 6))

    print("\nCalibrated Validation Metrics")
    print("-" * 45)

    print("Accuracy:", round(accuracy_score(y_true, y_pred), 4))
    print("Precision:", round(precision_score(y_true, y_pred, zero_division=0), 4))
    print("Recall:", round(recall_score(y_true, y_pred, zero_division=0), 4))
    print("F1-score:", round(f1_score(y_true, y_pred, zero_division=0), 4))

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

    results.append({
        "appliance": appliance,
        "threshold": best_threshold,
        "validation_f1": f1_score(y_true, y_pred, zero_division=0),
        "validation_precision": precision_score(y_true, y_pred, zero_division=0),
        "validation_recall": recall_score(y_true, y_pred, zero_division=0)
    })

results_df = pd.DataFrame(results)
results_df.to_csv(OUTPUT_PATH, index=False)

print("\nCALIBRATION COMPLETED")
print("=" * 65)
print(results_df.to_string(index=False))

print("\nThresholds saved to:")
print(OUTPUT_PATH)
