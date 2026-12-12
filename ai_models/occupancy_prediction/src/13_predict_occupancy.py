
import pandas as pd
import joblib
from pathlib import Path

# Project paths
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
MODEL_DIR = BASE_DIR / "models"

# Load saved model artifact
model_path = MODEL_DIR / "occupancy_random_forest.pkl"
artifact = joblib.load(model_path)

model = artifact["model"]
features = artifact["features"]
threshold = artifact["threshold"]

# Load one sample observation for testing
df = pd.read_csv(DATA_DIR / "datatest2.txt")
sample = df[features].iloc[[0]]

# Predict occupancy probability
probabilities = model.predict_proba(sample)[0]
occupied_index = list(model.classes_).index(1)
occupancy_probability = probabilities[occupied_index]

# Apply saved decision threshold
if occupancy_probability >= threshold:
    prediction = "Occupied"
else:
    prediction = "Unoccupied"

# Display results
print("\nOCCUPANCY PREDICTION")
print("--------------------")
print("Input features:")
print(sample.to_string(index=False))
print(f"\nOccupied probability: {occupancy_probability:.4f}")
print(f"Decision threshold: {threshold}")
print(f"Predicted occupancy: {prediction}")
print(f"Actual occupancy: {df['Occupancy'].iloc[0]}")
