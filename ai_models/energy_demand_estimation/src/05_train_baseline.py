
import pandas as pd
from pathlib import Path

from sklearn.dummy import DummyRegressor
from sklearn.linear_model import LinearRegression
from sklearn.tree import DecisionTreeRegressor
from sklearn.ensemble import RandomForestRegressor
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

# Project paths
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

# Load prepared data
X_train = pd.read_csv(DATA_DIR / "X_train.csv")
X_test = pd.read_csv(DATA_DIR / "X_test.csv")
y_train = pd.read_csv(DATA_DIR / "y_train.csv").squeeze()
y_test = pd.read_csv(DATA_DIR / "y_test.csv").squeeze()

# Two feature configurations
feature_sets = {
    "All features": X_train.columns.tolist(),
    "Without lights": [
        col for col in X_train.columns if col != "lights"
    ]
}

# Models
models = {
    "Dummy Regressor": DummyRegressor(strategy="mean"),

    "Linear Regression": Pipeline([
        ("scaler", StandardScaler()),
        ("model", LinearRegression())
    ]),

    "Decision Tree": DecisionTreeRegressor(
        random_state=42,
        max_depth=15
    ),

    "Random Forest": RandomForestRegressor(
        n_estimators=200,
        random_state=42,
        n_jobs=-1,
        max_depth=None,
        min_samples_leaf=2
    )
}

results = []

print("\nENERGY DEMAND BASELINE MODEL COMPARISON")
print("=" * 55)

for feature_set_name, features in feature_sets.items():

    print(f"\nFEATURE CONFIGURATION: {feature_set_name}")
    print("-" * 45)

    for model_name, model in models.items():

        model.fit(X_train[features], y_train)

        predictions = model.predict(X_test[features])

        mae = mean_absolute_error(y_test, predictions)
        rmse = mean_squared_error(y_test, predictions) ** 0.5
        r2 = r2_score(y_test, predictions)

        results.append({
            "Feature Set": feature_set_name,
            "Model": model_name,
            "Features": len(features),
            "MAE": mae,
            "RMSE": rmse,
            "R2": r2
        })

        print(
            f"{model_name:20s} | "
            f"MAE: {mae:8.3f} | "
            f"RMSE: {rmse:8.3f} | "
            f"R2: {r2:7.4f}"
        )

# Save comparison results
results_df = pd.DataFrame(results)
results_df.to_csv(
    DATA_DIR / "baseline_model_results.csv",
    index=False
)

print("\nMODEL COMPARISON SUMMARY")
print("=" * 55)
print(
    results_df.sort_values(
        by="RMSE"
    ).to_string(index=False)
)

print("\nResults saved to:")
print(DATA_DIR / "baseline_model_results.csv")
