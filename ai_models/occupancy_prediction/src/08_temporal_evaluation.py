
import pandas as pd
from pathlib import Path

from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    confusion_matrix,
    classification_report
)

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

# Load training data
train_df = pd.read_csv(DATA_DIR / "datatraining.txt")
train_df["date"] = pd.to_datetime(train_df["date"])
train_df = train_df.sort_values("date").reset_index(drop=True)

# Load earlier-period evaluation data
test_df = pd.read_csv(DATA_DIR / "datatest.txt")
test_df["date"] = pd.to_datetime(test_df["date"])
test_df = test_df.sort_values("date").reset_index(drop=True)

features = [
    "Temperature",
    "Humidity",
    "Light",
    "CO2",
    "HumidityRatio"
]

X_train = train_df[features]
y_train = train_df["Occupancy"]

X_test = test_df[features]
y_test = test_df["Occupancy"]

model = RandomForestClassifier(
    n_estimators=300,
    class_weight="balanced",
    random_state=42,
    n_jobs=-1
)

model.fit(X_train, y_train)
predictions = model.predict(X_test)

print("\nTEMPORAL EVALUATION: EARLIER PERIOD")
print("=" * 50)

print("Training period:")
print(train_df["date"].min(), "to", train_df["date"].max())

print("\nEvaluation period:")
print(test_df["date"].min(), "to", test_df["date"].max())

print("\nConfusion Matrix:")
print(confusion_matrix(y_test, predictions))

print("\nClassification Report:")
print(classification_report(
    y_test,
    predictions,
    target_names=["Unoccupied", "Occupied"],
    zero_division=0
))

print("\nSUMMARY METRICS")
print("Accuracy:", round(accuracy_score(y_test, predictions), 4))
print("Balanced Accuracy:", round(
    balanced_accuracy_score(y_test, predictions), 4
))
print("Precision:", round(
    precision_score(y_test, predictions, zero_division=0), 4
))
print("Recall:", round(
    recall_score(y_test, predictions, zero_division=0), 4
))
print("F1-score:", round(
    f1_score(y_test, predictions, zero_division=0), 4
))
