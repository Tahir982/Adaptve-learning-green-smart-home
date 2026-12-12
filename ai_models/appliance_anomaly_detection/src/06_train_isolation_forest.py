
import pandas as pd
import joblib

from pathlib import Path
from sklearn.ensemble import IsolationForest
from sklearn.metrics import (
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    confusion_matrix,
    classification_report
)

BASE_DIR = Path(__file__).resolve().parents[1]

DATA_DIR = BASE_DIR / "data"
MODEL_DIR = BASE_DIR / "models"

MODEL_DIR.mkdir(parents=True, exist_ok=True)

TRAIN_PATH = DATA_DIR / "train_data.csv"
VALIDATION_PATH = DATA_DIR / "validation_data.csv"

FEATURES = [
    "power_w",
    "power_lag_1",
    "rolling_mean_5",
    "power_change",
    "state"
]

APPLIANCES = ["Fan", "LED"]

train_df = pd.read_csv(TRAIN_PATH)
validation_df = pd.read_csv(VALIDATION_PATH)

models = {}

print("\nISOLATION FOREST TRAINING")
print("=" * 65)

for appliance in APPLIANCES:

    print(f"\n{'=' * 20} {appliance.upper()} {'=' * 20}")

    # Select appliance-specific training observations
    appliance_train = train_df[
        train_df["appliance"] == appliance
    ].copy()

    # Train using normal observations only
    normal_train = appliance_train[
        appliance_train["label"] == 0
    ]

    X_train = normal_train[FEATURES]

    # Select appliance-specific validation observations
    appliance_validation = validation_df[
        validation_df["appliance"] == appliance
    ].copy()

    X_validation = appliance_validation[FEATURES]
    y_validation = appliance_validation["label"]

    # Build Isolation Forest
    model = IsolationForest(
        n_estimators=200,
        contamination="auto",
        random_state=42,
        max_samples="auto"
    )

    # Fit only on normal observations
    model.fit(X_train)

    # Predict validation anomalies
    predictions = model.predict(X_validation)

    # Isolation Forest: -1 = anomaly, 1 = normal
    y_pred = (predictions == -1).astype(int)

    # Save model
    model_path = MODEL_DIR / f"{appliance.lower()}_isolation_forest.pkl"

    joblib.dump(model, model_path)

    models[appliance] = model

    # Evaluation
    print("\nTraining observations:", len(X_train))
    print("Validation observations:", len(X_validation))
    print("Actual validation anomalies:", int(y_validation.sum()))
    print("Predicted anomalies:", int(y_pred.sum()))

    print("\nBaseline Validation Metrics")
    print("-" * 45)

    print("Accuracy:",
          round(accuracy_score(y_validation, y_pred), 4))

    print("Precision:",
          round(precision_score(y_validation, y_pred, zero_division=0), 4))

    print("Recall:",
          round(recall_score(y_validation, y_pred, zero_division=0), 4))

    print("F1-score:",
          round(f1_score(y_validation, y_pred, zero_division=0), 4))

    print("\nConfusion Matrix:")
    print(confusion_matrix(y_validation, y_pred))

    print("\nClassification Report:")
    print(classification_report(
        y_validation,
        y_pred,
        target_names=["Normal", "Anomaly"],
        zero_division=0
    ))

    print("Model saved:", model_path)

print("\nTRAINING COMPLETED")
