
import pandas as pd
from pathlib import Path

from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    balanced_accuracy_score
)

# Paths
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

# Load data
df = pd.read_csv(DATA_DIR / "datatraining.txt")
df["date"] = pd.to_datetime(df["date"])
df = df.sort_values("date").reset_index(drop=True)

# Feature groups
feature_sets = {
    "All five features": [
        "Temperature", "Humidity", "Light",
        "CO2", "HumidityRatio"
    ],

    "Top three features": [
        "Light", "CO2", "Temperature"
    ],

    "Light and CO2": [
        "Light", "CO2"
    ],

    "Without Humidity": [
        "Temperature", "Light", "CO2", "HumidityRatio"
    ],

    "Without HumidityRatio": [
        "Temperature", "Humidity", "Light", "CO2"
    ]
}

y = df["Occupancy"]

# Same chronological split
split_index = int(len(df) * 0.80)

y_train = y.iloc[:split_index]
y_val = y.iloc[split_index:]

results = []

for name, features in feature_sets.items():

    X = df[features]

    X_train = X.iloc[:split_index]
    X_val = X.iloc[split_index:]

    model = RandomForestClassifier(
        n_estimators=300,
        class_weight="balanced",
        random_state=42,
        n_jobs=-1
    )

    model.fit(X_train, y_train)

    predictions = model.predict(X_val)

    results.append({
        "Experiment": name,
        "Features": len(features),
        "Accuracy": accuracy_score(y_val, predictions),
        "Balanced Accuracy": balanced_accuracy_score(
            y_val, predictions
        ),
        "Precision": precision_score(
            y_val, predictions, zero_division=0
        ),
        "Recall": recall_score(
            y_val, predictions, zero_division=0
        ),
        "F1-score": f1_score(
            y_val, predictions, zero_division=0
        )
    })

results_df = pd.DataFrame(results)

print("\nFEATURE ABLATION RESULTS")
print(results_df.round(4).to_string(index=False))

results_df.to_csv(
    DATA_DIR / "feature_ablation_results.csv",
    index=False
)

print("\nResults saved successfully.")
