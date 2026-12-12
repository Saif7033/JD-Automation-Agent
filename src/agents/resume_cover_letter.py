"""Agent 5: Resume & Cover Letter Agent + Feature 4 Application Question Intelligence.

Generates the 5 role-specific resume variants (Markdown + ATS PDF), job-tailored
resumes, tailored cover letters, short recruiter outreach messages, and strictly
grounded screening question answers without fabricating facts.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

import pymupdf

from src.config import INPUT_DIR, OUTPUT_DIR, setup_logging
from src.models import (
    ApplicationQuestionAnswer,
    CandidateProfile,
    JobListing,
    MatchResult,
    ProjectItem,
    TailoredApplicationPack,
)

logger = setup_logging(__name__)

VARIANT_FILENAME_MAP: dict[str, str] = {
    "Data Analyst Resume": "data_analyst_resume",
    "Data Science Resume": "data_science_resume",
    "ML/MLOps Resume": "ml_mlops_resume",
    "AI/Generative AI Resume": "ai_generative_ai_resume",
    "Python Developer Resume": "python_developer_resume",
}

VARIANT_PRIORITY_CATEGORIES: dict[str, list[str]] = {
    "Data Analyst Resume": [
        "Programming and Data",
        "Visualization and Automation",
        "Machine Learning and NLP",
        "MLOps, Backend and Testing",
        "Generative AI and Agents",
    ],
    "Data Science Resume": [
        "Machine Learning and NLP",
        "Programming and Data",
        "Visualization and Automation",
        "MLOps, Backend and Testing",
        "Generative AI and Agents",
    ],
    "ML/MLOps Resume": [
        "MLOps, Backend and Testing",
        "Machine Learning and NLP",
        "Programming and Data",
        "Generative AI and Agents",
        "Visualization and Automation",
    ],
    "AI/Generative AI Resume": [
        "Generative AI and Agents",
        "Machine Learning and NLP",
        "MLOps, Backend and Testing",
        "Programming and Data",
        "Visualization and Automation",
    ],
    "Python Developer Resume": [
        "Programming and Data",
        "MLOps, Backend and Testing",
        "Visualization and Automation",
        "Generative AI and Agents",
        "Machine Learning and NLP",
    ],
}

VARIANT_PROJECT_ORDER: dict[str, list[str]] = {
    "Data Analyst Resume": [
        "Data-Driven Real Estate Valuation & Recommendation Engine",
        "YouTube Comment Sentiment Analysis & MLOps Pipeline",
        "AgentFlow – AI Conversational Chatbot",
    ],
    "Data Science Resume": [
        "YouTube Comment Sentiment Analysis & MLOps Pipeline",
        "Data-Driven Real Estate Valuation & Recommendation Engine",
        "AgentFlow – AI Conversational Chatbot",
    ],
    "ML/MLOps Resume": [
        "YouTube Comment Sentiment Analysis & MLOps Pipeline",
        "Data-Driven Real Estate Valuation & Recommendation Engine",
        "AgentFlow – AI Conversational Chatbot",
    ],
    "AI/Generative AI Resume": [
        "AgentFlow – AI Conversational Chatbot",
        "YouTube Comment Sentiment Analysis & MLOps Pipeline",
        "Data-Driven Real Estate Valuation & Recommendation Engine",
    ],
    "Python Developer Resume": [
        "AgentFlow – AI Conversational Chatbot",
        "YouTube Comment Sentiment Analysis & MLOps Pipeline",
        "Data-Driven Real Estate Valuation & Recommendation Engine",
    ],
}


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:60]


def _order_skills_for_job(
    profile: CandidateProfile,
    variant: str,
    job: Optional[JobListing] = None,
    match: Optional[MatchResult] = None,
) -> dict[str, list[str]]:
    """Reorder verified skills so matching job keywords appear first within each category."""
    cat_order = VARIANT_PRIORITY_CATEGORIES.get(variant, list(profile.skills_by_category.keys()))
    job_tokens = set()
    if job:
        job_tokens.update(s.lower() for s in job.all_skills)
    if match:
        job_tokens.update(s.lower() for s in match.matching_skills)

    ordered: dict[str, list[str]] = {}
    for cat in cat_order:
        skills = profile.skills_by_category.get(cat, [])
        if not skills:
            continue
        matched = [s for s in skills if s.lower() in job_tokens]
        rest = [s for s in skills if s.lower() not in job_tokens]
        ordered[cat] = matched + rest
    return ordered


def _order_projects(
    profile: CandidateProfile,
    variant: str,
    match: Optional[MatchResult] = None,
) -> list[ProjectItem]:
    by_title = {p.title: p for p in profile.projects}
    ordered_titles: list[str] = []

    if match and match.recommended_projects:
        ordered_titles.extend(t for t in match.recommended_projects if t in by_title)
    for t in VARIANT_PROJECT_ORDER.get(variant, []):
        if t in by_title and t not in ordered_titles:
            ordered_titles.append(t)
    for p in profile.projects:
        if p.title not in ordered_titles:
            ordered_titles.append(p.title)
    return [by_title[t] for t in ordered_titles]


def _render_markdown_resume(
    profile: CandidateProfile,
    variant: str,
    job: Optional[JobListing] = None,
    match: Optional[MatchResult] = None,
) -> str:
    ordered_skills = _order_skills_for_job(profile, variant, job=job, match=match)
    ordered_projects = _order_projects(profile, variant, match=match)

    role_focus = variant.replace(" Resume", "")
    contact_parts = [p for p in (profile.phone, profile.email, profile.linkedin_url, profile.github_url, profile.city) if p]
    contact_line = " | ".join(contact_parts)
    lines: list[str] = [
        f"# {profile.name}",
    ]
    if contact_line:
        lines.append(contact_line)
    lines.extend([
        f"**{profile.degree}** | {profile.institution} ({profile.education_period}) | CGPA: {profile.cgpa}",
        f"**Target Focus:** {job.job_title if job else role_focus}",
        "",
        "## Technical Skills",
    ])
    for cat, skills in ordered_skills.items():
        lines.append(f"- **{cat}:** {', '.join(skills)}")

    lines.extend(["", "## Projects"])
    for proj in ordered_projects:
        lines.append(f"### {proj.title}")
        for h in proj.highlights:
            lines.append(f"- {h}")
        lines.append(f"- *Technologies:* {', '.join(proj.technologies)}")
        lines.append("")

    lines.append("## Internship & Virtual Experience")
    for exp in profile.experience:
        label = "Virtual Simulation" if exp.experience_type == "virtual_experience" else "Internship"
        lines.append(
            f"- **{exp.role}** — {exp.organization} ({exp.location}, {exp.period}) [{label}]"
        )

    lines.extend(
        [
            "",
            "## Education",
            f"- **{profile.degree}**, {profile.institution} — {profile.education_period} (CGPA: {profile.cgpa})",
        ]
    )
    return "\n".join(lines).strip() + "\n"


def _write_ats_pdf_from_markdown(md_text: str, pdf_path: Path) -> None:
    """Render a clean, ATS-readable PDF directly from verified resume markdown."""
    html_lines: list[str] = [
        "<style>",
        "body { font-family: Helvetica, Arial, sans-serif; font-size: 9.5pt; line-height: 1.35; color: #111; }",
        "h1 { font-size: 15pt; margin: 0 0 4pt 0; }",
        "h2 { font-size: 11pt; border-bottom: 1px solid #444; margin: 10pt 0 4pt 0; padding-bottom: 2pt; }",
        "h3 { font-size: 10pt; margin: 6pt 0 2pt 0; }",
        "p { margin: 2pt 0; }",
        "ul { margin: 2pt 0 4pt 14pt; padding: 0; }",
        "li { margin: 1.5pt 0; }",
        "</style>",
        "<body>",
    ]
    in_list = False
    for raw_line in md_text.splitlines():
        line = raw_line.strip()
        if not line:
            if in_list:
                html_lines.append("</ul>")
                in_list = False
            continue
        formatted = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", line)
        formatted = re.sub(r"\*(.+?)\*", r"<i>\1</i>", formatted)
        if formatted.startswith("# "):
            if in_list:
                html_lines.append("</ul>")
                in_list = False
            html_lines.append(f"<h1>{formatted[2:]}</h1>")
        elif formatted.startswith("## "):
            if in_list:
                html_lines.append("</ul>")
                in_list = False
            html_lines.append(f"<h2>{formatted[3:]}</h2>")
        elif formatted.startswith("### "):
            if in_list:
                html_lines.append("</ul>")
                in_list = False
            html_lines.append(f"<h3>{formatted[4:]}</h3>")
        elif formatted.startswith("- "):
            if not in_list:
                html_lines.append("<ul>")
                in_list = True
            html_lines.append(f"<li>{formatted[2:]}</li>")
        else:
            if in_list:
                html_lines.append("</ul>")
                in_list = False
            html_lines.append(f"<p>{formatted}</p>")

    if in_list:
        html_lines.append("</ul>")
    html_lines.append("</body>")

    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    story = pymupdf.Story(html="\n".join(html_lines))
    writer = pymupdf.DocumentWriter(str(pdf_path))
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (36, 36, -36, -36)
    more = True
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev, None)
        writer.end_page()
    writer.close()


class ResumeCoverLetterAgent:
    """Agent 5: Maintains resume variants and builds tailored application documents."""

    def ensure_base_resume_variants(
        self,
        profile: CandidateProfile,
        out_dir: Optional[Path] = None,
    ) -> dict[str, Path]:
        """Generate all 5 verified baseline resume variants (MD + PDF)."""
        target_dir = out_dir or (OUTPUT_DIR / "resume_versions")
        target_dir.mkdir(parents=True, exist_ok=True)
        paths: dict[str, Path] = {}

        for variant_name, file_stem in VARIANT_FILENAME_MAP.items():
            md = _render_markdown_resume(profile, variant_name)
            md_path = target_dir / f"{file_stem}.md"
            pdf_path = target_dir / f"{file_stem}.pdf"
            md_path.write_text(md, encoding="utf-8")
            _write_ats_pdf_from_markdown(md, pdf_path)
            paths[variant_name] = pdf_path

        logger.info("Generated %d verified resume variants in %s", len(paths), target_dir)
        return paths

    def generate_tailored_resume(
        self,
        profile: CandidateProfile,
        job: JobListing,
        match: MatchResult,
        out_dir: Optional[Path] = None,
    ) -> Path:
        """Create a job-specific tailored resume (MD + PDF) returning the PDF path."""
        target_dir = out_dir or (OUTPUT_DIR / "tailored_resumes")
        target_dir.mkdir(parents=True, exist_ok=True)
        slug = f"{_slugify(job.company_name)}_{_slugify(job.job_title)}"
        md = _render_markdown_resume(
            profile,
            match.recommended_resume_variant,
            job=job,
            match=match,
        )
        md_path = target_dir / f"{slug}.md"
        pdf_path = target_dir / f"{slug}.pdf"
        md_path.write_text(md, encoding="utf-8")
        _write_ats_pdf_from_markdown(md, pdf_path)
        return pdf_path

    def generate_cover_letter(
        self,
        profile: CandidateProfile,
        job: JobListing,
        match: MatchResult,
        out_dir: Optional[Path] = None,
        template_path: Optional[Path] = None,
    ) -> Path:
        """Generate a truthful, role-tailored cover letter grounded in verified facts."""
        target_dir = out_dir or (OUTPUT_DIR / "cover_letters")
        target_dir.mkdir(parents=True, exist_ok=True)
        slug = f"{_slugify(job.company_name)}_{_slugify(job.job_title)}"
        letter_path = target_dir / f"{slug}_cover_letter.md"

        ordered_projects = _order_projects(profile, match.recommended_resume_variant, match=match)
        top_proj = ordered_projects[0]
        second_proj = ordered_projects[1] if len(ordered_projects) > 1 else ordered_projects[0]
        matched_str = ", ".join(match.matching_skills[:6]) if match.matching_skills else "Python, SQL, and machine learning"

        tpl = template_path or (INPUT_DIR / "cover_letter_template.md")
        if tpl.exists():
            raw_tpl = tpl.read_text(encoding="utf-8")
            content = (
                raw_tpl.replace("{{name}}", profile.name)
                .replace("{{company}}", job.company_name)
                .replace("{{role}}", job.job_title)
                .replace("{{skills}}", matched_str)
                .replace("{{project}}", top_proj.title)
            )
        else:
            content = (
                f"Dear Hiring Team at {job.company_name},\n\n"
                f"I am writing to apply for the **{job.job_title}** position at {job.company_name}. "
                f"I am currently pursuing a {profile.degree} at {profile.institution} ({profile.education_period}, CGPA: {profile.cgpa}), "
                f"with hands-on experience in {matched_str}.\n\n"
                f"My project work aligns closely with this role:\n"
                f"- **{top_proj.title}**: {' '.join(top_proj.highlights[:2])}\n"
                f"- **{second_proj.title}**: {' '.join(second_proj.highlights[:2])}\n\n"
                f"In addition, I completed a remote Machine Learning Internship at InAmigos Foundation (October 2026) "
                f"and the Tata Group Data Visualization Virtual Experience via Forage (December 2025 – April 2026).\n\n"
                f"Thank you for considering my application. I look forward to discussing how I can contribute to {job.company_name}.\n\n"
                f"Sincerely,\n{profile.name}\n"
            )

        letter_path.write_text(content, encoding="utf-8")
        return letter_path

    def draft_recruiter_message(
        self,
        profile: CandidateProfile,
        job: JobListing,
        match: MatchResult,
    ) -> str:
        """Draft a concise, factual outreach message for a recruiter or hiring manager."""
        top_proj = _order_projects(profile, match.recommended_resume_variant, match=match)[0]
        skills = ", ".join(match.matching_skills[:4]) if match.matching_skills else "Python, SQL, and ML/AI"
        return (
            f"Hi {job.company_name} Hiring Team, I'm {profile.name}, a {profile.degree} student "
            f"(May 2027 batch, CGPA {profile.cgpa}). I applied for the {job.job_title} role—my background in "
            f"{skills} and my project '{top_proj.title}' align closely with your requirements. "
            f"Would love to connect and share my resume!"
        )

    def answer_application_questions(
        self,
        profile: CandidateProfile,
        job: JobListing,
        match: MatchResult,
        user_overrides: Optional[dict[str, str]] = None,
    ) -> list[ApplicationQuestionAnswer]:
        """Prepare truthful screening answers; flag unknown logistical questions for user input."""
        overrides = user_overrides or {}
        top_proj = _order_projects(profile, match.recommended_resume_variant, match=match)[0]
        matched = ", ".join(match.matching_skills[:6]) or "Python, SQL, Pandas, Scikit-learn, LangChain"

        answers: list[ApplicationQuestionAnswer] = [
            ApplicationQuestionAnswer(
                question="Tell me about yourself.",
                answer=(
                    f"I am {profile.name}, pursuing a {profile.degree} at {profile.institution} "
                    f"({profile.education_period}, CGPA {profile.cgpa}). I have built end-to-end projects in "
                    f"MLOps sentiment classification, LangGraph-based RAG chatbots, and data-driven valuation, "
                    f"alongside a remote ML internship at InAmigos Foundation (Oct 2026)."
                ),
                grounded_facts_used=["Education", "Projects 1-3", "InAmigos Foundation Internship"],
            ),
            ApplicationQuestionAnswer(
                question=f"Why do you want to join {job.company_name}?",
                answer=(
                    f"{job.company_name}'s {job.job_title} role matches my focus in {job.category} "
                    f"and lets me apply my hands-on experience with {matched} to real production workflows."
                ),
                grounded_facts_used=["Job title & category", "Verified matching skills"],
            ),
            ApplicationQuestionAnswer(
                question="Why are you suitable for this role?",
                answer=(
                    f"My verified skills directly cover {matched}, and my project '{top_proj.title}' "
                    f"demonstrates practical execution ({'; '.join(top_proj.metrics) if top_proj.metrics else top_proj.highlights[0]})."
                ),
                grounded_facts_used=["Matching skills", top_proj.title],
            ),
            ApplicationQuestionAnswer(
                question="Describe your most relevant project.",
                answer=f"{top_proj.title}: {' '.join(top_proj.highlights)}",
                grounded_facts_used=[top_proj.title],
            ),
            ApplicationQuestionAnswer(
                question="What are your technical skills?",
                answer="; ".join(f"{cat}: {', '.join(sk)}" for cat, sk in profile.skills_by_category.items()),
                grounded_facts_used=["Part 2 Verified Skills"],
            ),
            ApplicationQuestionAnswer(
                question="Current education and graduation date.",
                answer=f"{profile.degree}, {profile.institution} ({profile.education_period}), CGPA {profile.cgpa}. Expected graduation: {profile.graduation_date}.",
                grounded_facts_used=["Education"],
            ),
        ]

        # Logistical / personal questions not present in CV must NEVER be guessed
        logistical_specs = [
            (
                "availability",
                "What is your availability / earliest start date?",
                "Please provide your exact start date availability and whether college allows full-time/on-site or remote only.",
            ),
            (
                "expected_compensation",
                "Expected salary or stipend.",
                "Please confirm your minimum/expected monthly stipend or salary before submitting.",
            ),
            (
                "internship_duration",
                "Internship duration availability.",
                "Please confirm how many months (e.g., 2, 3, or 6 months) you are available.",
            ),
        ]
        for key, question, prompt in logistical_specs:
            val = overrides.get(key)
            if val:
                answers.append(
                    ApplicationQuestionAnswer(
                        question=question,
                        answer=val,
                        needs_user_input=False,
                        grounded_facts_used=["User-provided setting"],
                    )
                )
            else:
                answers.append(
                    ApplicationQuestionAnswer(
                        question=question,
                        answer=None,
                        needs_user_input=True,
                        prompt_for_user=prompt,
                    )
                )

        return answers

    def build_application_pack(
        self,
        profile: CandidateProfile,
        job: JobListing,
        match: MatchResult,
        user_overrides: Optional[dict[str, str]] = None,
    ) -> TailoredApplicationPack:
        """Generate tailored resume, cover letter, outreach draft, and Q&A pack for one job."""
        resume_pdf = self.generate_tailored_resume(profile, job, match)
        cover_letter = self.generate_cover_letter(profile, job, match)
        recruiter_msg = self.draft_recruiter_message(profile, job, match)
        qa = self.answer_application_questions(profile, job, match, user_overrides=user_overrides)
        missing_inputs = [item.prompt_for_user for item in qa if item.needs_user_input and item.prompt_for_user]

        return TailoredApplicationPack(
            job_uid=job.job_uid,
            company_name=job.company_name,
            job_title=job.job_title,
            resume_variant=match.recommended_resume_variant,
            resume_path=str(resume_pdf),
            cover_letter_path=str(cover_letter),
            recruiter_message=recruiter_msg,
            question_answers=qa,
            missing_user_inputs=missing_inputs,
        )
