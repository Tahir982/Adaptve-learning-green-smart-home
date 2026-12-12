
import pandas as pd
import joblib

from pathlib import Path
from sklearn.metrics import (
    confusion_matrix,
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    roc_auc_score,
    average_precision_score
)

BASE_DIR = Path(__file__).resolve().parents[1]

DATA_PATH = (
    BASE_DIR / "data" /
    "independent_state_aware_features.csv"
)

THRESHOLD_PATH = (
    BASE_DIR / "models" /
    "state_aware_thresholds.csv"
)

MODEL_DIR = BASE_DIR / "models"

PREDICTIONS_PATH = (
    BASE_DIR / "data" /
    "independent_state_aware_predictions.csv"
)

SUMMARY_PATH = (
    BASE_DIR / "data" /
    "independent_evaluation_summary.csv"
)

FEATURES = [
    "power_w",
    "power_lag_1",
    "rolling_mean_5_on",
    "power_change_same_state",
    "state"
]

APPLIANCES = ["Fan", "LED"]


# --------------------------------------------------
# 1. LOAD DATA AND FROZEN THRESHOLDS
# --------------------------------------------------

df = pd.read_csv(DATA_PATH)
thresholds = pd.read_csv(THRESHOLD_PATH)

required_columns = FEATURES + [
    "appliance",
    "label",
    "scenario"
]

missing_columns = [
    col for col in required_columns
    if col not in df.columns
]

if missing_columns:
    raise ValueError(
        f"Missing dataset columns: {missing_columns}"
    )

if not {"appliance", "threshold"}.issubset(
    thresholds.columns
):
    raise ValueError(
        "Threshold file must contain "
        "'appliance' and 'threshold' columns. "
        f"Found: {thresholds.columns.tolist()}"
    )

threshold_map = dict(
    zip(
        thresholds["appliance"],
        thresholds["threshold"]
    )
)

all_predictions = []
summary_results = []


# --------------------------------------------------
# 2. EVALUATE EACH APPLIANCE
# --------------------------------------------------

print("\nINDEPENDENT SYNTHETIC EVALUATION")
print("=" * 70)

for appliance in APPLIANCES:

    print(f"\n{'=' * 70}")
    print(f"APPLIANCE: {appliance}")
    print("=" * 70)

    appliance_df = (
        df[df["appliance"] == appliance]
        .copy()
        .reset_index(drop=True)
    )

    X = appliance_df[FEATURES]
    y_true = appliance_df["label"].astype(int)

    model_path = (
        MODEL_DIR /
        f"{appliance.lower()}_state_aware_isolation_forest.pkl"
    )

    model = joblib.load(model_path)

    # Verify model feature order when available
    if hasattr(model, "feature_names_in_"):
        if list(model.feature_names_in_) != FEATURES:
            raise ValueError(
                f"{appliance}: Model feature order mismatch."
            )

    # Use the threshold selected previously on validation data
    threshold = float(threshold_map[appliance])

    # Higher score means more anomalous
    anomaly_scores = -model.decision_function(X)

    # Apply frozen threshold without recalibration
    y_pred = (
        anomaly_scores >= threshold
    ).astype(int)

    # Confusion matrix
    tn, fp, fn, tp = confusion_matrix(
        y_true,
        y_pred,
        labels=[0, 1]
    ).ravel()

    accuracy = accuracy_score(y_true, y_pred)
    precision = precision_score(
        y_true, y_pred, zero_division=0
    )
    recall = recall_score(
        y_true, y_pred, zero_division=0
    )
    f1 = f1_score(
        y_true, y_pred, zero_division=0
    )

    roc_auc = roc_auc_score(
        y_true, anomaly_scores
    )

    pr_auc = average_precision_score(
        y_true, anomaly_scores
    )

    false_positive_rate = (
        fp / (fp + tn)
        if (fp + tn) > 0 else 0
    )

    # Store predictions
    appliance_df["anomaly_score"] = anomaly_scores
    appliance_df["predicted_anomaly"] = y_pred

    all_predictions.append(appliance_df)

    # Print metrics
    print(f"Observations: {len(appliance_df)}")
    print(f"Actual anomalies: {int(y_true.sum())}")
    print(f"Predicted anomalies: {int(y_pred.sum())}")
    print(f"Frozen threshold: {threshold:.6f}")

    print("\nCONFUSION MATRIX")
    print("                  Predicted Normal  Predicted Anomaly")
    print(f"Actual Normal       {tn:8d}          {fp:8d}")
    print(f"Actual Anomaly      {fn:8d}          {tp:8d}")

    print("\nPERFORMANCE METRICS")
    print(f"Accuracy:            {accuracy:.4f}")
    print(f"Precision:           {precision:.4f}")
    print(f"Recall:              {recall:.4f}")
    print(f"F1-score:            {f1:.4f}")
    print(f"ROC-AUC:             {roc_auc:.4f}")
    print(f"PR-AUC:              {pr_auc:.4f}")
    print(f"False Positive Rate: {false_positive_rate:.4f}")

    # Scenario-wise detection
    print("\nSCENARIO DETECTION")

    scenario_results = []

    for scenario in sorted(
        appliance_df["scenario"].unique()
    ):

        scenario_df = appliance_df[
            appliance_df["scenario"] == scenario
        ]

        actual_count = len(scenario_df)

        detected_count = int(
            scenario_df["predicted_anomaly"].sum()
        )

        detection_rate = (
            detected_count / actual_count
            if actual_count > 0 else 0
        )

        print(
            f"{scenario:25s} "
            f"{detected_count:4d}/{actual_count:<4d} "
            f"Detection: {detection_rate:.2%}"
        )

        scenario_results.append({
            "scenario": scenario,
            "actual": actual_count,
            "detected": detected_count,
            "detection_rate": detection_rate
        })

    summary_results.append({
        "appliance": appliance,
        "observations": len(appliance_df),
        "actual_anomalies": int(y_true.sum()),
        "predicted_anomalies": int(y_pred.sum()),
        "threshold": threshold,
        "TN": tn,
        "FP": fp,
        "FN": fn,
        "TP": tp,
        "accuracy": accuracy,
        "precision": precision,
        "recall": recall,
        "f1_score": f1,
        "roc_auc": roc_auc,
        "pr_auc": pr_auc,
        "false_positive_rate": false_positive_rate
    })


# --------------------------------------------------
# 3. SAVE RESULTS
# --------------------------------------------------

predictions_df = pd.concat(
    all_predictions,
    ignore_index=True
)

summary_df = pd.DataFrame(summary_results)

predictions_df.to_csv(
    PREDICTIONS_PATH,
    index=False
)

summary_df.to_csv(
    SUMMARY_PATH,
    index=False
)


# --------------------------------------------------
# 4. FINAL SUMMARY
# --------------------------------------------------

 
print(
    summary_df[
        [
            "appliance",
            "actual_anomalies",
            "predicted_anomalies",
            "precision",
            "recall",
            "f1_score",
            "roc_auc",
            "pr_auc",
            "false_positive_rate"
        ]
    ].to_string(index=False)
)

print("\nFiles saved:")
print(PREDICTIONS_PATH)
print(SUMMARY_PATH)

print("\nIndependent evaluation completed.")
