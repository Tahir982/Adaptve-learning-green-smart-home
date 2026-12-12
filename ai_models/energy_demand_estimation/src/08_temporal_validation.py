
import pandas as pd
from pathlib import Path

from sklearn.dummy import DummyRegressor
from sklearn.linear_model import LinearRegression
from sklearn.tree import DecisionTreeRegressor
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

X = pd.read_csv(DATA_DIR / "X_train.csv")
y = pd.read_csv(DATA_DIR / "y_train.csv").squeeze()

# Preserve chronological order.
split_index = int(len(X) * 0.80)

X_train = X.iloc[:split_index]
X_val = X.iloc[split_index:]

y_train = y.iloc[:split_index]
y_val = y.iloc[split_index:]

print("\nTEMPORAL VALIDATION")
print("=" * 65)
print("Training observations:", len(X_train))
print("Validation observations:", len(X_val))

# Compare a time-only baseline with models using sensor features.
feature_sets = {
    "Hour only": ["hour"],
    "Environmental features": [
        col for col in X.columns
        if col not in ["lights", "hour", "day_of_week", "is_weekend"]
    ],
    "All features without lights": [
        col for col in X.columns if col != "lights"
    ]
}

results = []

for feature_name, features in feature_sets.items():

    models = {
        "Dummy": DummyRegressor(strategy="mean"),

        "Linear Regression": LinearRegression(),

        "Decision Tree shallow": DecisionTreeRegressor(
            max_depth=5,
            min_samples_leaf=30,
            random_state=42
        ),

        "Random Forest regularized": RandomForestRegressor(
            n_estimators=200,
            max_depth=8,
            min_samples_leaf=20,
            max_features=0.7,
            random_state=42,
            n_jobs=-1
        )
    }

    for model_name, model in models.items():

        model.fit(X_train[features], y_train)

        train_pred = model.predict(X_train[features])
        val_pred = model.predict(X_val[features])

        results.append({
            "Feature Set": feature_name,
            "Model": model_name,
            "Train MAE": mean_absolute_error(y_train, train_pred),
            "Validation MAE": mean_absolute_error(y_val, val_pred),
            "Train R2": r2_score(y_train, train_pred),
            "Validation R2": r2_score(y_val, val_pred)
        })

results_df = pd.DataFrame(results)

print("\nMODEL COMPARISON")
print("=" * 100)

print(
    results_df.sort_values("Validation MAE")
    .round(4)
    .to_string(index=False)
)

results_df.to_csv(
    DATA_DIR / "temporal_validation_results.csv",
    index=False
)

print("\nResults saved to temporal_validation_results.csv")
