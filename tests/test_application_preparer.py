"""Offline tests for Agent 6 (Application Preparation & Safety Gates)."""

from __future__ import annotations

import json
from pathlib import Path

from src.agents.application_preparer import (
    ApplicationPreparationAgent,
    detect_ats_platform,
)
from src.agents.resume_cover_letter import ResumeCoverLetterAgent
from src.agents.resume_matcher import ResumeMatchingAgent
from src.candidate.profile import load_verified_profile
from src.models import JobListing, VerificationStatus


def test_ats_platform_detection() -> None:
    assert detect_ats_platform("https://company.wd5.myworkdayjobs.com/job/1") == "Workday"
    assert detect_ats_platform("https://boards.greenhouse.io/acme/jobs/1") == "Greenhouse"
    assert detect_ats_platform("https://jobs.lever.co/acme/1") == "Lever"
    assert detect_ats_platform("https://jobs.smartrecruiters.com/Acme/1") == "SmartRecruiters"
    assert detect_ats_platform("https://careers-acme.icims.com/jobs/1") == "iCIMS"
    assert detect_ats_platform("https://acme.taleo.net/careersection/1") == "Taleo"
    assert detect_ats_platform("https://jobs.ashbyhq.com/oaknorth/1/application") == "Ashby"
    assert detect_ats_platform("https://apply.workable.com/acme/j/1") == "Workable"
    assert detect_ats_platform("https://acme.zohorecruit.com/jobs/1") == "Zoho Recruit"
    assert detect_ats_platform("https://internshala.com/internship/detail/1") == "Internshala"


def test_form_inspection_mapping_and_approval_gates(tmp_path: Path) -> None:
    profile = load_verified_profile()
    profile.email = profile.email or "candidate@example.com"
    job = JobListing(
        job_uid="prep-test-1",
        company_name="OakNorth",
        job_title="Intern - Gen AI",
        category="Generative AI Engineer",
        location="Gurugram",
        experience="0-1 yr",
        employment_type="INTERN",
        work_mode="Remote",
        mandatory_skills=["Python", "Generative AI"],
        all_skills=["Python", "Generative AI"],
        accepts_undergrad=True,
        jd_url="https://jobs.ashbyhq.com/oaknorth/1",
        apply_url="https://jobs.ashbyhq.com/oaknorth/1/application",
        verification_status=VerificationStatus.VERIFIED_ACTIVE,
        jd_text="Build Gen AI tools with Python.",
    )
    match = ResumeMatchingAgent().match_job(job, profile)
    gen = ResumeCoverLetterAgent()
    pack = gen.build_application_pack(profile, job, match)

    html = """
    <html><body>
      <form>
        <label for="name">Full Name</label><input id="name" type="text" required />
        <label for="email">Email</label><input id="email" type="email" required />
        <label for="phone">Phone</label><input id="phone" type="tel" />
        <label for="linkedin">LinkedIn URL</label><input id="linkedin" type="url" />
        <label for="resume">Upload Resume</label><input id="resume" type="file" required />
        <label for="stipend">Expected Stipend</label><input id="stipend" type="text" required />
        <label for="terms">I agree to the terms and privacy consent</label><input id="terms" type="checkbox" required />
      </form>
    </body></html>
    """
    preview = ApplicationPreparationAgent().prepare_from_html(job, profile, pack, html)
    assert preview.ats_platform == "Ashby"
    assert preview.automation_status == "ready_for_preview"
    assert preview.awaiting_user_approval is True
    assert preview.detected_fields_count == 7

    by_cat = {m.mapped_category: m for m in preview.mapped_fields}
    assert by_cat["full_name"].proposed_value == "Saif Alam"
    assert by_cat["email"].proposed_value == profile.email
    assert by_cat["resume_upload"].requires_explicit_approval is True
    assert by_cat["salary_expectation"].requires_user_input is True
    assert by_cat["salary_expectation"].requires_explicit_approval is True
    assert by_cat["legal_declaration"].requires_explicit_approval is True
    assert len(preview.approval_required_actions) >= 3


def test_captcha_or_login_wall_triggers_manual_checklist() -> None:
    profile = load_verified_profile()
    job = JobListing(
        job_uid="prep-test-2",
        company_name="Nexaora",
        job_title="Data Science - Internship (WFH)",
        category="Data Scientist",
        location="India",
        work_mode="Remote",
        jd_url="https://internshala.com/internship/detail/1",
        apply_url="https://internshala.com/internship/detail/1",
        verification_status=VerificationStatus.VERIFIED_ACTIVE,
        jd_text="Data science internship.",
    )
    match = ResumeMatchingAgent().match_job(job, profile)
    pack = ResumeCoverLetterAgent().build_application_pack(profile, job, match)

    blocked_html = """
    <html><body>
      <div class="g-recaptcha"></div>
      <p>Login to apply</p>
      <input type="password" name="password" />
    </body></html>
    """
    preview = ApplicationPreparationAgent().prepare_from_html(job, profile, pack, blocked_html)
    assert preview.automation_status == "manual_required"
    assert preview.blocker_reason is not None
    assert len(preview.manual_checklist) >= 4
