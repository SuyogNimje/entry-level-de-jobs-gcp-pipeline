import json
import logging
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import requests
import yaml
from dotenv import load_dotenv
from google.api_core.exceptions import GoogleCloudError
from google.cloud import storage

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger(__name__)

CONFIG_PATH = Path("config/sources.yaml")
REQUEST_TIMEOUT_SECONDS = 30

def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    """Read pipeline configuration from config/sources.yaml"""
    with path.open("r", encoding="utf-8") as file:
        return yaml.safe_load(file)

def fetch_greenhouse_jobs(base_url: str, board_token: str) -> dict[str, Any]:
    """Call the public Greenhouse Job Board API for one company"""
    url = base_url.format(board_token=board_token)
    response = requests.get(url, timeout=REQUEST_TIMEOUT_SECONDS)
    response.raise_for_status()
    return response.json()

def build_bronze_payload(
    board_token: str,
    raw_data: dict[str, Any],
    run_ts: datetime,
) -> dict[str, Any]:
    """Attach ingestion metadata while keeping raw job records untouched."""
    jobs = raw_data.get("jobs", [])
    return {
        "source": "greenhouse",
        "board_token": board_token,
        "ingested_at_utc": run_ts.isoformat(),
        "job_count": len(jobs),
        "jobs": jobs,
    }

def upload_json_to_gcs(
    client: storage.Client,
    bucket_name: str,
    blob_path: str,
    payload: dict[str, Any],
) -> str:
    """Upload a JSON dictionary directly from memory into GCS"""
    bucket = client.bucket(bucket_name)
    blob = bucket.blob(blob_path)
    blob.upload_from_string(
        data=json.dumps(payload, ensure_ascii=False),
        content_type="application/json",
    )
    return f"gs://{bucket_name}/{blob_path}"

def run_ingestion() -> None:
    """Fetch all configured Greenhouse boards and land raw snapshots in GCS."""
    load_dotenv()

    project_id = os.getenv("GCP_PROJECT_ID")
    bucket_name = os.getenv("GCS_BRONZE_BUCKET")
    if not project_id or not bucket_name:
        raise ValueError("GCP_PROJECT_ID and GCS_BUCKET_NAME must be set in .env")

    config = load_config()
    gh_config = config["sources"]["greenhouse"]
    base_url = gh_config["base_url"]
    board_tokens = gh_config["board_tokens"]

    run_ts = datetime.now(UTC)
    date_part = run_ts.strftime("%Y-%m-%d")
    hour_part = run_ts.strftime("%H")

    storage_client = storage.Client(project=project_id)
    succeeded = 0
    failed = 0

    for token in board_tokens:
        try:
            logger.info("Fetching jobs for boards: %s", token)
            raw_data = fetch_greenhouse_jobs(base_url, token)
            payload = build_bronze_payload(token, raw_data, run_ts)

            blob_path = f"raw/greenhouse/dt={date_part}/hr={hour_part}/{token}.json"
            gcs_uri = upload_json_to_gcs(storage_client, bucket_name, blob_path, payload)

            logger.info("Uploaded %d jobs to %s", payload["job_count"], gcs_uri)
            succeeded += 1
        except requests.RequestException as exc:
            logger.error("API request failed for '%s': %s", token, exc)
            failed +=1
        except (GoogleCloudError, ValueError) as exc:
            logger.error("GCS upload or JSON error for '%s': %s", token, exc)
            failed += 1

    logger.info("Bronze ingestion finished | succeeded=%d | failed=%d", succeeded, failed)

if __name__ == "__main__":
    run_ingestion()
