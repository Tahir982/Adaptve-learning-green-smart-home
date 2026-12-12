
import pandas as pd
from pathlib import Path

from sklearn.ensemble import RandomForestClassifier

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"

features = [
    "Temperature",
    "Humidity",
    "Light",
    "CO2",
    "HumidityRatio"
]

# Load training data
train_df = pd.read_csv(DATA_DIR / "datatraining.txt")
train_df["date"] = pd.to_datetime(train_df["date"])
train_df = train_df.sort_values("date").reset_index(drop=True)

# Load later-period evaluation data
test_df = pd.read_csv(DATA_DIR / "datatest2.txt")
test_df["date"] = pd.to_datetime(test_df["date"])
test_df = test_df.sort_values("date").reset_index(drop=True)

X_train = train_df[features]
y_train = train_df["Occupancy"]

X_test = test_df[features]
y_test = test_df["Occupancy"]

# Train the selected five-feature model
model = RandomForestClassifier(
    n_estimators=300,
    class_weight="balanced",
    random_state=42,
    n_jobs=-1
)

model.fit(X_train, y_train)

predictions = model.predict(X_test)

 
# Build error-analysis dataframe
analysis_df = test_df.copy()
analysis_df["Predicted"] = predictions

# Separate all four prediction outcomes
conditions = [
    (analysis_df["Occupancy"] == 0) &
    (analysis_df["Predicted"] == 0),

    (analysis_df["Occupancy"] == 0) &
    (analysis_df["Predicted"] == 1),

    (analysis_df["Occupancy"] == 1) &
    (analysis_df["Predicted"] == 1),

    (analysis_df["Occupancy"] == 1) &
    (analysis_df["Predicted"] == 0)
]

categories = [
    "True Negative",
    "False Positive",
    "True Positive",
    "False Negative"
]

analysis_df["Error_Type"] = pd.Series(
    "Unknown", index=analysis_df.index
)

for condition, category in zip(conditions, categories):
    analysis_df.loc[condition, "Error_Type"] = category

# Display count of each category
print("\nPREDICTION CATEGORY COUNTS")
print(analysis_df["Error_Type"].value_counts())

# Compare sensor readings across all four categories
print("\nSENSOR STATISTICS BY PREDICTION CATEGORY")

for category in categories:

    subset = analysis_df[
        analysis_df["Error_Type"] == category
    ]

    print(f"\n{category}: {len(subset)} observations")

    if len(subset) > 0:
        print(
            subset[features]
            .agg(["mean", "median"])
            .round(3)
        )

# Display false-positive examples
print("\nFIRST 10 FALSE POSITIVE OBSERVATIONS")

print(
    analysis_df[
        analysis_df["Error_Type"] == "False Positive"
    ][["date"] + features].head(10).to_string(index=False)
)

# Display false-negative examples
print("\nFALSE NEGATIVE OBSERVATIONS")

print(
    analysis_df[
        analysis_df["Error_Type"] == "False Negative"
    ][["date"] + features].to_string(index=False)
)

# Save incorrect predictions
errors_df = analysis_df[
    analysis_df["Error_Type"].isin(
        ["False Positive", "False Negative"]
    )
]

errors_df.to_csv(
    DATA_DIR / "misclassified_observations.csv",
    index=False
)

print("\nMisclassified observations saved successfully.")
