"""Tests for SQLite persistence and Agent 7 (Application Tracking)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from src.agents.application_tracker import ApplicationTrackingAgent
from src.agents.pdf_company_extractor import PDFCompanyExtractor
from src.agents.resume_cover_letter import ResumeCoverLetterAgent
from src.agents.resume_matcher import ResumeMatchingAgent
from src.candidate.profile import load_preferences, load_verified_profile
from src.config import INPUT_DIR, OUTPUT_DIR
from src.models import JobListing
from src.storage.database import get_connection


def test_sqlite_schema_and_tracking_lifecycle(tmp_path: Path) -> None:
    db_file = tmp_path / "test_tracker.db"
    tracker = ApplicationTrackingAgent(db_path=db_file)

    expected_tables = {
        "companies",
        "job_listings",
        "job_skills",
        "candidate_profile",
        "resume_versions",
        "applications",
        "application_answers",
        "recruiter_contacts",
        "follow_ups",
        "research_logs",
    }
    with sqlite3.connect(str(db_file)) as conn:
        found = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    assert expected_tables.issubset(found)

    profile = load_verified_profile()
    tracker.sync_candidate_profile(profile)

    gen = ResumeCoverLetterAgent()
    variants = gen.ensure_base_resume_variants(profile, out_dir=tmp_path / "variants")
    tracker.sync_resume_versions(variants)

    pdf_path = tmp_path / "companies.pdf"
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 60), "OakNorth: https://jobs.ashbyhq.com/oaknorth/1")
    doc.save(str(pdf_path))
    doc.close()

    records, _ = PDFCompanyExtractor().extract_from_pdf(pdf_path)
    tracker.upsert_companies(records)
    tracker.mark_company_checked(records[0].normalized_url, "ok")

    from src.models import VerificationStatus

    jobs = [
        JobListing(
            job_uid=f"uid-{i}",
            company_name=comp,
            job_title="AI Intern",
            category="Generative AI Engineer",
            location="India",
            work_mode="Remote",
            mandatory_skills=["Python", "LangChain"],
            all_skills=["Python", "LangChain"],
            accepts_undergrad=True,
            jd_url=f"https://example.com/jd/{i}",
            apply_url=f"https://example.com/apply/{i}",
            verification_status=VerificationStatus.VERIFIED_ACTIVE if i < 4 else VerificationStatus.EXPIRED_OR_CLOSED,
            jd_text="Python LangChain Gen AI internship.",
        )
        for i, comp in enumerate(["OakNorth", "Nexaora", "Codeatrix", "Evolvra", "Labcorp"])
    ]
    ranked = ResumeMatchingAgent().rank_jobs(jobs, profile, load_preferences())
    new_cnt, upd_cnt, _ = tracker.upsert_jobs(ranked)
    assert new_cnt == 5 and upd_cnt == 0

    # Re-upserting same jobs must update, not duplicate
    new_cnt2, upd_cnt2, _ = tracker.upsert_jobs(ranked)
    assert new_cnt2 == 0 and upd_cnt2 == 5

    top_job, top_match = ranked[0]
    pack = gen.build_application_pack(profile, top_job, top_match)
    app_id1 = tracker.record_prepared_application(top_job, pack)
    app_id2 = tracker.record_prepared_application(top_job, pack)
    assert app_id1 == app_id2  # No duplicate application row

    tracker.update_application_status(top_job.job_uid, "submitted_manually", notes="Applied on portal")
    contact_id = tracker.add_recruiter_contact(
        company_name=top_job.company_name,
        outreach_message=pack.recruiter_message,
    )
    fu_id = tracker.add_follow_up(app_id1, "2026-12-20", channel="Email", notes="Polite follow-up")
    log_id = tracker.log_research_run("manual_test", "sample.pdf", 5, 4, new_cnt, 0)
    assert contact_id > 0 and fu_id > 0 and log_id > 0

    kpis = tracker.get_dashboard_metrics()
    assert kpis["total_companies_extracted"] == 1
    assert kpis["companies_successfully_checked"] == 1
    assert kpis["active_vacancies_found"] == 4
    assert kpis["applications_submitted"] == 1

    with get_connection(db_file) as conn:
        app_row = conn.execute("SELECT status, applied_date FROM applications WHERE id=?", (app_id1,)).fetchone()
        assert app_row["status"] == "submitted_manually"
        assert app_row["applied_date"] is not None
