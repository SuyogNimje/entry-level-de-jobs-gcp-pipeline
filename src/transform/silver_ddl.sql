CREATE TABLE IF NOT EXISTS `${GCP_PROJECT_ID}.${BQ_DATASET_SILVER}.jobs_clean` (
  source STRING NOT NULL,
  job_id STRING NOT NULL,
  company STRING NOT NULL,
  title STRING NOT NULL,
  raw_location STRING,
  city STRING NOT NULL,
  apply_url STRING NOT NULL,
  min_exp_years INT64,
  max_exp_years INT64,
  skills ARRAY<STRING>,
  posted_updated_at TIMESTAMP,
  first_seen_at TIMESTAMP NOT NULL,
  last_seen_at TIMESTAMP NOT NULL
)
PARTITION BY DATE(first_seen_at)
CLUSTER BY company, city;