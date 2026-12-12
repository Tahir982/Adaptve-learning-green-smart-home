
import pandas as pd
import joblib

from pathlib import Path
from sklearn.metrics import (
    confusion_matrix,
    classification_report,
    precision_score,
    recall_score,
    f1_score,
    roc_auc_score,
    average_precision_score
)

BASE_DIR = Path(__file__).resolve().parents[1]

DATA_PATH = BASE_DIR / "data" / "test_state_aware.csv"
MODEL_DIR = BASE_DIR / "models"
PREDICTIONS_PATH = BASE_DIR / "data" / "test_state_aware_predictions.csv"

FEATURES = [
    "power_w",
    "power_lag_1",
    "rolling_mean_5_on",
    "power_change_same_state",
    "state"
]

df = pd.read_csv(DATA_PATH)
thresholds = pd.read_csv(
    MODEL_DIR / "state_aware_thresholds.csv"
)

all_predictions = []

print("\nSTATE-AWARE TEST EVALUATION")
print("=" * 65)

for appliance in ["Fan", "LED"]:

    data = df[df["appliance"] == appliance].copy()

    X = data[FEATURES]
    y_true = data["label"]

    model_path = MODEL_DIR / (
        f"{appliance.lower()}_state_aware_isolation_forest.pkl"
    )

    model = joblib.load(model_path)

    threshold = thresholds.loc[
        thresholds["appliance"] == appliance,
        "threshold"
    ].iloc[0]

    scores = -model.decision_function(X)
    y_pred = (scores >= threshold).astype(int)

    data["anomaly_score"] = scores
    data["predicted_anomaly"] = y_pred
    all_predictions.append(data)

    print(f"\n{appliance}")
    print("-" * 65)

    print("Selected threshold:", threshold)
    print("Actual anomalies:", y_true.sum())
    print("Predicted anomalies:", y_pred.sum())

    print("\nConfusion Matrix:")
    print(confusion_matrix(y_true, y_pred))

    print("\nClassification Report:")
    print(classification_report(
        y_true, y_pred, zero_division=0
    ))

    print("Precision:", precision_score(
        y_true, y_pred, zero_division=0
    ))

    print("Recall:", recall_score(
        y_true, y_pred, zero_division=0
    ))

    print("F1-score:", f1_score(
        y_true, y_pred, zero_division=0
    ))

    print("ROC-AUC:", roc_auc_score(y_true, scores))
    print("PR-AUC:", average_precision_score(y_true, scores))

    print("\nDetection by scenario:")

    scenario_results = data[data["label"] == 1].groupby(
        "scenario"
    ).agg(
        actual=("label", "size"),
        detected=("predicted_anomaly", "sum")
    )

    scenario_results["detection_rate"] = (
        scenario_results["detected"] /
        scenario_results["actual"]
    )

    print(scenario_results)

predictions = pd.concat(
    all_predictions,
    ignore_index=True
)

predictions.to_csv(PREDICTIONS_PATH, index=False)

print("\nPredictions saved to:")
print(PREDICTIONS_PATH)

print("\nTEST EVALUATION COMPLETED")
