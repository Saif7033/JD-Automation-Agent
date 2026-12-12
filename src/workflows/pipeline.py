"""End-to-end & recurring job discovery pipeline (Feature 6)."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from src.agents.application_tracker import ApplicationTrackingAgent
from src.agents.job_discovery import JobDiscoveryAgent
from src.agents.pdf_company_extractor import PDFCompanyExtractor, find_input_pdfs
from src.agents.resume_cover_letter import ResumeCoverLetterAgent
from src.agents.resume_matcher import ResumeMatchingAgent
from src.candidate.profile import load_preferences, load_verified_profile
from src.config import DB_PATH, INPUT_DIR, OUTPUT_DIR, setup_logging
from src.models import ApplyRecommendation, JobListing, MatchResult, VerificationStatus
from src.reports.exporter import export_all_reports

logger = setup_logging(__name__)


def run_discovery_pipeline(
    pdf_path: Optional[Path] = None,
    limit_companies: Optional[int] = None,
    high_match_threshold: float = 75.0,
    run_type: str = "manual_research",
    db_path: Optional[Path] = None,
    output_dir: Optional[Path] = None,
) -> dict:
    """Execute Phases 1-5 + 7-8 pipeline and report genuinely new high-match jobs."""
    out = output_dir or OUTPUT_DIR
    target_db = db_path or DB_PATH

    profile = load_verified_profile()
    prefs = load_preferences()

    tracker = ApplicationTrackingAgent(db_path=target_db)
    tracker.sync_candidate_profile(profile)

    resume_agent = ResumeCoverLetterAgent()
    variants = resume_agent.ensure_base_resume_variants(profile, out_dir=out / "resume_versions")
    tracker.sync_resume_versions(variants)

    extractor = PDFCompanyExtractor()
    pdfs = [pdf_path] if pdf_path else find_input_pdfs(INPUT_DIR)
    if not pdfs:
        raise FileNotFoundError(f"No company/shortlist PDFs found in {INPUT_DIR}")

    all_records = []
    for p in pdfs:
        recs, _ = extractor.extract_from_pdf(p)
        all_records.extend(recs)

    extractor.export_csv(
        all_records,
        output_csv=out / "extracted_companies.csv",
        report_csv=out / "company_extraction_report.csv",
    )
    tracker.upsert_companies(all_records)

    discovery_agent = JobDiscoveryAgent()
    discovered_jobs: list[JobListing] = discovery_agent.discover_from_company_records(
        all_records,
        limit=limit_companies,
        reference_date=date.today(),
    )

    checked_records = all_records[:limit_companies] if limit_companies else all_records
    for rec in checked_records:
        tracker.mark_company_checked(rec.normalized_url, "checked")

    matcher = ResumeMatchingAgent()
    ranked: list[tuple[JobListing, MatchResult]] = matcher.rank_jobs(discovered_jobs, profile, prefs)

    new_cnt, upd_cnt, newly_added = tracker.upsert_jobs(ranked)
    new_uids = {j.job_uid for j in newly_added}

    high_match_notifications = []
    for job, match in ranked:
        if (
            job.job_uid in new_uids
            and job.verification_status == VerificationStatus.VERIFIED_ACTIVE
            and match.recommendation in (ApplyRecommendation.APPLY, ApplyRecommendation.APPLY_WITH_CAUTION)
            and match.total_score >= high_match_threshold
        ):
            high_match_notifications.append(
                {
                    "company_name": job.company_name,
                    "job_title": job.job_title,
                    "score": match.total_score,
                    "recommendation": match.recommendation.value,
                    "apply_url": job.apply_url,
                    "notified_at": datetime.now().isoformat(timespec="seconds"),
                }
            )

    if high_match_notifications:
        notif_path = out / "new_high_match_notifications.json"
        notif_path.write_text(json.dumps(high_match_notifications, indent=2), encoding="utf-8")

    active_count = sum(
        1 for j in discovered_jobs if j.verification_status == VerificationStatus.VERIFIED_ACTIVE
    )
    failed_count = sum(
        1
        for j in discovered_jobs
        if j.verification_status in (VerificationStatus.UNREACHABLE, VerificationStatus.BLOCKED_OR_GATED)
    )

    tracker.log_research_run(
        run_type=run_type,
        source_input=", ".join(p.name for p in pdfs),
        companies_checked=len(checked_records),
        active_jobs_found=active_count,
        new_jobs_added=new_cnt,
        failed_checks=failed_count,
        notes=f"Updated={upd_cnt}; High-match new notifications={len(high_match_notifications)}",
    )

    exported = export_all_reports(db_path=target_db, output_dir=out)

    return {
        "companies_extracted": len(all_records),
        "companies_checked": len(checked_records),
        "jobs_discovered": len(discovered_jobs),
        "active_jobs": active_count,
        "new_jobs_added": new_cnt,
        "updated_jobs": upd_cnt,
        "high_match_notifications": high_match_notifications,
        "exports": {k: str(v) for k, v in exported.items()},
    }
