
import pandas as pd
import numpy as np
from pathlib import Path

from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import (
    mean_absolute_error,
    mean_squared_error,
    r2_score
)
import joblib

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
MODEL_DIR = BASE_DIR / "models"

MODEL_DIR.mkdir(parents=True, exist_ok=True)

FEATURE_SET = "history_only"

# Load training and validation data.
X_train = pd.read_csv(
    DATA_DIR / f"{FEATURE_SET}_X_train.csv"
)

X_val = pd.read_csv(
    DATA_DIR / f"{FEATURE_SET}_X_val.csv"
)

y_train = pd.read_csv(
    DATA_DIR / "forecast_y_train.csv"
).squeeze()

y_val = pd.read_csv(
    DATA_DIR / "forecast_y_val.csv"
).squeeze()

# Load untouched final test data.
X_test = pd.read_csv(
    DATA_DIR / f"{FEATURE_SET}_X_test.csv"
)

y_test = pd.read_csv(
    DATA_DIR / "forecast_y_test.csv"
).squeeze()

# Combine training and validation data.
X_full_train = pd.concat(
    [X_train, X_val],
    ignore_index=True
)

y_full_train = pd.concat(
    [y_train, y_val],
    ignore_index=True
)

# Selected model from validation comparison.
model = HistGradientBoostingRegressor(
    max_iter=200,
    max_leaf_nodes=15,
    learning_rate=0.05,
    l2_regularization=1.0,
    random_state=42
)

model.fit(X_full_train, y_full_train)

# Predict on the untouched test period.
predictions = model.predict(X_test)

# Persistence baseline.
persistence_predictions = X_test["energy_current"]

def evaluate(name, actual, predicted):

    mae = mean_absolute_error(actual, predicted)

    rmse = np.sqrt(
        mean_squared_error(actual, predicted)
    )

    r2 = r2_score(actual, predicted)

    print(f"\n{name}")
    print("-" * 45)
    print(f"MAE:  {mae:.4f} Wh")
    print(f"RMSE: {rmse:.4f} Wh")
    print(f"R2:   {r2:.4f}")

    return {
        "Model": name,
        "MAE": mae,
        "RMSE": rmse,
        "R2": r2
    }

print("\nFINAL ENERGY FORECASTING EVALUATION")
print("=" * 55)

results = []

results.append(
    evaluate("Gradient Boosting", y_test, predictions)
)

results.append(
    evaluate(
        "Persistence Baseline",
        y_test,
        persistence_predictions
    )
)

results_df = pd.DataFrame(results)

results_df.to_csv(
    DATA_DIR / "final_forecasting_results.csv",
    index=False
)

# Calculate improvement over persistence.
baseline_mae = results_df.loc[
    results_df["Model"] == "Persistence Baseline",
    "MAE"
].iloc[0]

model_mae = results_df.loc[
    results_df["Model"] == "Gradient Boosting",
    "MAE"
].iloc[0]

improvement = (
    (baseline_mae - model_mae) / baseline_mae
) * 100

print("\nIMPROVEMENT OVER PERSISTENCE")
print(f"{improvement:.2f}%")

# Save final model and feature information.
artifact = {
    "model": model,
    "features": X_full_train.columns.tolist(),
    "prediction_horizon_minutes": 10,
    "feature_set": FEATURE_SET,
    "model_name": "HistGradientBoostingRegressor",
    "validation_mae": 25.0245
}

model_path = MODEL_DIR / "energy_forecasting_model.pkl"

joblib.dump(artifact, model_path)

print("\nFinal model saved:")
print(model_path)

print("\nEvaluation results saved:")
print(DATA_DIR / "final_forecasting_results.csv")
