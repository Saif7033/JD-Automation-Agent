"""Verified candidate profile loader (strictly grounded in CV facts)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from src.config import INPUT_DIR, setup_logging
from src.models import CandidateProfile, ExperienceItem, ProjectItem

logger = setup_logging(__name__)

VERIFIED_SKILLS_BY_CATEGORY: dict[str, list[str]] = {
    "Programming and Data": [
        "Python",
        "SQL",
        "MySQL",
        "Pandas",
        "NumPy",
        "Advanced Excel",
        "Excel",
    ],
    "Machine Learning and NLP": [
        "Scikit-learn",
        "LightGBM",
        "Random Forest",
        "Regression",
        "Ensemble Methods",
        "TF-IDF",
        "NLTK",
        "Feature Engineering",
    ],
    "Generative AI and Agents": [
        "LLMs",
        "LangChain",
        "LangGraph",
        "RAG",
        "FAISS",
        "HuggingFace",
        "Tool Calling",
        "LangSmith",
        "Prompt Engineering",
    ],
    "MLOps, Backend and Testing": [
        "FastAPI",
        "Uvicorn",
        "Pydantic",
        "MLflow",
        "DVC",
        "DagsHub",
        "Docker",
        "GitHub Actions",
        "Pytest",
        "AWS EC2",
        "Render",
    ],
    "Visualization and Automation": [
        "Streamlit",
        "Matplotlib",
        "Seaborn",
        "Plotly",
        "WordCloud",
        "BeautifulSoup",
        "Selenium",
        "Git",
        "GitHub",
    ],
}

VERIFIED_PROJECTS: list[ProjectItem] = [
    ProjectItem(
        title="YouTube Comment Sentiment Analysis & MLOps Pipeline",
        highlights=[
            "Three-class sentiment classification pipeline on 29,329 training samples and 7,333 evaluation samples.",
            "Trained LightGBM classifier with TF-IDF features achieving 86.7% test accuracy and 0.87 weighted F1-score.",
            "Implemented experiment tracking and data versioning with DVC, MLflow, and DagsHub.",
            "Containerized FastAPI inference service with Docker, Pytest, GitHub Actions CI/CD, and Render deployment.",
        ],
        technologies=[
            "Python",
            "LightGBM",
            "TF-IDF",
            "NLTK",
            "Scikit-learn",
            "DVC",
            "MLflow",
            "DagsHub",
            "FastAPI",
            "Docker",
            "Pytest",
            "GitHub Actions",
            "Render",
        ],
        metrics=["29,329 training samples", "7,333 evaluation samples", "86.7% test accuracy", "0.87 weighted F1-score"],
    ),
    ProjectItem(
        title="AgentFlow – AI Conversational Chatbot",
        highlights=[
            "Built stateful conversational AI assistant using LangChain and LangGraph.",
            "Implemented PDF-based Retrieval-Augmented Generation (RAG) with FAISS vector store and HuggingFace embeddings.",
            "Integrated Serper web search, tool calling, SQLite conversation persistence, and LangSmith tracing.",
            "Verified behavior with automated Pytest test suites.",
        ],
        technologies=[
            "Python",
            "LangChain",
            "LangGraph",
            "RAG",
            "FAISS",
            "HuggingFace",
            "Tool Calling",
            "SQLite",
            "LangSmith",
            "Pytest",
            "Prompt Engineering",
        ],
        metrics=["Automated Pytest verification"],
    ),
    ProjectItem(
        title="Data-Driven Real Estate Valuation & Recommendation Engine",
        highlights=[
            "Self-scraped 99acres property listings using BeautifulSoup/Selenium.",
            "Built Random Forest regression engine achieving R² = 0.969 and MAE = 0.189 after IQR and Cook's Distance outlier removal.",
            "Created interactive Plotly Mapbox visualizations and Streamlit UI.",
            "Deployed on Render and AWS EC2 behind Nginx.",
        ],
        technologies=[
            "Python",
            "Random Forest",
            "Regression",
            "Feature Engineering",
            "Pandas",
            "NumPy",
            "Plotly",
            "Streamlit",
            "BeautifulSoup",
            "Selenium",
            "AWS EC2",
            "Render",
        ],
        metrics=["R² = 0.969", "MAE = 0.189"],
    ),
]

VERIFIED_EXPERIENCE: list[ExperienceItem] = [
    ExperienceItem(
        role="Machine Learning Intern",
        organization="InAmigos Foundation",
        experience_type="internship",
        location="Remote",
        period="12 Oct 2026 – 25 Oct 2026",
        notes="Short-term remote internship (Cat vs. Dog classification workflow); do not represent as full-time employment.",
    ),
    ExperienceItem(
        role="Data Visualization Virtual Experience",
        organization="Tata Group (Forage)",
        experience_type="virtual_experience",
        location="Virtual",
        period="Dec 2025 – Apr 2026",
        notes="Virtual experience simulation via Forage; label clearly as virtual simulation/training, not employment.",
    ),
]


def _extract_cv_links_and_contact(cv_pdf_path: Path) -> dict[str, Optional[str]]:
    """Extract verified contact links from SAIF_CV_Upgraded.pdf without modifying the file."""
    info: dict[str, Optional[str]] = {
        "email": None,
        "phone": None,
        "linkedin_url": None,
        "github_url": None,
        "city": "Bhopal, MP",
    }
    try:
        import re
        import pymupdf

        doc = pymupdf.open(str(cv_pdf_path))
        page = doc[0]
        text = page.get_text("text") or ""
        phone_m = re.search(r"\+91[\s-]?\d{10}", text)
        if phone_m:
            info["phone"] = phone_m.group(0).strip()
        email_m = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text)
        if email_m:
            info["email"] = email_m.group(0).strip()
        for link in page.get_links():
            uri = link.get("uri", "")
            if "linkedin.com/in/" in uri and not info["linkedin_url"]:
                info["linkedin_url"] = uri.strip()
            elif uri.rstrip("/").lower() == "https://github.com/saif7033" and not info["github_url"]:
                info["github_url"] = uri.strip()
            elif uri.startswith("mailto:") and not info["email"]:
                info["email"] = uri.replace("mailto:", "").strip()
        doc.close()
    except Exception as exc:
        logger.warning("Could not parse contact links from %s: %s", cv_pdf_path, exc)
    return info


def load_verified_profile(cv_pdf_path: Optional[Path] = None) -> CandidateProfile:
    """Return the verified CandidateProfile, enriching contact links from SAIF_CV_Upgraded.pdf if present."""
    cv_source = "verified_prompt_profile_part2"
    candidate_cv = cv_pdf_path or (INPUT_DIR / "SAIF_CV_Upgraded.pdf")
    contact_info: dict[str, Optional[str]] = {
        "email": None,
        "phone": None,
        "linkedin_url": None,
        "github_url": None,
        "city": "Bhopal, MP",
    }
    if candidate_cv.exists():
        cv_source = str(candidate_cv)
        contact_info = _extract_cv_links_and_contact(candidate_cv)
        logger.info("Found CV PDF at %s; using verified CV + Part 2 profile.", candidate_cv)
    else:
        logger.info("CV PDF %s not found; using verified Part 2 candidate profile.", candidate_cv)

    all_skills: list[str] = []
    seen: set[str] = set()
    for skills in VERIFIED_SKILLS_BY_CATEGORY.values():
        for s in skills:
            key = s.lower()
            if key not in seen:
                seen.add(key)
                all_skills.append(s)

    return CandidateProfile(
        name="Saif Alam",
        email=contact_info["email"],
        phone=contact_info["phone"],
        linkedin_url=contact_info["linkedin_url"],
        github_url=contact_info["github_url"],
        city=contact_info["city"],
        degree="B.Tech Artificial Intelligence and Data Science",
        institution="IES College of Technology, Bhopal",
        education_period="August 2023 – May 2027",
        graduation_date="May 2027",
        cgpa=7.36,
        relevant_coursework=[
            "Data Structures",
            "Statistics",
            "Database Systems",
            "Machine Learning",
            "Data Analysis",
        ],
        skills_by_category=VERIFIED_SKILLS_BY_CATEGORY,
        all_skills=all_skills,
        projects=VERIFIED_PROJECTS,
        experience=VERIFIED_EXPERIENCE,
        cv_source=cv_source,
    )


def load_preferences(preferences_path: Optional[Path] = None) -> dict:
    """Load job search preferences from Input/preferences.json."""
    path = preferences_path or (INPUT_DIR / "preferences.json")
    if not path.exists():
        logger.warning("Preferences file not found at %s; returning empty dict.", path)
        return {}
    return json.loads(path.read_text(encoding="utf-8"))
