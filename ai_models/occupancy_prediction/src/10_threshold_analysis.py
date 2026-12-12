
import pandas as pd
from pathlib import Path

from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    confusion_matrix
)

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

features = [
    "Temperature",
    "Humidity",
    "Light",
    "CO2",
    "HumidityRatio"
]

# Load datasets
train_df = pd.read_csv(DATA_DIR / "datatraining.txt")
test_df = pd.read_csv(DATA_DIR / "datatest2.txt")

X_train = train_df[features]
y_train = train_df["Occupancy"]

X_test = test_df[features]
y_test = test_df["Occupancy"]

# Train Random Forest
model = RandomForestClassifier(
    n_estimators=300,
    class_weight="balanced",
    random_state=42,
    n_jobs=-1
)

model.fit(X_train, y_train)

# Obtain probability of occupancy
probabilities = model.predict_proba(X_test)[:, 1]

thresholds = [0.30, 0.40, 0.50, 0.60, 0.70]

results = []

for threshold in thresholds:

    predictions = (probabilities >= threshold).astype(int)

    tn, fp, fn, tp = confusion_matrix(
        y_test,
        predictions,
        labels=[0, 1]
    ).ravel()

    results.append({
        "Threshold": threshold,
        "Accuracy": accuracy_score(y_test, predictions),
        "Balanced Accuracy": balanced_accuracy_score(
            y_test, predictions
        ),
        "Precision": precision_score(
            y_test, predictions, zero_division=0
        ),
        "Recall": recall_score(
            y_test, predictions, zero_division=0
        ),
        "F1-score": f1_score(
            y_test, predictions, zero_division=0
        ),
        "False Positives": fp,
        "False Negatives": fn
    })

results_df = pd.DataFrame(results)

print("\nDECISION THRESHOLD COMPARISON")
print(results_df.round(4).to_string(index=False))

results_df.to_csv(
    DATA_DIR / "threshold_analysis_results.csv",
    index=False
)

print("\nResults saved successfully.")
