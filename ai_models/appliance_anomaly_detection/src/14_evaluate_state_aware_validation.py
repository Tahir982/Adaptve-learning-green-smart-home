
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

DATA_PATH = BASE_DIR / "data" / "validation_state_aware.csv"
MODEL_DIR = BASE_DIR / "models"

FEATURES = [
    "power_w",
    "power_lag_1",
    "rolling_mean_5_on",
    "power_change_same_state",
    "state"
]

df = pd.read_csv(DATA_PATH)

print("\nSTATE-AWARE VALIDATION EVALUATION")
print("=" * 65)

for appliance in ["Fan", "LED"]:

    data = df[df["appliance"] == appliance].copy()

    X = data[FEATURES]
    y_true = data["label"]

    model_path = MODEL_DIR / (
        f"{appliance.lower()}_state_aware_isolation_forest.pkl"
    )

    model = joblib.load(model_path)

    predictions = model.predict(X)

    # Isolation Forest: -1 = anomaly, 1 = normal
    y_pred = (predictions == -1).astype(int)

    # Higher score means more anomalous
    scores = -model.decision_function(X)

    print(f"\n{appliance}")
    print("-" * 65)

    print("Actual anomalies:", y_true.sum())
    print("Predicted anomalies:", y_pred.sum())

    print("\nConfusion Matrix:")
    print(confusion_matrix(y_true, y_pred))

    print("\nClassification Report:")
    print(classification_report(
        y_true,
        y_pred,
        zero_division=0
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

print("\nVALIDATION EVALUATION COMPLETED")
