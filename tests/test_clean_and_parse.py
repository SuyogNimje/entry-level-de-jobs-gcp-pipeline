from pathlib import Path

import pytest
import yaml

from src.transform.clean_and_parse import (
    clean_html,
    extract_skills,
    is_target_fresher_role,
    normalise_india_location,
    parse_experience_years,
    transform_bronze_record,
)


@pytest.fixture(scope="module")
def config() -> dict:
    config_path = Path("config/sources.yaml")
    with config_path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def test_clean_html_unescapes_and_strips_tags() -> None:
    raw = "&lt;p&gt;Looking for &lt;b&gt;Python&lt;/b&gt;&amp;nbsp;&amp;amp;&lt;br&gt;SQL&lt;/p&gt;"
    assert clean_html(raw) == "Looking for Python & SQL"
    assert clean_html(None) == ""
    assert clean_html("") == ""


def test_normalise_india_location(config: dict) -> None:
    filters = config["filters"]
    assert normalise_india_location("Bangalore, India", filters) == "Bengaluru"
    assert normalise_india_location("Gurgaon, HR", filters) == "Gurugram"
    assert normalise_india_location("Pune, Maharashtra", filters) == "Pune"
    assert normalise_india_location("India (Remote)", filters) == "India Remote"
    assert normalise_india_location("Indiana, USA", filters) is None
    assert normalise_india_location("Remote - US", filters) is None
    assert normalise_india_location(None, filters) is None


def test_parse_experience_years() -> None:
    assert parse_experience_years("0-2 years of data engineering experience") == (0, 2)
    assert parse_experience_years("5+ years of SQL experience") == (5, None)
    assert parse_experience_years("Experience: 3-5 years") == (3, 5)
    assert parse_experience_years("Freshers welcome to apply") == (0, 0)
    assert parse_experience_years("Python and BigQuery skills") == (None, None)


def test_is_target_fresher_role(config: dict) -> None:
    filters = config["filters"]
    assert is_target_fresher_role("Junior Data Engineer", 0, 2, filters) is True
    assert is_target_fresher_role("Data Engineer", None, None, filters) is True
    assert is_target_fresher_role("Data Engineer", 5, None, filters) is False
    assert is_target_fresher_role("Senior Data Engineer", 0, 1, filters) is False
    assert is_target_fresher_role("Data Engineer IV", None, None, filters) is False
    assert is_target_fresher_role("Software Engineer", 0, 1, filters) is False


def test_extract_skills_word_boundaries(config: dict) -> None:
    skills_cfg = config["skills"]
    text = "Strong Python, BigQuery, Google Cloud, and digital marketing skills."
    assert extract_skills(text, skills_cfg) == ["BigQuery", "GCP", "Python"]


def test_transform_bronze_record_valid_fresher_job(config: dict) -> None:
    job = {
        "id": 101,
        "title": "Junior Data Engineer - GCP",
        "location": {"name": "Bangalore, India"},
        "absolute_url": "https://example.com/jobs/101",
        "updated_at": "2026-12-14T10:00:00Z",
        "content": "&lt;p&gt;0-2 years of experience in Python, SQL and BigQuery.&lt;/p&gt;",
    }
    row = transform_bronze_record(
        job, "pubmatic", "2026-12-14T11:15:43+00:00", config
    )
    assert row is not None
    assert row["job_id"] == "101"
    assert row["city"] == "Bengaluru"
    assert row["min_exp_years"] == 0
    assert row["max_exp_years"] == 2
    assert row["skills"] == ["BigQuery", "GCP", "Python", "SQL"]


def test_transform_bronze_record_rejects_disguised_senior_and_non_india(
    config: dict,
) -> None:
    disguised_senior = {
        "id": 102,
        "title": "Data Engineer",
        "location": {"name": "Pune, India"},
        "absolute_url": "https://example.com/jobs/102",
        "content": "<p>Minimum 5+ years of data engineering experience required.</p>",
    }
    non_india = {
        "id": 103,
        "title": "Junior Data Engineer",
        "location": {"name": "San Francisco, CA"},
        "absolute_url": "https://example.com/jobs/103",
        "content": "<p>0-2 years of experience in Python and SQL.</p>",
    }
    assert (
        transform_bronze_record(
            disguised_senior, "wppmedia", "2026-12-14T11:15:43+00:00", config
        )
        is None
    )
    assert (
        transform_bronze_record(
            non_india, "stripe", "2026-12-14T11:15:43+00:00", config
        )
        is None
    )