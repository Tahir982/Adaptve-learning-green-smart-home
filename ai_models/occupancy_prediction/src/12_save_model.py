
import pandas as pd
import joblib

from pathlib import Path
from sklearn.ensemble import RandomForestClassifier

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
MODEL_DIR = BASE_DIR / "models"

MODEL_DIR.mkdir(parents=True, exist_ok=True)

features = [
    "Temperature",
    "Humidity",
    "Light",
    "CO2",
    "HumidityRatio"
]

# Load complete training dataset
df = pd.read_csv(DATA_DIR / "datatraining.txt")

X = df[features]
y = df["Occupancy"]

# Train final model on all available training observations
model = RandomForestClassifier(
    n_estimators=300,
    class_weight="balanced",
    random_state=42,
    n_jobs=-1
)

model.fit(X, y)

# Save model and its configuration together
model_artifact = {
    "model": model,
    "features": features,
    "threshold": 0.60,
    "model_name": "Random Forest",
    "n_estimators": 300,
    "random_state": 42
}

model_path = MODEL_DIR / "occupancy_random_forest.pkl"

joblib.dump(model_artifact, model_path)

print("Model saved successfully.")
print("Model path:", model_path)
print("Training observations:", len(X))
print("Features:", features)
print("Decision threshold:", 0.60)
