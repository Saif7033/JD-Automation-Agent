"""Tests for Agent 4 (Resume Matching) and Agent 5 (Resume & Cover Letter Generation)."""

from __future__ import annotations

import json
from pathlib import Path

import pymupdf

from src.agents.resume_cover_letter import ResumeCoverLetterAgent
from src.agents.resume_matcher import ResumeMatchingAgent
from src.candidate.profile import load_preferences, load_verified_profile
from src.config import OUTPUT_DIR
from src.models import ApplyRecommendation, JobListing, VerificationStatus


def test_missing_preferred_skill_does_not_reject() -> None:
    profile = load_verified_profile()
    matcher = ResumeMatchingAgent()

    job = JobListing(
        job_uid="pref-test-1",
        company_name="AnalyticsCo",
        job_title="Data Analyst Intern",
        category="Data Analyst",
        location="India",
        experience="0-1 years",
        employment_type="INTERN",
        work_mode="Remote",
        mandatory_skills=["Python", "SQL", "Pandas"],
        preferred_skills=["Power BI", "Tableau"],  # Not in Saif's verified CV
        all_skills=["Python", "SQL", "Pandas", "Power BI", "Tableau"],
        accepts_undergrad=True,
        jd_url="https://example.com/jd",
        apply_url="https://example.com/apply",
        verification_status=VerificationStatus.VERIFIED_ACTIVE,
        jd_text="Python SQL Pandas analytics internship. Preferred: Power BI, Tableau.",
    )
    res = matcher.match_job(job, profile, load_preferences())
    assert res.recommendation == ApplyRecommendation.APPLY
    assert "Power BI" in res.missing_preferred_skills
    assert res.missing_mandatory_skills == []
    assert res.total_score >= 85.0


def test_ranking_on_phase3_snapshot() -> None:
    snap_path = OUTPUT_DIR / "phase3_sample_jobs.json"
    if not snap_path.exists():
        return
    jobs = [JobListing(**item) for item in json.loads(snap_path.read_text(encoding="utf-8"))]
    profile = load_verified_profile()
    prefs = load_preferences()

    ranked = ResumeMatchingAgent().rank_jobs(jobs, profile, prefs)
    assert len(ranked) == 5

    by_name = {job.company_name: match for job, match in ranked}
    # Labcorp is 404 expired -> must be SKIP
    assert by_name["Labcorp"].recommendation == ApplyRecommendation.SKIP
    # Graindigits has Pune-only restriction -> APPLY_WITH_CAUTION
    assert by_name["Graindigits"].recommendation == ApplyRecommendation.APPLY_WITH_CAUTION
    # Nexaora / OakNorth should outrank Emerson (SCADA/C++)
    assert by_name["Nexaora"].total_score > by_name["Emerson"].total_score
    assert by_name["OakNorth"].total_score > by_name["Emerson"].total_score


def test_resume_variants_and_truthful_qa(tmp_path: Path) -> None:
    profile = load_verified_profile()
    gen = ResumeCoverLetterAgent()
    variants = gen.ensure_base_resume_variants(profile, out_dir=tmp_path / "variants")
    assert len(variants) == 5

    for name, pdf_path in variants.items():
        assert pdf_path.exists() and pdf_path.stat().st_size > 1000
        doc = pymupdf.open(str(pdf_path))
        full_text = " ".join(" ".join(p.get_text("text") for p in doc).split())
        doc.close()
        assert "Saif Alam" in full_text
        assert "InAmigos Foundation" in full_text
        assert "Virtual Simulation" in full_text
        # Never invent unsupported skills
        for unverified in ("PyTorch", "Power BI", "Tableau", "VBA"):
            assert unverified not in full_text

    job = JobListing(
        job_uid="qa-test-1",
        company_name="OakNorth",
        job_title="Intern - Gen AI",
        category="Generative AI Engineer",
        location="Gurugram",
        experience="0-1 yr",
        employment_type="INTERN",
        work_mode="Remote",
        mandatory_skills=["Python", "Excel", "Generative AI"],
        all_skills=["Python", "Excel", "Generative AI"],
        accepts_undergrad=True,
        jd_url="https://jobs.ashbyhq.com/oaknorth/1",
        apply_url="https://jobs.ashbyhq.com/oaknorth/1/application",
        verification_status=VerificationStatus.VERIFIED_ACTIVE,
        jd_text="Build AI workflows with Python and Gen AI tools.",
    )
    match = ResumeMatchingAgent().match_job(job, profile)
    resume_pdf = gen.generate_tailored_resume(profile, job, match, out_dir=tmp_path / "tailored")
    cover_md = gen.generate_cover_letter(profile, job, match, out_dir=tmp_path / "letters")
    qa = gen.answer_application_questions(profile, job, match)

    assert resume_pdf.exists()
    assert cover_md.exists()
    assert "OakNorth" in cover_md.read_text(encoding="utf-8")
    # Unverified logistical fields must ask user instead of guessing
    needs_input = [item for item in qa if item.needs_user_input]
    assert len(needs_input) == 3
    assert all(item.answer is None for item in needs_input)
