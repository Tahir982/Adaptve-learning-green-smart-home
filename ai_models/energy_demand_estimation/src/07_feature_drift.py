
import pandas as pd
import numpy as np
from pathlib import Path
from scipy.stats import ks_2samp

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

X_train = pd.read_csv(DATA_DIR / "X_train.csv")
X_test = pd.read_csv(DATA_DIR / "X_test.csv")

y_train = pd.read_csv(DATA_DIR / "y_train.csv").squeeze()
y_test = pd.read_csv(DATA_DIR / "y_test.csv").squeeze()

print("\nFEATURE DISTRIBUTION COMPARISON")
print("=" * 90)

results = []

for feature in X_train.columns:
    train_mean = X_train[feature].mean()
    test_mean = X_test[feature].mean()

    train_std = X_train[feature].std()
    test_std = X_test[feature].std()

    pooled_std = np.sqrt(
        (train_std ** 2 + test_std ** 2) / 2
    )

    if pooled_std == 0:
        mean_difference = 0
    else:
        mean_difference = abs(
            train_mean - test_mean
        ) / pooled_std

    ks_statistic, p_value = ks_2samp(
        X_train[feature],
        X_test[feature]
    )

    results.append({
        "Feature": feature,
        "Train Mean": train_mean,
        "Test Mean": test_mean,
        "Mean Difference": mean_difference,
        "KS Statistic": ks_statistic,
        "P-value": p_value
    })

drift = pd.DataFrame(results)
drift = drift.sort_values(
    by="Mean Difference",
    ascending=False
)

print(drift.to_string(index=False))

print("\nTARGET CONSUMPTION BY HOUR")
print("=" * 70)

train_hourly = pd.DataFrame({
    "hour": X_train["hour"],
    "consumption": y_train
})

test_hourly = pd.DataFrame({
    "hour": X_test["hour"],
    "consumption": y_test
})

train_profile = train_hourly.groupby("hour")[
    "consumption"
].mean()

test_profile = test_hourly.groupby("hour")[
    "consumption"
].mean()

hour_comparison = pd.DataFrame({
    "Training Mean": train_profile,
    "Testing Mean": test_profile
})

hour_comparison["Difference"] = (
    hour_comparison["Testing Mean"]
    - hour_comparison["Training Mean"]
)

print(hour_comparison.round(2).to_string())

print("\nTARGET CONSUMPTION BY WEEK")
print("=" * 70)

energy = pd.read_csv(
    DATA_DIR / "energydata_complete.csv"
)

energy["date"] = pd.to_datetime(energy["date"])
energy["week"] = energy["date"].dt.to_period("W")

weekly = energy.groupby("week")["Appliances"].agg(
    ["count", "mean", "median", "max"]
)

print(weekly.round(2).to_string())

print("\nFEATURE DRIFT ANALYSIS COMPLETED")
