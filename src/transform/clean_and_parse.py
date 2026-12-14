import argparse
import html
import json
import logging
import os
import re
from datetime import UTC, datetime
from pathlib import Path

import yaml
from dotenv import load_dotenv
from google.cloud import bigquery, storage

logger = logging.getLogger(__name__)

PARTITION_RE = re.compile(r"^(raw/greenhouse/dt=\d{4}-\d{2}-\d{2}/hr=\d{2}/)")

SILVER_SCHEMA = [
    bigquery.SchemaField("source", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("job_id", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("company", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("title", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("raw_location", "STRING", mode="NULLABLE"),
    bigquery.SchemaField("city", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("apply_url", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("min_exp_years", "INT64", mode="NULLABLE"),
    bigquery.SchemaField("max_exp_years", "INT64", mode="NULLABLE"),
    bigquery.SchemaField("skills", "STRING", mode="REPEATED"),
    bigquery.SchemaField("posted_updated_at", "TIMESTAMP", mode="NULLABLE"),
    bigquery.SchemaField("first_seen_at", "TIMESTAMP", mode="REQUIRED"),
    bigquery.SchemaField("last_seen_at", "TIMESTAMP", mode="REQUIRED"),
]

HTML_TAG_RE = re.compile(r"<[^>]+>")
WHITESPACE_RE = re.compile(r"\s+")
EXP_AFTER_RE = re.compile(
    r"(?:\b(?P<qual>minimum|min\.?|at\s+least)\s+(?:of\s+)?)?"
    r"\b(?P<low>\d{1,2})\s*(?:(?:-|–|—|\bto\b)\s*(?P<high>\d{1,2}))?"
    r"\s*(?P<plus>\+)?\s*(?:years?|yrs?)\b"
    r"(?:\s+of)?(?:\s+[^\s.;:]+){0,4}\s+(?:experience|exp)\b",
    re.IGNORECASE,
)
EXP_BEFORE_RE = re.compile(
    r"\b(?:experience|exp)\s*(?:required|needed|level)?\s*[:\-–—]\s*"
    r"(?P<low>\d{1,2})\s*(?:(?:-|–|—|\bto\b)\s*(?P<high>\d{1,2}))?"
    r"\s*(?P<plus>\+)?\s*(?:years?|yrs?)\b",
    re.IGNORECASE,
)
FRESHER_RE = re.compile(r"\b(?:freshers?|fresh\s+graduates?)\b", re.IGNORECASE)

def clean_html(raw_html: str | None) -> str:
    """Unescape HTML entities, strip HTML tags, and normalise whitespace."""
    if not raw_html:
        return ""

    # Unescape twice to handle double-encoded Greenhouse fields (e.g. &amp;lt;p&amp;gt;)
    text = html.unescape(html.unescape(raw_html))
    text = HTML_TAG_RE.sub(" ", text)
    return WHITESPACE_RE.sub(" ", text).strip()

def normalise_india_location(
    raw_location: str | None, filters_cfg: dict
) -> str | None:
    """Return a canonical Indian city name if the job is in India, else None."""
    if not raw_location:
        return None

    loc_lower = raw_location.strip().lower()
    city_aliases = filters_cfg.get("city_aliases", {})
    target_locations = filters_cfg.get("target_locations", [])

    # 1. Check specific city and India-remote aliases first (longest match first)
    for alias, canonical_city in sorted(
        city_aliases.items(), key=lambda item: len(item[0]), reverse=True
    ):
        if re.search(rf"\b{re.escape(alias.lower())}\b", loc_lower):
            return canonical_city

    # 2. Fallback for generic India postings (e.g., "India" or "India (Remote)")
    for target in target_locations:
        if re.search(rf"\b{re.escape(target.lower())}\b", loc_lower):
            if re.search(r"\bremote\b", loc_lower):
                return "India Remote"
            return "India"

    return None

def parse_experience_years(clean_text: str) -> tuple[int | None, int | None]:
    """Extract (min_exp_years, max_exp_years) from a cleaned job description."""
    if not clean_text:
        return (None, None)

    matches: list[tuple[int, int | None]] = []
    for pattern in (EXP_AFTER_RE, EXP_BEFORE_RE):
        for match in pattern.finditer(clean_text):
            low = int(match.group("low"))
            high_str = match.group("high")
            has_plus = bool(match.group("plus"))
            has_qual = bool(match.groupdict().get("qual"))

            if low > 15:
                continue

            if high_str is not None:
                high: int | None = int(high_str)
                if high < low or high > 20:
                    continue
            elif has_plus or has_qual:
                high = None
            else:
                high = low

            matches.append((low, high))

    if matches:
        return max(
            matches,
            key=lambda pair: (pair[0], pair[1] if pair[1] is not None else 99),
        )

    if FRESHER_RE.search(clean_text):
        return (0, 0)

    return (None, None)

def is_target_fresher_role(
    title: str | None,
    min_exp: int | None,
    max_exp: int | None,
    filters_cfg: dict,
) -> bool:
    """Return True if the job matches target DE titles and 0-2 yr fresher rules."""
    if not title:
        return False

    title_lower = title.strip().lower()
    include_keywords = filters_cfg.get("include_title_keywords", [])
    exclude_keywords = filters_cfg.get("exclude_seniority_keywords", [])
    max_allowed = filters_cfg.get("max_experience_years", 2)

    if not any(kw.lower() in title_lower for kw in include_keywords):
        return False

    for keyword in exclude_keywords:
        kw = keyword.strip().lower()
        if not kw:
            continue
        prefix = r"(?<!\w)" if kw[0].isalnum() else ""
        suffix = r"(?!\w)" if kw[-1].isalnum() else ""
        pattern = rf"{prefix}{re.escape(kw)}{suffix}"
        if re.search(pattern, title_lower):
            return False

    if min_exp is not None and min_exp > max_allowed:
        return False
    
    return max_exp is None or max_exp <= max_allowed


def extract_skills(
    clean_text: str, skills_cfg: dict[str, list[str]]
) -> list[str]:
    """Extract sorted canonical skills from cleaned text using word boundaries."""
    if not clean_text or not skills_cfg:
        return []

    text_lower = clean_text.lower()
    found: list[str] = []

    for canonical_skill, aliases in skills_cfg.items():
        for alias in aliases:
            alias_clean = alias.strip().lower()
            if not alias_clean:
                continue
            prefix = r"(?<!\w)" if alias_clean[0].isalnum() else ""
            suffix = r"(?!\w)" if alias_clean[-1].isalnum() else ""
            pattern = rf"{prefix}{re.escape(alias_clean)}{suffix}"
            if re.search(pattern, text_lower):
                found.append(canonical_skill)
                break

    return sorted(found)

def transform_bronze_record(
    job: dict,
    board_token: str,
    ingested_at: str,
    config: dict,
    source: str = "greenhouse",
) -> dict | None:
    """Clean, filter, and map one raw Greenhouse job dict to the Silver schema."""
    job_id = job.get("id")
    title = (job.get("title") or "").strip()
    apply_url = (job.get("absolute_url") or "").strip()
    if not job_id or not title or not apply_url:
        return None

    filters_cfg = config.get("filters", {})
    skills_cfg = config.get("skills", {})

    location_obj = job.get("location") or {}
    raw_location = (location_obj.get("name") or "").strip() or None
    city = normalise_india_location(raw_location, filters_cfg)
    if not city:
        return None

    clean_desc = clean_html(job.get("content"))
    min_exp, max_exp = parse_experience_years(clean_desc)

    if not is_target_fresher_role(title, min_exp, max_exp, filters_cfg):
        return None

    skills = extract_skills(f"{title} {clean_desc}", skills_cfg)
    posted_updated_at = (job.get("updated_at") or "").strip() or None

    return {
        "source": source,
        "job_id": str(job_id),
        "company": board_token,
        "title": title,
        "raw_location": raw_location,
        "city": city,
        "apply_url": apply_url,
        "min_exp_years": min_exp,
        "max_exp_years": max_exp,
        "skills": skills,
        "posted_updated_at": posted_updated_at,
        "first_seen_at": ingested_at,
        "last_seen_at": ingested_at,
    }

def find_latest_bronze_prefix(
    storage_client: storage.Client, bucket_name: str
) -> str | None:
    """Return the latest dt=YYYY-MM-DD/hr=HH/ prefix under raw/greenhouse/."""
    partitions: set[str] = set()
    for blob in storage_client.list_blobs(bucket_name, prefix="raw/greenhouse/"):
        match = PARTITION_RE.match(blob.name)
        if match:
            partitions.add(match.group(1))
    return max(partitions) if partitions else None


def read_bronze_partition(
    storage_client: storage.Client,
    bucket_name: str,
    prefix: str,
    config: dict,
) -> tuple[list[dict], int]:
    """Read all JSON files in a Bronze partition and return deduplicated Silver rows."""
    deduped: dict[tuple[str, str], dict] = {}
    total_raw = 0

    for blob in storage_client.list_blobs(bucket_name, prefix=prefix):
        if not blob.name.endswith(".json"):
            continue

        payload = json.loads(blob.download_as_text())
        if isinstance(payload, dict):
            jobs = payload.get("jobs", [])
            board_token = payload.get("board_token") or Path(blob.name).stem
            ingested_at = payload.get("ingested_at_utc") or payload.get("ingested_at")
        else:
            jobs = payload
            board_token = Path(blob.name).stem
            ingested_at = None

        if not ingested_at:
            ts = blob.updated or datetime.now(UTC)
            ingested_at = ts.astimezone(UTC).isoformat()

        total_raw += len(jobs)
        for job in jobs:
            record = transform_bronze_record(job, board_token, ingested_at, config)
            if record:
                deduped[(record["source"], record["job_id"])] = record

    return list(deduped.values()), total_raw


def load_and_merge_to_bigquery(
    bq_client: bigquery.Client,
    project_id: str,
    dataset_id: str,
    rows: list[dict],
    location: str = "us-central1",
) -> int:
    """Load Silver rows to staging and MERGE idempotently into jobs_clean."""
    if not rows:
        logger.info("No matching fresher India jobs to load.")
        return 0

    staging_id = f"{project_id}.{dataset_id}.jobs_staging"
    target_id = f"{project_id}.{dataset_id}.jobs_clean"

    load_config = bigquery.LoadJobConfig(
        schema=SILVER_SCHEMA,
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
    )

    try:
        load_job = bq_client.load_table_from_json(
            rows, staging_id, job_config=load_config, location=location
        )
        load_job.result()

        merge_sql = f"""
        MERGE `{target_id}` AS T
        USING `{staging_id}` AS S
        ON T.source = S.source AND T.job_id = S.job_id
        WHEN MATCHED THEN
          UPDATE SET
            company = S.company,
            title = S.title,
            raw_location = S.raw_location,
            city = S.city,
            apply_url = S.apply_url,
            min_exp_years = S.min_exp_years,
            max_exp_years = S.max_exp_years,
            skills = S.skills,
            posted_updated_at = S.posted_updated_at,
            last_seen_at = S.last_seen_at
        WHEN NOT MATCHED THEN
          INSERT (
            source, job_id, company, title, raw_location, city, apply_url,
            min_exp_years, max_exp_years, skills, posted_updated_at,
            first_seen_at, last_seen_at
          )
          VALUES (
            S.source, S.job_id, S.company, S.title, S.raw_location, S.city,
            S.apply_url, S.min_exp_years, S.max_exp_years, S.skills,
            S.posted_updated_at, S.first_seen_at, S.last_seen_at
          )
        """
        bq_client.query(merge_sql, location=location).result()
    finally:
        bq_client.delete_table(staging_id, not_found_ok=True)

    return len(rows)


def run_silver_transform(prefix: str | None = None) -> None:
    """Orchestrate Bronze -> Silver transformation for one hourly partition."""
    load_dotenv()

    project_id = os.getenv("GCP_PROJECT_ID")
    bucket_name = os.getenv("GCS_BRONZE_BUCKET")
    silver_dataset = os.getenv("BQ_DATASET_SILVER")
    if not project_id or not bucket_name or not silver_dataset:
        raise ValueError(
            "Missing GCP_PROJECT_ID, GCS_BRONZE_BUCKET, or BQ_DATASET_SILVER in .env"
        )

    config_path = Path("config/sources.yaml")
    with config_path.open("r", encoding="utf-8") as fh:
        config = yaml.safe_load(fh)

    storage_client = storage.Client(project=project_id)
    bq_client = bigquery.Client(project=project_id)

    target_prefix = prefix or find_latest_bronze_prefix(storage_client, bucket_name)
    if not target_prefix:
        logger.warning("No Bronze partitions found in gs://%s/raw/greenhouse/", bucket_name)
        return

    logger.info("Reading Bronze partition: gs://%s/%s", bucket_name, target_prefix)
    silver_rows, total_raw = read_bronze_partition(
        storage_client, bucket_name, target_prefix, config
    )
    logger.info(
        "Transformed %d raw jobs -> %d fresher India DE jobs",
        total_raw,
        len(silver_rows),
    )

    merged_count = load_and_merge_to_bigquery(
        bq_client, project_id, silver_dataset, silver_rows
    )
    logger.info("Merged %d rows into %s.%s.jobs_clean", merged_count, project_id, silver_dataset)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
    )
    parser = argparse.ArgumentParser(
        description="Transform Bronze Greenhouse JSON into BigQuery Silver jobs."
    )
    parser.add_argument(
        "--prefix",
        help="Optional GCS prefix (e.g., raw/greenhouse/dt=2026-12-14/hr=10/).",
    )
    args = parser.parse_args()
    run_silver_transform(prefix=args.prefix)


if __name__ == "__main__":
    main()