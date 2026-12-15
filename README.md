# Entry-Level Data Engineering Jobs GCP Pipeline

An automated end-to-end Medallion batch pipeline on Google Cloud Platform (GCP) that ingests, cleans, filters, and analyses entry-level (0–2 years) Data Engineering roles in India across 40+ tech company job boards.

---

## Problem Statement

Freshers and entry-level candidates looking for Data Engineering roles in India face three recurring problems on mainstream job portals:

1. **Disguised senior roles:** Many listings titled simply *"Data Engineer"* hide `3–7+ years` of required experience inside the job description.
2. **Noisy locations and duplicate listings:** The same opening appears repeatedly across portals with inconsistent city names (*Bangalore* vs *Bengaluru*, *Gurgaon* vs *Gurugram*, or US-only remote jobs mixed with India roles).
3. **Lack of fresher-specific skill visibility:** It is difficult to track which exact tools (SQL, Python, GCP, PySpark, Airflow, dbt) are most demanded specifically for `0–2` year India roles rather than senior positions.

This pipeline solves that by pulling directly from public company ATS feeds, stripping and parsing raw HTML job descriptions, enforcing strict `0–2` year and India-location filters, and storing deduplicated records in BigQuery for downstream analytics and alerts.

---

## Architecture & Data Workflow

![Architecture & Workflow Diagram](./docs/workflow_diagram.png)

---

## Tech Stack

| Layer | Tools & Services |
| :--- | :--- |
| **Cloud Platform** | Google Cloud Platform (GCP — `us-central1`) |
| **Data Sources** | Greenhouse Public Job Board REST API (40 India-hiring boards; Lever upcoming) |
| **Ingestion & Processing** | Python 3.12+, `requests`, `PyYAML`, `regex` (Pure Python batch ELT) |
| **Bronze Storage (Data Lake)** | Google Cloud Storage (GCS) — UTC Hive-partitioned raw JSON (`dt=YYYY-MM-DD/hr=HH/`) |
| **Silver & Gold Warehouse** | Google BigQuery — Partitioned & clustered tables, idempotent `MERGE`, analytical SQL views |
| **Data Quality & Testing** | `pytest` (unit tests), `ruff` (linting) |
| **BI & Alerts (Upcoming)** | Looker Studio, automated email digest alerts |

**Why Pure Python + BigQuery SQL instead of Spark or Kafka?**  
Each hourly snapshot across 40 boards is only a few megabytes of nested JSON, and job postings do not require sub-second streaming. Running single-node Python for HTML/regex parsing keeps unit testing fast and avoids JVM/cluster overhead, while BigQuery's serverless SQL engine handles idempotent `MERGE` operations and Gold-layer analytics.

---

## Pipeline Overview

1. **Bronze Layer (`src/ingest/fetch_jobs.py`):**
   - Queries 40 Greenhouse board tokens configured in `config/sources.yaml` (7,380+ live raw job postings per snapshot).
   - Writes immutable raw JSON payloads to GCS under Hive-style UTC partitions:
     `gs://<bucket>/raw/greenhouse/dt=YYYY-MM-DD/hr=HH/<board_token>.json`

2. **Silver Layer (`src/transform/clean_and_parse.py`, `src/transform/silver_ddl.sql`):**
   - Reads the latest GCS Bronze partition.
   - **HTML Cleaning:** Unescapes double-encoded HTML entities, strips tags, and normalises whitespace.
   - **India Location Normalisation:** Maps city aliases (`Bangalore` → `Bengaluru`, `Gurgaon` → `Gurugram`, India remote variants → `India Remote`) and filters out non-India postings.
   - **Experience & Seniority Filtering:** Extracts `(min_exp_years, max_exp_years)` via regex, rejects senior title keywords (`Senior`, `Sr.`, `Staff`, `Lead`, `Manager`, `III`, `IV`), and enforces `0–2` years experience rules.
   - **Skill Extraction:** Matches canonical Data Engineering skills using word-boundary regex (`Python`, `SQL`, `GCP`, `BigQuery`, `PySpark`, `Airflow`, `dbt`, etc.).
   - **Idempotent BigQuery `MERGE`:** Loads cleaned rows to a temporary staging table and executes a `MERGE` into `de_fresher_jobs_silver.jobs_clean` (partitioned by `DATE(first_seen_at)`, clustered by `company, city`) on `(source, job_id)` so reruns produce zero duplicates.

3. **Gold Layer (Upcoming — `src/transform/gold_models.sql`):**
   - BigQuery SQL views/tables in `de_fresher_jobs_gold` tracking top demanded skills, city-wise fresher hiring counts, and active company hiring trends for Looker Studio and email alerts.

---

## Project Structure

```text
entry-level-de-jobs-gcp-pipeline/
├── config/
│   └── sources.yaml                # 40 Greenhouse tokens, city aliases, seniority rules, skill mappings
├── docs/
│   └── workflow_diagram.png        # End-to-end Medallion architecture diagram
├── src/
│   ├── ingest/
│   │   └── fetch_jobs.py           # Hourly Bronze REST API ingestion to GCS
│   └── transform/
│       ├── clean_and_parse.py      # Silver cleaning, parsing, filtering & BigQuery MERGE
│       └── silver_ddl.sql          # Parameterised BigQuery DDL for jobs_clean
├── tests/
│   └── test_clean_and_parse.py     # 7 offline pytest unit tests for Silver transformations
├── .gitignore
├── pyproject.toml
└── README.md