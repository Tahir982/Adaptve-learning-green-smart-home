
import pandas as pd
import joblib
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
MODEL_DIR = BASE_DIR / "models"

# Load saved model.
artifact = joblib.load(
    MODEL_DIR / "energy_forecasting_model.pkl"
)

model = artifact["model"]
features = artifact["features"]

# Load a historical test observation for inference verification.
X_test = pd.read_csv(
    DATA_DIR / "history_only_X_test.csv"
)

y_test = pd.read_csv(
    DATA_DIR / "forecast_y_test.csv"
).squeeze()

sample = X_test.iloc[[0]][features]

prediction = model.predict(sample)[0]
actual = y_test.iloc[0]

print("\nENERGY DEMAND FORECAST")
print("=" * 50)

print("Prediction horizon:",
      artifact["prediction_horizon_minutes"], "minutes")

print("Model:", artifact["model_name"])

print("\nInput features:")
print(sample.to_string(index=False))

print("\nPredicted next-interval consumption:",
      round(prediction, 2), "Wh")

print("Actual next-interval consumption:",
      round(actual, 2), "Wh")

print("Absolute prediction error:",
      round(abs(prediction - actual), 2), "Wh")

print("\nSaved model inference successful.")
