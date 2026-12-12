"""Agent 7: Application Tracking Agent.

Persists extracted companies, discovered jobs, skills, candidate profile,
resume variants, prepared/submitted applications, screening answers,
recruiter contacts, follow-ups, and research logs in SQLite without duplicates.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Optional

from src.config import DB_PATH, setup_logging
from src.models import (
    ApplicationQuestionAnswer,
    CandidateProfile,
    CompanyRecord,
    JobListing,
    MatchResult,
    TailoredApplicationPack,
    VerificationStatus,
)
from src.storage.database import get_connection, init_db

logger = setup_logging(__name__)

VALID_APPLICATION_STATUSES = (
    "prepared",
    "awaiting_approval",
    "submitted_manually",
    "recruiter_response",
    "interview",
    "rejected",
    "withdrawn",
)


class ApplicationTrackingAgent:
    """Agent 7: Manages persistent SQLite tracking and duplicate prevention."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = db_path or DB_PATH
        init_db(self.db_path)

    def sync_candidate_profile(self, profile: CandidateProfile) -> None:
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO candidate_profile (
                    id, name, email, phone, linkedin_url, github_url, city,
                    degree, institution, education_period, graduation_date, cgpa,
                    skills_json, projects_json, experience_json, cv_source, updated_at
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name,
                    email=excluded.email,
                    phone=excluded.phone,
                    linkedin_url=excluded.linkedin_url,
                    github_url=excluded.github_url,
                    city=excluded.city,
                    degree=excluded.degree,
                    institution=excluded.institution,
                    education_period=excluded.education_period,
                    graduation_date=excluded.graduation_date,
                    cgpa=excluded.cgpa,
                    skills_json=excluded.skills_json,
                    projects_json=excluded.projects_json,
                    experience_json=excluded.experience_json,
                    cv_source=excluded.cv_source,
                    updated_at=datetime('now')
                """,
                (
                    profile.name,
                    profile.email,
                    profile.phone,
                    profile.linkedin_url,
                    profile.github_url,
                    profile.city,
                    profile.degree,
                    profile.institution,
                    profile.education_period,
                    profile.graduation_date,
                    profile.cgpa,
                    json.dumps(profile.skills_by_category),
                    json.dumps([p.model_dump() for p in profile.projects]),
                    json.dumps([e.model_dump() for e in profile.experience]),
                    profile.cv_source,
                ),
            )

    def sync_resume_versions(self, variants: dict[str, Path]) -> None:
        with get_connection(self.db_path) as conn:
            for variant_name, file_path in variants.items():
                conn.execute(
                    """
                    INSERT INTO resume_versions (variant_name, file_path, target_category, updated_at)
                    VALUES (?, ?, ?, datetime('now'))
                    ON CONFLICT(variant_name) DO UPDATE SET
                        file_path=excluded.file_path,
                        updated_at=datetime('now')
                    """,
                    (variant_name, str(file_path), variant_name.replace(" Resume", "")),
                )

    def upsert_companies(self, records: list[CompanyRecord]) -> int:
        with get_connection(self.db_path) as conn:
            for r in records:
                company_key = f"{r.company_name.strip().lower()}|{r.normalized_url.lower()}"
                conn.execute(
                    """
                    INSERT INTO companies (
                        company_key, company_name, url, normalized_url, link_category,
                        ats_platform, source_pdf, source_pages, is_valid_url,
                        validation_error, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
                    ON CONFLICT(company_key) DO UPDATE SET
                        link_category=excluded.link_category,
                        ats_platform=excluded.ats_platform,
                        source_pages=excluded.source_pages,
                        is_valid_url=excluded.is_valid_url,
                        validation_error=excluded.validation_error,
                        updated_at=datetime('now')
                    """,
                    (
                        company_key,
                        r.company_name,
                        r.url,
                        r.normalized_url,
                        r.link_category.value,
                        r.ats_platform,
                        r.source_pdf,
                        ", ".join(str(p) for p in r.source_pages),
                        1 if r.is_valid_url else 0,
                        r.validation_error,
                    ),
                )
        return len(records)

    def mark_company_checked(self, normalized_url: str, status: str) -> None:
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                UPDATE companies
                SET last_checked=datetime('now'), check_status=?, updated_at=datetime('now')
                WHERE normalized_url=?
                """,
                (status, normalized_url),
            )

    def upsert_jobs(
        self,
        paired_jobs: list[tuple[JobListing, Optional[MatchResult]]],
    ) -> tuple[int, int, list[JobListing]]:
        """Persist jobs and skills; return (new_count, updated_count, new_jobs)."""
        new_count = 0
        updated_count = 0
        newly_added: list[JobListing] = []

        with get_connection(self.db_path) as conn:
            for job, match in paired_jobs:
                exists = conn.execute(
                    "SELECT 1 FROM job_listings WHERE job_uid=?",
                    (job.job_uid,),
                ).fetchone()
                if exists:
                    updated_count += 1
                else:
                    new_count += 1
                    newly_added.append(job)

                accepts_int = None if job.accepts_undergrad is None else (1 if job.accepts_undergrad else 0)
                conn.execute(
                    """
                    INSERT INTO job_listings (
                        job_uid, company_name, job_title, category, location, experience,
                        employment_type, work_mode, posted_date, posted_days_ago,
                        application_deadline, salary, accepts_undergrad, eligibility_notes,
                        jd_url, apply_url, source, ats_platform, external_job_id,
                        verification_status, verification_notes, jd_text,
                        match_score, match_explanation, recommendation, resume_recommendation,
                        last_checked
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(job_uid) DO UPDATE SET
                        verification_status=excluded.verification_status,
                        verification_notes=excluded.verification_notes,
                        posted_days_ago=excluded.posted_days_ago,
                        match_score=COALESCE(excluded.match_score, job_listings.match_score),
                        match_explanation=COALESCE(excluded.match_explanation, job_listings.match_explanation),
                        recommendation=COALESCE(excluded.recommendation, job_listings.recommendation),
                        resume_recommendation=COALESCE(excluded.resume_recommendation, job_listings.resume_recommendation),
                        last_checked=excluded.last_checked
                    """,
                    (
                        job.job_uid,
                        job.company_name,
                        job.job_title,
                        job.category,
                        job.location,
                        job.experience,
                        job.employment_type,
                        job.work_mode,
                        job.posted_date,
                        job.posted_days_ago,
                        job.application_deadline,
                        job.salary,
                        accepts_int,
                        job.eligibility_notes,
                        job.jd_url,
                        job.apply_url,
                        job.source,
                        job.ats_platform,
                        job.external_job_id,
                        job.verification_status.value,
                        job.verification_notes,
                        job.jd_text,
                        match.total_score if match else None,
                        match.match_explanation if match else None,
                        match.recommendation.value if match else None,
                        match.recommended_resume_variant if match else None,
                        job.last_checked,
                    ),
                )

                matched_lower = {s.lower() for s in (match.matching_skills if match else [])}
                for req_type, skills in (("mandatory", job.mandatory_skills), ("preferred", job.preferred_skills)):
                    for skill in skills:
                        conn.execute(
                            """
                            INSERT INTO job_skills (job_uid, skill_name, requirement_type, is_matched)
                            VALUES (?, ?, ?, ?)
                            ON CONFLICT(job_uid, skill_name, requirement_type) DO UPDATE SET
                                is_matched=excluded.is_matched
                            """,
                            (job.job_uid, skill, req_type, 1 if skill.lower() in matched_lower else 0),
                        )

        return new_count, updated_count, newly_added

    def record_prepared_application(
        self,
        job: JobListing,
        pack: TailoredApplicationPack,
        status: str = "awaiting_approval",
        notes: Optional[str] = None,
    ) -> int:
        """Create or update an application record without duplicating job_uid."""
        if status not in VALID_APPLICATION_STATUSES:
            raise ValueError(f"Invalid application status: {status}")

        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO applications (
                    job_uid, company_name, job_title, apply_url, ats_platform,
                    status, resume_variant, resume_path, cover_letter_path,
                    approval_status, notes, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'awaiting_approval', ?, datetime('now'))
                ON CONFLICT(job_uid) DO UPDATE SET
                    status=excluded.status,
                    resume_variant=excluded.resume_variant,
                    resume_path=excluded.resume_path,
                    cover_letter_path=excluded.cover_letter_path,
                    notes=COALESCE(excluded.notes, applications.notes),
                    updated_at=datetime('now')
                """,
                (
                    job.job_uid,
                    job.company_name,
                    job.job_title,
                    job.apply_url,
                    job.ats_platform,
                    status,
                    pack.resume_variant,
                    pack.resume_path,
                    pack.cover_letter_path,
                    notes,
                ),
            )
            self._save_answers_in_conn(conn, job.job_uid, pack.question_answers)
            row = conn.execute("SELECT id FROM applications WHERE job_uid=?", (job.job_uid,)).fetchone()
            return int(row["id"])

    def _save_answers_in_conn(
        self,
        conn,
        job_uid: str,
        answers: list[ApplicationQuestionAnswer],
    ) -> None:
        for qa in answers:
            conn.execute(
                """
                INSERT INTO application_answers (job_uid, question, answer, needs_user_input, prompt_for_user, updated_at)
                VALUES (?, ?, ?, ?, ?, datetime('now'))
                ON CONFLICT(job_uid, question) DO UPDATE SET
                    answer=excluded.answer,
                    needs_user_input=excluded.needs_user_input,
                    prompt_for_user=excluded.prompt_for_user,
                    updated_at=datetime('now')
                """,
                (job_uid, qa.question, qa.answer, 1 if qa.needs_user_input else 0, qa.prompt_for_user),
            )

    def update_application_status(
        self,
        job_uid: str,
        status: str,
        applied_date: Optional[str] = None,
        approval_status: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> None:
        if status not in VALID_APPLICATION_STATUSES:
            raise ValueError(f"Invalid application status: {status}")
        effective_date = applied_date
        if status == "submitted_manually" and not effective_date:
            effective_date = datetime.now().date().isoformat()
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                UPDATE applications
                SET status=?,
                    applied_date=COALESCE(?, applied_date),
                    approval_status=COALESCE(?, approval_status),
                    notes=COALESCE(?, notes),
                    updated_at=datetime('now')
                WHERE job_uid=?
                """,
                (status, effective_date, approval_status, notes, job_uid),
            )

    def add_recruiter_contact(
        self,
        company_name: str,
        contact_name: Optional[str] = None,
        role_title: Optional[str] = None,
        email: Optional[str] = None,
        linkedin_url: Optional[str] = None,
        outreach_message: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> int:
        with get_connection(self.db_path) as conn:
            cur = conn.execute(
                """
                INSERT INTO recruiter_contacts (
                    company_name, contact_name, role_title, email, linkedin_url, outreach_message, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (company_name, contact_name, role_title, email, linkedin_url, outreach_message, notes),
            )
            return int(cur.lastrowid)

    def add_follow_up(
        self,
        application_id: int,
        follow_up_date: str,
        channel: str = "Email",
        notes: Optional[str] = None,
    ) -> int:
        with get_connection(self.db_path) as conn:
            cur = conn.execute(
                """
                INSERT INTO follow_ups (application_id, follow_up_date, channel, status, notes)
                VALUES (?, ?, ?, 'pending', ?)
                """,
                (application_id, follow_up_date, channel, notes),
            )
            return int(cur.lastrowid)

    def log_research_run(
        self,
        run_type: str,
        source_input: str,
        companies_checked: int,
        active_jobs_found: int,
        new_jobs_added: int,
        failed_checks: int,
        notes: Optional[str] = None,
    ) -> int:
        with get_connection(self.db_path) as conn:
            cur = conn.execute(
                """
                INSERT INTO research_logs (
                    run_type, source_input, companies_checked, active_jobs_found,
                    new_jobs_added, failed_checks, notes, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))
                """,
                (
                    run_type,
                    source_input,
                    companies_checked,
                    active_jobs_found,
                    new_jobs_added,
                    failed_checks,
                    notes,
                ),
            )
            return int(cur.lastrowid)

    def get_dashboard_metrics(self) -> dict[str, int]:
        """Return Feature 1 KPI metrics directly from SQLite."""
        with get_connection(self.db_path) as conn:
            total_companies = conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
            checked_companies = conn.execute(
                "SELECT COUNT(*) FROM companies WHERE last_checked IS NOT NULL"
            ).fetchone()[0]
            active_vacancies = conn.execute(
                "SELECT COUNT(*) FROM job_listings WHERE verification_status=?",
                (VerificationStatus.VERIFIED_ACTIVE.value,),
            ).fetchone()[0]
            matching_jobs = conn.execute(
                "SELECT COUNT(*) FROM job_listings WHERE recommendation IN ('APPLY', 'APPLY_WITH_CAUTION') AND verification_status=?",
                (VerificationStatus.VERIFIED_ACTIVE.value,),
            ).fetchone()[0]
            new_last_7d = conn.execute(
                "SELECT COUNT(*) FROM job_listings WHERE posted_days_ago IS NOT NULL AND posted_days_ago <= 7 AND verification_status=?",
                (VerificationStatus.VERIFIED_ACTIVE.value,),
            ).fetchone()[0]
            apps_pending = conn.execute(
                "SELECT COUNT(*) FROM applications WHERE status IN ('prepared', 'awaiting_approval')"
            ).fetchone()[0]
            apps_submitted = conn.execute(
                "SELECT COUNT(*) FROM applications WHERE status IN ('submitted_manually', 'recruiter_response', 'interview')"
            ).fetchone()[0]
            failed_checks = conn.execute(
                "SELECT COUNT(*) FROM job_listings WHERE verification_status IN (?, ?)",
                (VerificationStatus.UNREACHABLE.value, VerificationStatus.BLOCKED_OR_GATED.value),
            ).fetchone()[0]

        return {
            "total_companies_extracted": total_companies,
            "companies_successfully_checked": checked_companies,
            "active_vacancies_found": active_vacancies,
            "jobs_matching_profile": matching_jobs,
            "new_jobs_last_7_days": new_last_7d,
            "applications_pending": apps_pending,
            "applications_submitted": apps_submitted,
            "failed_website_checks": failed_checks,
        }
