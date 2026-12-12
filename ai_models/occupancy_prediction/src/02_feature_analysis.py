
import pandas as pd
import matplotlib.pyplot as plt
import seaborn as sns
from pathlib import Path

# Paths
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
PLOT_DIR = BASE_DIR / "plots"

PLOT_DIR.mkdir(exist_ok=True)

# Load training data
df = pd.read_csv(DATA_DIR / "datatraining.txt")

features = [
    "Temperature",
    "Humidity",
    "Light",
    "CO2",
    "HumidityRatio"
]

# 1. Correlation analysis
correlation = df[features + ["Occupancy"]].corr()

print("\nCORRELATION MATRIX")
print(correlation.round(3))

plt.figure(figsize=(10, 7))
sns.heatmap(
    correlation,
    annot=True,
    cmap="coolwarm",
    fmt=".2f"
)
plt.title("Feature Correlation Matrix")
plt.tight_layout()
plt.savefig(PLOT_DIR / "correlation_matrix.png")
plt.show()

# 2. Feature distributions by occupancy
for feature in features:

    plt.figure(figsize=(8, 5))

    sns.boxplot(
        data=df,
        x="Occupancy",
        y=feature
    )

    plt.title(f"{feature} vs Occupancy")
    plt.xlabel("Occupancy (0 = Empty, 1 = Occupied)")
    plt.tight_layout()

    plt.savefig(PLOT_DIR / f"{feature}_boxplot.png")
    plt.show()

# 3. Mean values by occupancy
print("\nMEAN SENSOR VALUES BY OCCUPANCY")

print(
    df.groupby("Occupancy")[features]
    .mean()
    .round(3)
)

print("\nAnalysis completed.")
print("Plots saved in:", PLOT_DIR)

# Additional analysis for Humidity and CO2

for feature in ["Humidity", "CO2"]:

    print("\n" + "=" * 50)
    print(f"{feature.upper()} ANALYSIS")
    print("=" * 50)

    print("\nStatistics by occupancy:")
    print(
        df.groupby("Occupancy")[feature]
        .describe()
        .round(3)
    )

    print("\nQuartiles by occupancy:")
    print(
        df.groupby("Occupancy")[feature]
        .quantile([0.25, 0.50, 0.75])
        .round(3)
    )
