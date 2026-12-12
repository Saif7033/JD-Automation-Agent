"""Offline tests for Agents 2, 3, and 8 (Job Discovery, JD Intelligence, Quality Verifier)."""

from __future__ import annotations

from datetime import date

from src.agents.jd_intelligence import (
    analyze_undergrad_eligibility,
    classify_role_category,
    extract_skills_from_text,
)
from src.agents.job_discovery import JobDiscoveryAgent
from src.agents.quality_verifier import deduplicate_jobs
from src.models import CompanyRecord, LinkCategory, VerificationStatus


def test_jd_intelligence_skill_and_eligibility_extraction() -> None:
    jd = """
    Requirements:
    - Currently pursuing B.Tech in AI/CS (2027 batch eligible)
    - Strong skills in Python, SQL, Pandas, Scikit-learn, LangChain, and RAG.
    Preferred:
    - Good to have: Docker, PyTorch, Power BI.
    """
    mandatory, preferred, all_skills = extract_skills_from_text(jd)
    assert "Python" in mandatory
    assert "LangChain" in mandatory
    assert "RAG" in mandatory
    assert "Docker" in preferred
    assert "Power BI" in preferred
    assert "PyTorch" in all_skills

    ok, notes, batches = analyze_undergrad_eligibility("AI Intern", jd, employment_type="Internship")
    assert ok is True
    assert "2027" in batches
    assert classify_role_category("Intern - Gen AI", jd) == "Generative AI Engineer"


def test_jd_intelligence_rejects_masters_or_2026_only() -> None:
    ok_mtech, _, _ = analyze_undergrad_eligibility(
        "Machine Learning Intern",
        "Requires current M.Tech or MS student in Computer Science.",
    )
    assert ok_mtech is False

    ok_2026, _, _ = analyze_undergrad_eligibility(
        "AI Researcher",
        "Open to 2025 and 2026 batch graduates only.",
    )
    assert ok_2026 is False


def test_parse_internshala_and_ashby_and_expired_404() -> None:
    agent = JobDiscoveryAgent()
    ref_date = date(2026, 12, 13)

    internshala_html = """
    <html>
      <head>
        <title>Data Analytics Internship</title>
        <script type="application/ld+json">
        {
          "@type": "JobPosting",
          "title": "Data Analytics - Internship",
          "description": "<p>Build Python and SQL pipelines with Pandas and NumPy.</p>",
          "hiringOrganization": {"name": "Graindigits"},
          "datePosted": "2026-12-11",
          "employmentType": "INTERN"
        }
        </script>
      </head>
      <body>
        <div class="detail_view">APPLY BY 9 Jan' 27 Posted 2 days ago</div>
        <div class="round_tabs_container">
          <span class="round_tabs">Python</span>
          <span class="round_tabs">SQL</span>
        </div>
        <div class="who_can_apply">Only those candidates can apply who are from Pune only.</div>
      </body>
    </html>
    """
    seed = CompanyRecord(
        company_name="Graindigits",
        url="https://internshala.com/internship/detail/example",
        normalized_url="https://internshala.com/internship/detail/example",
        link_category=LinkCategory.THIRD_PARTY_JOB_BOARD,
        source_pdf="test.pdf",
        source_pages=[1],
    )
    job = agent.parse_job_html(internshala_html, seed.url, 200, seed=seed, reference_date=ref_date)
    assert job.verification_status == VerificationStatus.VERIFIED_ACTIVE
    assert job.posted_days_ago == 2
    assert "Python" in job.mandatory_skills
    assert "Pune only" in (job.eligibility_notes or "")

    ashby_html = """
    <html>
      <head>
        <script type="application/ld+json">
        {
          "@type": "JobPosting",
          "title": "Intern - Gen AI",
          "description": "<p>Work on LangChain, RAG, Python, and Excel workflows for 2026-27 batch.</p>",
          "hiringOrganization": {"name": "OakNorth"},
          "datePosted": "2026-11-18",
          "jobLocationType": "TELECOMMUTE",
          "employmentType": "INTERN"
        }
        </script>
      </head>
      <body></body>
    </html>
    """
    ashby_job = agent.parse_job_html(
        ashby_html,
        "https://jobs.ashbyhq.com/oaknorth/9bb335d1",
        200,
        reference_date=ref_date,
    )
    assert ashby_job.apply_url == "https://jobs.ashbyhq.com/oaknorth/9bb335d1/application"
    assert ashby_job.work_mode == "Remote"
    assert "LangChain" in ashby_job.mandatory_skills

    expired_job = agent.parse_job_html(
        "<html><title>Page Not Found</title><body>404</body></html>",
        "https://careers.labcorp.com/job/2638244",
        404,
        reference_date=ref_date,
    )
    assert expired_job.verification_status == VerificationStatus.EXPIRED_OR_CLOSED

    blocked_job = agent.parse_job_html(
        "<html><body>Just a moment... verify you are human</body></html>",
        "https://example.com/job/1",
        403,
        reference_date=ref_date,
    )
    assert blocked_job.verification_status == VerificationStatus.BLOCKED_OR_GATED

    # Deduplication preserves unique jobs and drops duplicates
    assert len(deduplicate_jobs([job, job, ashby_job])) == 2
