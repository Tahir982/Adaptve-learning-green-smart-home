
import pandas as pd
import joblib
import numpy as np

from pathlib import Path
from sklearn.metrics import (
    precision_recall_curve,
    confusion_matrix,
    precision_score,
    recall_score,
    f1_score
)

BASE_DIR = Path(__file__).resolve().parents[1]

DATA_PATH = BASE_DIR / "data" / "validation_state_aware.csv"
MODEL_DIR = BASE_DIR / "models"
OUTPUT_PATH = MODEL_DIR / "state_aware_thresholds.csv"

FEATURES = [
    "power_w",
    "power_lag_1",
    "rolling_mean_5_on",
    "power_change_same_state",
    "state"
]

df = pd.read_csv(DATA_PATH)

results = []

print("\nSTATE-AWARE THRESHOLD CALIBRATION")
print("=" * 65)

for appliance in ["Fan", "LED"]:

    data = df[df["appliance"] == appliance].copy()

    X = data[FEATURES]
    y_true = data["label"].to_numpy()

    model_path = MODEL_DIR / (
        f"{appliance.lower()}_state_aware_isolation_forest.pkl"
    )

    model = joblib.load(model_path)

    # Higher score means more anomalous
    scores = -model.decision_function(X)

    precision, recall, thresholds = precision_recall_curve(
        y_true, scores
    )

    # The final precision/recall point has no corresponding threshold
    f1_values = (
        2 * precision[:-1] * recall[:-1] /
        (precision[:-1] + recall[:-1] + 1e-10)
    )

    best_index = np.argmax(f1_values)
    best_threshold = thresholds[best_index]

    y_pred = (scores >= best_threshold).astype(int)

    best_precision = precision_score(
        y_true, y_pred, zero_division=0
    )
    best_recall = recall_score(
        y_true, y_pred, zero_division=0
    )
    best_f1 = f1_score(
        y_true, y_pred, zero_division=0
    )

    results.append({
        "appliance": appliance,
        "threshold": best_threshold,
        "precision": best_precision,
        "recall": best_recall,
        "f1_score": best_f1
    })

    print(f"\n{appliance}")
    print("-" * 40)
    print("Selected threshold:", best_threshold)
    print("Predicted anomalies:", y_pred.sum())
    print("Confusion matrix:")
    print(confusion_matrix(y_true, y_pred))
    print("Precision:", best_precision)
    print("Recall:", best_recall)
    print("F1-score:", best_f1)

threshold_df = pd.DataFrame(results)
threshold_df.to_csv(OUTPUT_PATH, index=False)

print("\nTHRESHOLD SUMMARY")
print(threshold_df.to_string(index=False))

print("\nThresholds saved to:")
print(OUTPUT_PATH)

print("\nCALIBRATION COMPLETED")
