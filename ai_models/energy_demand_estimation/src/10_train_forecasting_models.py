
import pandas as pd
from pathlib import Path

from sklearn.dummy import DummyRegressor
from sklearn.linear_model import LinearRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.ensemble import (
    RandomForestRegressor,
    HistGradientBoostingRegressor
)
from sklearn.metrics import (
    mean_absolute_error,
    mean_squared_error,
    r2_score
)

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

y_train = pd.read_csv(
    DATA_DIR / "forecast_y_train.csv"
).squeeze()

y_val = pd.read_csv(
    DATA_DIR / "forecast_y_val.csv"
).squeeze()

feature_sets = [
    "history_only",
    "history_plus_environment"
]

models = {
    "Dummy Regressor": DummyRegressor(strategy="mean"),

    "Linear Regression": Pipeline([
        ("scaler", StandardScaler()),
        ("model", LinearRegression())
    ]),

    "Random Forest": RandomForestRegressor(
        n_estimators=200,
        max_depth=12,
        min_samples_leaf=10,
        max_features=0.8,
        random_state=42,
        n_jobs=-1
    ),

    "Gradient Boosting": HistGradientBoostingRegressor(
        max_iter=200,
        max_leaf_nodes=15,
        learning_rate=0.05,
        l2_regularization=1.0,
        random_state=42
    )
}

results = []

for feature_set in feature_sets:

    print(f"\nFEATURE SET: {feature_set.upper()}")
    print("=" * 75)

    X_train = pd.read_csv(
        DATA_DIR / f"{feature_set}_X_train.csv"
    )

    X_val = pd.read_csv(
        DATA_DIR / f"{feature_set}_X_val.csv"
    )

    # Persistence baseline: next reading equals current reading.
    persistence_train = X_train["energy_current"]
    persistence_val = X_val["energy_current"]

    for model_name, predictions in [
        ("Persistence Baseline", persistence_val)
    ]:
        results.append({
            "Feature Set": feature_set,
            "Model": model_name,
            "Train MAE": mean_absolute_error(
                y_train, persistence_train
            ),
            "Validation MAE": mean_absolute_error(
                y_val, predictions
            ),
            "Train RMSE": mean_squared_error(
                y_train, persistence_train
            ) ** 0.5,
            "Validation RMSE": mean_squared_error(
                y_val, predictions
            ) ** 0.5,
            "Train R2": r2_score(
                y_train, persistence_train
            ),
            "Validation R2": r2_score(
                y_val, predictions
            )
        })

    for model_name, model in models.items():

        model.fit(X_train, y_train)

        train_predictions = model.predict(X_train)
        val_predictions = model.predict(X_val)

        train_mae = mean_absolute_error(
            y_train, train_predictions
        )

        val_mae = mean_absolute_error(
            y_val, val_predictions
        )

        train_rmse = mean_squared_error(
            y_train, train_predictions
        ) ** 0.5

        val_rmse = mean_squared_error(
            y_val, val_predictions
        ) ** 0.5

        train_r2 = r2_score(
            y_train, train_predictions
        )

        val_r2 = r2_score(
            y_val, val_predictions
        )

        results.append({
            "Feature Set": feature_set,
            "Model": model_name,
            "Train MAE": train_mae,
            "Validation MAE": val_mae,
            "Train RMSE": train_rmse,
            "Validation RMSE": val_rmse,
            "Train R2": train_r2,
            "Validation R2": val_r2
        })

        print(
            f"{model_name:23s} | "
            f"Train MAE: {train_mae:8.3f} | "
            f"Validation MAE: {val_mae:8.3f} | "
            f"Validation R2: {val_r2:7.4f}"
        )

results_df = pd.DataFrame(results)

results_df = results_df.sort_values(
    "Validation MAE"
)

print("\nFINAL FORECASTING MODEL COMPARISON")
print("=" * 110)

print(results_df.round(4).to_string(index=False))

results_df.to_csv(
    DATA_DIR / "forecasting_model_results.csv",
    index=False
)

print("\nResults saved to forecasting_model_results.csv")
