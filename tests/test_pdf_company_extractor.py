"""Tests for Agent 1 (PDF & Company Extraction) and Verified Candidate Profile."""

from __future__ import annotations

import csv
from pathlib import Path

import pymupdf
import pytest

from src.agents.pdf_company_extractor import (
    PDFCompanyExtractor,
    classify_url,
    normalize_url,
    validate_url,
)
from src.candidate.profile import load_preferences, load_verified_profile
from src.config import INPUT_DIR
from src.models import LinkCategory


def test_url_validation_and_classification() -> None:
    ok, err = validate_url("https://jobs.ashbyhq.com/oaknorth/123")
    assert ok and err is None

    bad, err = validate_url("not-a-url")
    assert not bad and err is not None

    cat, platform = classify_url("https://jobs.ashbyhq.com/oaknorth/123")
    assert cat == LinkCategory.ATS_PORTAL
    assert platform == "Ashby"

    cat, platform = classify_url("https://careers.labcorp.com/intern-associate-data-analyst/job/2638244")
    assert cat == LinkCategory.OFFICIAL_CAREER_PAGE
    assert platform is None

    cat, platform = classify_url("https://internshala.com/internship/detail/example")
    assert cat == LinkCategory.THIRD_PARTY_JOB_BOARD
    assert platform == "Internshala"

    assert normalize_url("https://Example.COM/careers/") == "https://example.com/careers"


@pytest.mark.skipif(
    not (INPUT_DIR / "Saif Alam Job and Internship Shortlist (13 Dec 2026).pdf").exists(),
    reason="Local user shortlist PDF not present in CI",
)
def test_extract_from_real_shortlist_pdf(tmp_path: Path) -> None:
    pdf_path = INPUT_DIR / "Saif Alam Job and Internship Shortlist (13 Dec 2026).pdf"
    assert pdf_path.exists()

    extractor = PDFCompanyExtractor()
    records, summary = extractor.extract_from_pdf(pdf_path)

    assert summary.total_pages == 6
    assert summary.deduplicated_records == 21
    assert summary.invalid_urls == 0
    assert summary.ats_portals == 1
    assert summary.official_career_pages == 1
    assert summary.third_party_boards == 19

    companies = {r.company_name for r in records}
    # Ensure narrow-column word wraps were healed cleanly
    for expected in ("Graindigits", "OakNorth", "Codeatrix", "OpalCode", "Kidsneuron", "Labcorp", "Emerson"):
        assert expected in companies

    locations = {r.location for r in records if r.location}
    assert "Gurugram" in locations
    assert "Bengaluru" in locations

    out_csv, rep_csv = extractor.export_csv(
        records,
        output_csv=tmp_path / "extracted_companies.csv",
        report_csv=tmp_path / "company_extraction_report.csv",
    )
    assert out_csv.exists() and rep_csv.exists()

    with out_csv.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 21


def test_extract_generic_company_career_pdf_with_dedup(tmp_path: Path) -> None:
    pdf_path = tmp_path / "companies.pdf"
    doc = pymupdf.open()

    p1 = doc.new_page()
    p1.insert_text((50, 60), "Acme Corp: https://careers.acme.com/jobs")
    p1.insert_text((50, 90), "Beta Labs - https://boards.greenhouse.io/betalabs")

    p2 = doc.new_page()
    # Duplicate Acme entry on page 2 to verify page aggregation and dedup
    p2.insert_text((50, 60), "Acme Corp: https://careers.acme.com/jobs/")

    doc.save(str(pdf_path))
    doc.close()

    extractor = PDFCompanyExtractor()
    records, summary = extractor.extract_from_pdf(pdf_path)

    assert summary.total_raw_records == 3
    assert summary.deduplicated_records == 2

    by_name = {r.company_name: r for r in records}
    assert by_name["Acme Corp"].source_pages == [1, 2]
    assert by_name["Acme Corp"].link_category == LinkCategory.OFFICIAL_CAREER_PAGE
    assert by_name["Beta Labs"].ats_platform == "Greenhouse"


def test_verified_candidate_profile_and_preferences() -> None:
    profile = load_verified_profile()
    assert profile.name == "Saif Alam"
    assert profile.cgpa == 7.36
    assert len(profile.projects) == 3
    assert len(profile.experience) == 2
    assert "Python" in profile.all_skills
    assert "LangGraph" in profile.all_skills

    prefs = load_preferences()
    assert "Bhopal" in prefs["target_locations"]
    assert "AI Engineer" in prefs["target_roles"]
