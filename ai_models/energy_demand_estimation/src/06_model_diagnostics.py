
import pandas as pd
from pathlib import Path

from sklearn.tree import DecisionTreeRegressor
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

X_train = pd.read_csv(DATA_DIR / "X_train.csv")
X_test = pd.read_csv(DATA_DIR / "X_test.csv")
y_train = pd.read_csv(DATA_DIR / "y_train.csv").squeeze()
y_test = pd.read_csv(DATA_DIR / "y_test.csv").squeeze()

print("\nENERGY TARGET DISTRIBUTION")
print("=" * 60)

print("\nTraining target:")
print(y_train.describe(percentiles=[0.50, 0.75, 0.90, 0.95, 0.99]))

print("\nTesting target:")
print(y_test.describe(percentiles=[0.50, 0.75, 0.90, 0.95, 0.99]))

models = {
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

for name, model in models.items():
    print(f"\n{name.upper()} DIAGNOSTICS")
    print("-" * 60)

    model.fit(X_train, y_train)

    train_predictions = model.predict(X_train)
    test_predictions = model.predict(X_test)

    for dataset_name, actual, predicted in [
        ("Training", y_train, train_predictions),
        ("Testing", y_test, test_predictions)
    ]:
        mae = mean_absolute_error(actual, predicted)
        rmse = mean_squared_error(actual, predicted) ** 0.5
        r2 = r2_score(actual, predicted)

        print(f"\n{dataset_name}:")
        print(f"MAE:  {mae:.3f}")
        print(f"RMSE: {rmse:.3f}")
        print(f"R2:   {r2:.4f}")

        print("\nPrediction distribution:")
        print(pd.Series(predicted).describe(
            percentiles=[0.50, 0.75, 0.90, 0.95, 0.99]
        ))

print("\nMONTHLY ENERGY CONSUMPTION")
print("=" * 60)

energy = pd.read_csv(
    BASE_DIR / "data" / "energydata_complete.csv"
)

energy["date"] = pd.to_datetime(energy["date"])
energy["month"] = energy["date"].dt.to_period("M")

print(
    energy.groupby("month")["Appliances"]
    .agg(["count", "mean", "median", "max"])
)

print("\nDIAGNOSTICS COMPLETED")
