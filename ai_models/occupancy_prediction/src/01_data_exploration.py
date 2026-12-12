
import pandas as pd
from pathlib import Path

# Dataset directory
DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# Load datasets
training = pd.read_csv(DATA_DIR / "datatraining.txt")
testing_1 = pd.read_csv(DATA_DIR / "datatest.txt")
testing_2 = pd.read_csv(DATA_DIR / "datatest2.txt")

datasets = {
    "Training": training,
    "Testing 1": testing_1,
    "Testing 2": testing_2
}

# Explore each dataset
for name, df in datasets.items():
    print("\n" + "=" * 50)
    print(f"{name} DATASET")
    print("=" * 50)

    print("\nShape (rows, columns):")
    print(df.shape)

    print("\nColumn names:")
    print(df.columns.tolist())

    print("\nData types:")
    print(df.dtypes)

    print("\nMissing values:")
    print(df.isnull().sum())

    print("\nOccupancy distribution:")
    print(df["Occupancy"].value_counts())

    print("\nFirst five records:")
    print(df.head())

# ==========================================
# ADDITIONAL DATA ANALYSIS
# ==========================================

for name, df in datasets.items():

    print("\n" + "=" * 50)
    print(f"{name}: STATISTICAL ANALYSIS")
    print("=" * 50)

    # Numerical feature statistics
    print("\nDescriptive statistics:")
    print(df.describe().round(3))

    # Occupancy percentages
    print("\nOccupancy percentages:")
    print(
        (df["Occupancy"].value_counts(normalize=True) * 100)
        .round(2)
    )

    # Duplicate records
    print("\nDuplicate records:")
    print(df.duplicated().sum())

    # Date range
    dates = pd.to_datetime(df["date"], errors="coerce")

    print("\nDate range:")
    print("Start:", dates.min())
    print("End:", dates.max())

    print("\nInvalid dates:", dates.isna().sum())

    # Index information
    print("\nIndex information:")
    print("First index values:", df.index[:5].tolist())
