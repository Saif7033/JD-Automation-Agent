"""Agent 4: Resume Matching Agent & Feature 2 Job Ranking.

Evaluates JobListings against Saif Alam's verified CandidateProfile using the
5-factor weighted rubric:
- Technical skill match: 30%
- Fresher eligibility: 25%
- Project relevance: 20%
- Role relevance: 15%
- Location and work arrangement: 10%
"""

from __future__ import annotations

import re
from typing import Optional

from src.models import (
    ApplyRecommendation,
    CandidateProfile,
    JobListing,
    MatchResult,
    VerificationStatus,
)

# Verified domain equivalences strictly supported by CandidateProfile skills
SKILL_EQUIVALENCES: dict[str, set[str]] = {
    "machine learning": {"scikit-learn", "lightgbm", "random forest", "regression", "ensemble methods"},
    "nlp": {"tf-idf", "nltk"},
    "generative ai": {"llms", "langchain", "langgraph", "rag", "prompt engineering", "tool calling"},
    "artificial intelligence": {"llms", "langchain", "langgraph", "rag", "scikit-learn", "lightgbm"},
    "data visualization": {"matplotlib", "seaborn", "plotly", "wordcloud", "streamlit"},
    "data analytics": {"pandas", "numpy", "sql", "mysql", "advanced excel"},
    "data science": {"python", "pandas", "numpy", "scikit-learn", "lightgbm", "random forest", "feature engineering"},
    "aws": {"aws ec2"},
    "excel": {"advanced excel"},
    "statistics": {"regression", "feature engineering", "pandas"},
    "data engineering": {"sql", "mysql", "pandas", "beautifulsoup", "selenium"},
}

CATEGORY_TO_RESUME_VARIANT: dict[str, str] = {
    "Data Analyst": "Data Analyst Resume",
    "Data Scientist": "Data Science Resume",
    "Machine Learning Engineer": "ML/MLOps Resume",
    "MLOps Engineer": "ML/MLOps Resume",
    "AI Engineer": "AI/Generative AI Resume",
    "Generative AI Engineer": "AI/Generative AI Resume",
    "NLP Engineer": "AI/Generative AI Resume",
    "AI Application Developer": "AI/Generative AI Resume",
    "Python Developer": "Python Developer Resume",
    "Data Engineering Intern": "Data Science Resume",
}

TARGET_ROLE_SCORES: dict[str, float] = {
    "AI Engineer": 15.0,
    "Generative AI Engineer": 15.0,
    "Machine Learning Engineer": 15.0,
    "NLP Engineer": 15.0,
    "MLOps Engineer": 14.5,
    "Data Scientist": 14.5,
    "AI Application Developer": 14.5,
    "Data Analyst": 13.5,
    "Data Engineering Intern": 13.0,
    "Python Developer": 13.0,
    "Other / Technology": 4.0,
}


def _candidate_has_skill(skill: str, candidate_skills_lower: set[str]) -> bool:
    key = skill.strip().lower()
    if key in candidate_skills_lower:
        return True
    equiv = SKILL_EQUIVALENCES.get(key, set())
    return any(eq in candidate_skills_lower for eq in equiv)


def _select_resume_variant(job: JobListing) -> str:
    if job.category in CATEGORY_TO_RESUME_VARIANT:
        return CATEGORY_TO_RESUME_VARIANT[job.category]
    title_low = job.job_title.lower()
    if any(k in title_low for k in ("gen ai", "llm", "rag", "ai", "nlp")):
        return "AI/Generative AI Resume"
    if any(k in title_low for k in ("ml", "machine learning", "mlops")):
        return "ML/MLOps Resume"
    if "data scien" in title_low:
        return "Data Science Resume"
    if "analy" in title_low:
        return "Data Analyst Resume"
    return "Python Developer Resume"


def _score_skills(
    job: JobListing,
    candidate_skills_lower: set[str],
) -> tuple[float, list[str], list[str], list[str]]:
    matching: list[str] = []
    missing_mandatory: list[str] = []
    missing_preferred: list[str] = []

    for s in job.mandatory_skills:
        if _candidate_has_skill(s, candidate_skills_lower):
            matching.append(s)
        else:
            missing_mandatory.append(s)

    for s in job.preferred_skills:
        if _candidate_has_skill(s, candidate_skills_lower):
            if s not in matching:
                matching.append(s)
        else:
            missing_preferred.append(s)

    if not job.mandatory_skills and not job.preferred_skills:
        # Fallback: scan JD text for candidate's verified skills
        jd_low = job.jd_text.lower()
        for cs in sorted(candidate_skills_lower):
            if len(cs) > 1 and re.search(rf"\b{re.escape(cs)}\b", jd_low):
                matching.append(cs.title())
        score = min(22.0, 10.0 + 3.0 * len(matching))
        return round(score, 2), matching, missing_mandatory, missing_preferred

    mand_total = len(job.mandatory_skills)
    mand_matched = mand_total - len(missing_mandatory)
    pref_total = len(job.preferred_skills)
    pref_matched = pref_total - len(missing_preferred)

    if mand_total > 0:
        mand_ratio = mand_matched / mand_total
        pref_ratio = (pref_matched / pref_total) if pref_total > 0 else 1.0
        # Mandatory skills drive 25 pts; preferred skills add up to 5 pts bonus
        score = (mand_ratio * 25.0) + (pref_ratio * 5.0)
    else:
        score = 15.0 + (pref_matched / pref_total) * 15.0

    return round(min(30.0, score), 2), matching, missing_mandatory, missing_preferred


def _score_fresher_eligibility(job: JobListing) -> tuple[float, str]:
    if job.accepts_undergrad is False:
        return 0.0, f"Ineligible: {job.eligibility_notes or 'Requires higher degree or different batch.'}"

    exp_low = job.experience.lower()
    if any(k in exp_low for k in ("3+", "4+", "5+", "3-5", "4-6", "5-")):
        return 4.0, f"Experience mismatch ({job.experience}) for 0-2 yr fresher/intern."

    score = 20.0
    notes: list[str] = []
    if "intern" in job.job_title.lower() or "intern" in job.employment_type.lower():
        score = 25.0
        notes.append("Internship suitable for May 2027 B.Tech undergrad.")
    elif any(k in exp_low for k in ("0", "fresher", "none stated", "0–1", "0-1", "0-2")):
        score = 23.0
        notes.append("Fresher/entry experience range (0-2 yrs).")
    else:
        notes.append("Eligibility appears open; confirm graduation batch.")

    if job.eligibility_notes and "Location restriction" in job.eligibility_notes:
        score = max(12.0, score - 7.0)
        notes.append(job.eligibility_notes)
    elif job.accepts_undergrad is None:
        score = min(score, 17.0)
        notes.append("Batch rule not explicitly stated.")

    return round(score, 2), " ".join(notes)


def _score_projects(job: JobListing, profile: CandidateProfile) -> tuple[float, list[str]]:
    jd_blob = f"{job.job_title} {' '.join(job.all_skills)} {job.jd_text}".lower()
    ranked: list[tuple[int, str]] = []

    for proj in profile.projects:
        overlap = sum(
            1
            for tech in proj.technologies
            if re.search(rf"\b{re.escape(tech.lower())}\b", jd_blob)
        )
        # Domain keyword boost
        if "sentiment" in proj.title.lower() and any(k in jd_blob for k in ("nlp", "classification", "mlflow", "lightgbm", "machine learning", "data science")):
            overlap += 2
        if "agentflow" in proj.title.lower() and any(k in jd_blob for k in ("gen ai", "generative ai", "llm", "langchain", "rag", "ai", "chatbot")):
            overlap += 3
        if "real estate" in proj.title.lower() and any(k in jd_blob for k in ("data analy", "regression", "eda", "visualization", "pandas", "plotly", "scraping")):
            overlap += 2
        ranked.append((overlap, proj.title))

    ranked.sort(key=lambda item: item[0], reverse=True)
    best_overlap = ranked[0][0] if ranked else 0
    selected = [title for ov, title in ranked if ov > 0] or [ranked[0][1]]

    if best_overlap >= 5:
        score = 20.0
    elif best_overlap >= 3:
        score = 16.5
    elif best_overlap >= 2:
        score = 13.0
    elif best_overlap == 1:
        score = 9.0
    else:
        score = 5.0
    return round(score, 2), selected[:2]


def _score_location_and_mode(job: JobListing, preferences: Optional[dict]) -> float:
    target_locs = [
        loc.lower()
        for loc in (preferences or {}).get(
            "target_locations",
            ["Delhi NCR", "Kolkata", "Indore", "Bhopal", "Bangalore", "Pune"],
        )
    ]
    aliases = {
        "bangalore": ("bangalore", "bengaluru"),
        "delhi ncr": ("delhi", "ncr", "noida", "gurgaon", "gurugram", "faridabad", "ghaziabad"),
        "pune": ("pune",),
        "bhopal": ("bhopal",),
        "indore": ("indore",),
        "kolkata": ("kolkata",),
    }

    loc_low = job.location.lower()
    mode_low = job.work_mode.lower()

    if "remote" in mode_low or "work from home" in loc_low:
        return 10.0

    loc_matches = any(
        alias in loc_low
        for tgt in target_locs
        for alias in aliases.get(tgt, (tgt,))
    )
    if loc_matches and "hybrid" in mode_low:
        return 8.5
    if loc_matches:
        # Bhopal is candidate's college city, so on-site in Bhopal is easier than relocating mid-semester
        return 9.0 if "bhopal" in loc_low else 7.5
    if "india" in loc_low:
        return 7.0
    return 4.0


class ResumeMatchingAgent:
    """Agent 4: Scores and ranks JobListings against CandidateProfile."""

    def match_job(
        self,
        job: JobListing,
        profile: CandidateProfile,
        preferences: Optional[dict] = None,
    ) -> MatchResult:
        candidate_skills_lower = {s.lower() for s in profile.all_skills}

        skill_score, matching, missing_mand, missing_pref = _score_skills(job, candidate_skills_lower)
        elig_score, elig_text = _score_fresher_eligibility(job)
        proj_score, rec_projects = _score_projects(job, profile)
        role_score = TARGET_ROLE_SCORES.get(job.category, 6.0)
        loc_score = _score_location_and_mode(job, preferences)

        total = round(skill_score + elig_score + proj_score + role_score + loc_score, 2)
        variant = _select_resume_variant(job)

        # Apply / Caution / Skip decision
        if job.verification_status in (
            VerificationStatus.EXPIRED_OR_CLOSED,
            VerificationStatus.UNREACHABLE,
        ):
            rec = ApplyRecommendation.SKIP
        elif job.accepts_undergrad is False:
            rec = ApplyRecommendation.SKIP
        elif job.category == "Other / Technology" and total < 55.0:
            rec = ApplyRecommendation.SKIP
        elif (
            (job.eligibility_notes and "Location restriction" in job.eligibility_notes)
            or job.verification_status in (VerificationStatus.BLOCKED_OR_GATED, VerificationStatus.UNCERTAIN_NEEDS_CHECK)
            or len(missing_mand) >= 4
            or total < 60.0
        ):
            rec = ApplyRecommendation.APPLY_WITH_CAUTION
        else:
            rec = ApplyRecommendation.APPLY

        explanation_parts = [
            f"Skills {skill_score}/30 ({len(matching)} matched; missing mandatory: {', '.join(missing_mand) if missing_mand else 'none'})",
            f"Eligibility {elig_score}/25 ({elig_text})",
            f"Projects {proj_score}/20 (best fit: {', '.join(rec_projects)})",
            f"Role {role_score}/15 ({job.category})",
            f"Location/Mode {loc_score}/10 ({job.location}, {job.work_mode})",
        ]
        if missing_pref:
            explanation_parts.append(
                f"Missing preferred only (not penalizing eligibility): {', '.join(missing_pref)}"
            )
        if job.verification_status != VerificationStatus.VERIFIED_ACTIVE:
            explanation_parts.append(f"Status: {job.verification_status.value}")

        return MatchResult(
            job_uid=job.job_uid,
            company_name=job.company_name,
            job_title=job.job_title,
            total_score=total,
            skill_score=skill_score,
            eligibility_score=elig_score,
            project_score=proj_score,
            role_score=role_score,
            location_score=loc_score,
            matching_skills=matching,
            missing_mandatory_skills=missing_mand,
            missing_preferred_skills=missing_pref,
            educational_eligibility=elig_text,
            recommended_projects=rec_projects,
            recommended_resume_variant=variant,
            recommendation=rec,
            match_explanation=" | ".join(explanation_parts),
        )

    def rank_jobs(
        self,
        jobs: list[JobListing],
        profile: CandidateProfile,
        preferences: Optional[dict] = None,
    ) -> list[tuple[JobListing, MatchResult]]:
        """Score and rank jobs, prioritizing active verified APPLY jobs and newer postings."""
        paired = [(job, self.match_job(job, profile, preferences)) for job in jobs]
        rec_priority = {
            ApplyRecommendation.APPLY: 2,
            ApplyRecommendation.APPLY_WITH_CAUTION: 1,
            ApplyRecommendation.SKIP: 0,
        }
        paired.sort(
            key=lambda item: (
                rec_priority[item[1].recommendation],
                item[1].total_score,
                -(item[0].posted_days_ago if item[0].posted_days_ago is not None else 999),
            ),
            reverse=True,
        )
        return paired
