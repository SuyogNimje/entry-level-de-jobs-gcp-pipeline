# Entry-Level Data Engineer Jobs — GCP Pipeline

An automated Google Cloud Platform (GCP) batch data pipeline that collects live tech job listings from public job-board APIs, filters for entry-level and fresher (0–2 years) Data Engineering roles in India, tracks in-demand technical skills, and powers a public analytics dashboard.

## Problem Statement

Entry-level Data Engineering roles in India are frequently buried under senior listings mislabelled as "Entry Level" on job portals. This pipeline ingests raw postings hourly, enforces deterministic experience and title filtering, deduplicates recurring posts, and surfaces verified fresher openings alongside skill-demand trends.

## Architecture (Medallion Pattern)

1. **Ingest (Bronze — GCS):** Scheduled hourly Python job fetches raw JSON postings from public job-board APIs and stores partitioned raw snapshots in Google Cloud Storage.
2. **Transform (Silver — BigQuery):** Deduplicates listings by job ID, filters for India locations and 0–2 years experience, and extracts standardised technical skills (SQL, Python, Spark, Airflow, GCP, etc.).
3. **Analytics (Gold — BigQuery):** Aggregated SQL models powering daily new-job counts, hiring hubs, and top required skills.
4. **Serve:** Public Looker Studio dashboard (Phase 1), automated email alerts (Phase 2), and a searchable web interface (Phase 3).

## Tech Stack

- **Cloud & Storage:** Google Cloud Storage (GCS), BigQuery
- **Language & Testing:** Python 3.11+, SQL, `pytest`, `ruff`
- **Visualisation:** Looker Studio

## Repository Structure

```text
entry-level-de-jobs-gcp-pipeline/
├── config/sources.yaml            # API endpoints, company tokens, and fresher filter rules
├── src/
│   ├── ingest/fetch_jobs.py       # API extraction and raw GCS uploads (Bronze)
│   ├── transform/
│   │   ├── clean_and_parse.py     # Deduplication, 0-2 yr filtering, and skill parsing (Silver)
│   │   └── gold_models.sql        # BigQuery analytical views/tables (Gold)
│   └── alerts/email_digest.py     # Automated fresher job alert emails
├── tests/                         # Unit tests for filtering and skill extraction
└── docs/                          # Architecture diagrams and schema notes
```

## Roadmap

- [x] Project scaffolding and configuration setup
- [x] Phase 1: API ingestion into GCS (Bronze)
- [ ] Phase 1: Silver cleaning, fresher filtering, and `pytest` coverage
- [ ] Phase 1: BigQuery Gold models and live Looker Studio dashboard
- [ ] Phase 1: Automated hourly scheduling (Cloud Scheduler / GitHub Actions)
- [ ] Phase 2: Automated daily/hourly email alerts for new verified roles
- [ ] Phase 3: Public searchable web UI