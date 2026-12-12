
import pandas as pd
from pathlib import Path

# Define paths
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

file_path = DATA_DIR / "energydata_complete.csv"

# Load dataset
df = pd.read_csv(file_path)

print("\nENERGY DEMAND DATASET EXPLORATION")
print("=" * 45)

# Basic information
print("\n1. Dataset Shape")
print("Rows:", df.shape[0])
print("Columns:", df.shape[1])

print("\n2. Column Names")
print(df.columns.tolist())

print("\n3. First Five Rows")
print(df.head().to_string())

print("\n4. Data Types")
print(df.dtypes)

print("\n5. Missing Values")
print(df.isnull().sum())

print("\n6. Duplicate Rows")
print(df.duplicated().sum())

print("\n7. Statistical Summary")
print(df.describe().round(3).to_string())

# Target variable inspection
if "Appliances" in df.columns:
    print("\n8. Target Variable: Appliances")
    print("Mean:", round(df["Appliances"].mean(), 3))
    print("Minimum:", df["Appliances"].min())
    print("Maximum:", df["Appliances"].max())
    print("Standard Deviation:", round(df["Appliances"].std(), 3))
else:
    print("\nERROR: Appliances target column not found.")
