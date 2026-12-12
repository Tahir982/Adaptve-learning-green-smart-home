
import pandas as pd
import joblib

from pathlib import Path
from sklearn.ensemble import IsolationForest

BASE_DIR = Path(__file__).resolve().parents[1]

DATA_PATH = BASE_DIR / "data" / "train_state_aware.csv"
MODEL_DIR = BASE_DIR / "models"

MODEL_DIR.mkdir(parents=True, exist_ok=True)

FEATURES = [
    "power_w",
    "power_lag_1",
    "rolling_mean_5_on",
    "power_change_same_state",
    "state"
]

df = pd.read_csv(DATA_PATH)

print("\nSTATE-AWARE ISOLATION FOREST TRAINING")
print("=" * 60)

for appliance in ["Fan", "LED"]:

    appliance_data = df[
        (df["appliance"] == appliance) &
        (df["label"] == 0)
    ].copy()

    X_train = appliance_data[FEATURES]

    model = IsolationForest(
        n_estimators=200,
        contamination="auto",
        random_state=42,
        max_samples="auto"
    )

    model.fit(X_train)

    model_path = MODEL_DIR / (
        f"{appliance.lower()}_state_aware_isolation_forest.pkl"
    )

    joblib.dump(model, model_path)

    print(f"\n{appliance}")
    print("-" * 40)
    print("Normal training observations:", len(X_train))
    print("Features:", FEATURES)
    print("Model saved:", model_path)

print("\nSTATE-AWARE MODEL TRAINING COMPLETED")
