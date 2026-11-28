
import pandas as pd
from pathlib import Path

# Dataset location
folder = Path(__file__).parent

input_file = folder / "medical_symptoms.csv"
output_file = folder / "medical_symptoms_cleaned.csv"

print("Reading medical dataset...")

# Load original dataset
df = pd.read_csv(input_file)

print("Original records:", len(df))

# Remove exact duplicate records
cleaned_df = df.drop_duplicates().copy()

# Save as a separate CSV file
cleaned_df.to_csv(output_file, index=False)

print("\nDataset cleaning completed!")
print("Original records:", len(df))
print("Cleaned records:", len(cleaned_df))
print("Removed duplicates:", len(df) - len(cleaned_df))
print("Unique diseases:", cleaned_df["diseases"].nunique())

print("\nCleaned dataset saved at:")
print(output_file)
