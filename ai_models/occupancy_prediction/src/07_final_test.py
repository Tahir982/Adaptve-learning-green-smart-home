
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

# Load original training dataset
train_df = pd.read_csv(DATA_DIR / "datatraining.txt")
train_df["date"] = pd.to_datetime(train_df["date"])
train_df = train_df.sort_values("date").reset_index(drop=True)

# Load independent final test dataset
test_df = pd.read_csv(DATA_DIR / "datatest2.txt")
test_df["date"] = pd.to_datetime(test_df["date"])
test_df = test_df.sort_values("date").reset_index(drop=True)

# Define feature configurations
feature_sets = {
    "All five features": [
        "Temperature", "Humidity", "Light",
        "CO2", "HumidityRatio"
    ],
    "Light and CO2": [
        "Light", "CO2"
    ]
}

y_train = train_df["Occupancy"]
y_test = test_df["Occupancy"]

results = []

for name, features in feature_sets.items():

    X_train = train_df[features]
    X_test = test_df[features]

    model = RandomForestClassifier(
        n_estimators=300,
        class_weight="balanced",
        random_state=42,
        n_jobs=-1
    )

    model.fit(X_train, y_train)
    predictions = model.predict(X_test)

    results.append({
        "Model": name,
        "Accuracy": accuracy_score(y_test, predictions),
        "Balanced Accuracy": balanced_accuracy_score(y_test, predictions),
        "Precision": precision_score(y_test, predictions, zero_division=0),
        "Recall": recall_score(y_test, predictions, zero_division=0),
        "F1-score": f1_score(y_test, predictions, zero_division=0)
    })

    print(f"\n{'=' * 50}")
    print(f"MODEL: {name}")
    print("=" * 50)

    print("\nConfusion Matrix:")
    print(confusion_matrix(y_test, predictions))

    print("\nClassification Report:")
    print(classification_report(
        y_test, predictions,
        target_names=["Unoccupied", "Occupied"],
        zero_division=0
    ))

results_df = pd.DataFrame(results)

print("\nFINAL INDEPENDENT TEST RESULTS")
print(results_df.round(4).to_string(index=False))

results_df.to_csv(
    DATA_DIR / "final_test_results.csv",
    index=False
)

print("\nResults saved successfully.")
