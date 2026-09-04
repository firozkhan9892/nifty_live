"""Feature Engineering Layer — domain models, calculators, pipeline, storage.

Overview:
    - FeatureValue: single named numeric value at a timestamp
    - FeatureVector: collection of FeatureValues at one timestamp
    - FeatureSet: chronologically ordered list of FeatureVectors
    - FeatureCalculator ABC: interface for computing features from candles
    - FeaturePipeline: orchestrates multiple calculators over candles
    - FeatureStorage: CSV / Parquet export with schema validation
"""
