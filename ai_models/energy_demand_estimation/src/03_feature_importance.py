
import pandas as pd
import matplotlib.pyplot as plt
from pathlib import Path
from sklearn.ensemble import RandomForestRegressor

# Project paths
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
PLOT_DIR = BASE_DIR / "plots"
PLOT_DIR.mkdir(parents=True, exist_ok=True)

# Load dataset
df = pd.read_csv(DATA_DIR / "energydata_complete.csv")

# Extract time features
df["date"] = pd.to_datetime(df["date"])
df["hour"] = df["date"].dt.hour
df["day_of_week"] = df["date"].dt.dayofweek
df["is_weekend"] = (df["day_of_week"] >= 5).astype(int)

# Remove date and redundant random variables
df = df.drop(columns=["date", "rv1", "rv2"])

# Separate features and target
X = df.drop(columns=["Appliances"])
y = df["Appliances"]

# Train Random Forest for exploratory feature importance
model = RandomForestRegressor(
    n_estimators=200,
    random_state=42,
    n_jobs=-1
)

model.fit(X, y)

# Extract feature importance
importance = pd.DataFrame({
    "Feature": X.columns,
    "Importance": model.feature_importances_
})

importance = importance.sort_values(
    by="Importance",
    ascending=False
)

# Display results
print("\nFEATURE IMPORTANCE ANALYSIS")
print("=" * 40)
print(importance.to_string(index=False))

# Save results
importance.to_csv(
    DATA_DIR / "feature_importance.csv",
    index=False
)

# Plot top 15 features
top_features = importance.head(15).sort_values(
    by="Importance",
    ascending=True
)

plt.figure(figsize=(10, 7))
plt.barh(
    top_features["Feature"],
    top_features["Importance"]
)

plt.xlabel("Feature Importance")
plt.ylabel("Features")
plt.title("Top 15 Features for Appliance Energy Estimation")
plt.tight_layout()

plot_path = PLOT_DIR / "feature_importance.png"
plt.savefig(plot_path, dpi=300)
plt.close()

print("\nFeature importance saved.")
print("CSV:", DATA_DIR / "feature_importance.csv")
print("Plot:", plot_path)
