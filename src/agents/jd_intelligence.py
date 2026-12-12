"""Agent 3: Job Description Intelligence Agent.

Parses raw job descriptions and portal metadata into structured skills,
qualifications, work mode, experience, deadline, and undergraduate/2027-batch
eligibility signals.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Optional

from bs4 import BeautifulSoup

# Canonical skill names mapped to regex patterns (case-insensitive word/symbol boundaries)
SKILL_PATTERNS: dict[str, str] = {
    "Python": r"\bpython\b",
    "SQL": r"\bsql\b",
    "MySQL": r"\bmysql\b",
    "PostgreSQL": r"\bpostgres(?:ql)?\b",
    "MongoDB": r"\bmongodb\b",
    "Pandas": r"\bpandas\b",
    "NumPy": r"\bnumpy\b",
    "Excel": r"\b(?:ms\s*)?excel\b",
    "VBA": r"\bvba\b",
    "Power BI": r"\bpower\s*bi\b",
    "Tableau": r"\btableau\b",
    "Statistics": r"\bstatistics?\b|\bstatistical\b",
    "Scikit-learn": r"\bscikit-learn\b|\bsklearn\b",
    "LightGBM": r"\blightgbm\b",
    "XGBoost": r"\bxgboost\b",
    "Random Forest": r"\brandom\s*forest\b",
    "Machine Learning": r"\bmachine\s*learning\b|\bml\b",
    "Deep Learning": r"\bdeep\s*learning\b",
    "PyTorch": r"\bpytorch\b",
    "TensorFlow": r"\btensorflow\b",
    "NLP": r"\bnlp\b|\bnatural\s*language\s*processing\b",
    "NLTK": r"\bnltk\b",
    "TF-IDF": r"\btf-?idf\b",
    "LLMs": r"\bllms?\b|\blarge\s*language\s*models?\b",
    "Generative AI": r"\bgenerative\s*ai\b|\bgen\s*ai\b",
    "LangChain": r"\blangchain\b",
    "LangGraph": r"\blanggraph\b",
    "RAG": r"\brag\b|\bretrieval[-\s]augmented\s*generation\b",
    "FAISS": r"\bfaiss\b",
    "HuggingFace": r"\bhugging\s*face\b|\bhuggingface\b",
    "LangSmith": r"\blangsmith\b",
    "Prompt Engineering": r"\bprompt\s*engineering\b",
    "Feature Engineering": r"\bfeature\s*engineering\b",
    "FastAPI": r"\bfastapi\b",
    "Docker": r"\bdocker\b",
    "MLflow": r"\bmlflow\b",
    "DVC": r"\bdvc\b",
    "Git": r"\bgit\b",
    "GitHub": r"\bgithub\b",
    "GitHub Actions": r"\bgithub\s*actions\b",
    "Pytest": r"\bpytest\b",
    "AWS": r"\baws\b",
    "Streamlit": r"\bstreamlit\b",
    "Plotly": r"\bplotly\b",
    "Matplotlib": r"\bmatplotlib\b",
    "Seaborn": r"\bseaborn\b",
    "Data Visualization": r"\bdata\s*visualization\b|\bvisualisation\b",
    "BeautifulSoup": r"\bbeautifulsoup\b",
    "Selenium": r"\bselenium\b",
    "R": r"(?<![A-Za-z0-9])R(?![A-Za-z0-9+#])",
    "C++": r"c\+\+",
    "Java": r"\bjava\b",
    "Spark": r"\b(?:py)?spark\b",
    "ETL": r"\betl\b",
}

ROLE_CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("Generative AI Engineer", ("gen ai", "generative ai", "llm", "rag", "agent")),
    ("NLP Engineer", ("nlp", "natural language")),
    ("MLOps Engineer", ("mlops", "ml ops")),
    ("Machine Learning Engineer", ("machine learning", "ml intern", "ml engineer")),
    ("AI Application Developer", ("ai application", "ai developer")),
    ("AI Engineer", ("artificial intelligence", "ai intern", "ai engineer")),
    ("Data Engineering Intern", ("data engineer", "data engineering", "etl")),
    ("Data Scientist", ("data scien",)),
    ("Data Analyst", ("data analy", "business analy", "analytics")),
    ("Python Developer", ("python developer", "python intern", "backend python")),
]

PREFERRED_SECTION_RE = re.compile(
    r"(?:preferred|good to have|nice to have|bonus|plus|desirable|optional|other requirements)[:\s]*",
    re.IGNORECASE,
)

NON_SKILL_PERKS = {
    "certificate",
    "letter of recommendation",
    "informal dress code",
    "5 days a week",
    "6 days a week",
    "job offer",
    "flexible work hours",
    "free snacks & beverages",
    "health insurance",
}

CANONICAL_ALIASES: dict[str, str] = {
    "python": "Python",
    "sql": "SQL",
    "mysql": "MySQL",
    "postgresql": "PostgreSQL",
    "mongodb": "MongoDB",
    "pandas": "Pandas",
    "numpy": "NumPy",
    "excel": "Excel",
    "ms-excel": "Excel",
    "vba": "VBA",
    "power bi": "Power BI",
    "tableau": "Tableau",
    "statistics": "Statistics",
    "scikit-learn": "Scikit-learn",
    "sklearn": "Scikit-learn",
    "machine learning": "Machine Learning",
    "deep learning": "Deep Learning",
    "natural language processing (nlp)": "NLP",
    "nlp": "NLP",
    "artificial intelligence": "Artificial Intelligence",
    "generative ai": "Generative AI",
    "data analytics": "Data Analytics",
    "data science": "Data Science",
    "data visualization": "Data Visualization",
    "c++": "C++",
    "c#": "C#",
    "c": "C",
    "java": "Java",
    "react": "React",
    "git": "Git",
    "github": "GitHub",
    "scada": "SCADA",
    "windows": "Windows",
    "networking": "Networking",
    "virtualization": "Virtualization",
}


def html_to_clean_text(html_or_text: str) -> str:
    """Convert HTML snippets or plain text into clean readable text."""
    if not html_or_text:
        return ""
    if "<" in html_or_text and ">" in html_or_text:
        soup = BeautifulSoup(html_or_text, "lxml")
        return re.sub(r"\n{3,}", "\n\n", soup.get_text("\n", strip=True)).strip()
    return html_or_text.strip()


def classify_role_category(job_title: str, jd_text: str = "") -> str:
    """Map job title and JD text into one of the target categories A-J (or Other)."""
    title_low = job_title.lower()
    for category, keywords in ROLE_CATEGORY_RULES:
        if any(kw in title_low for kw in keywords):
            return category
    jd_low = jd_text[:600].lower()
    for category, keywords in ROLE_CATEGORY_RULES:
        if any(kw in jd_low for kw in keywords):
            return category
    return "Other / Technology"


def extract_skills_from_text(
    jd_text: str,
    explicit_skills: Optional[list[str]] = None,
) -> tuple[list[str], list[str], list[str]]:
    """Return (mandatory_skills, preferred_skills, all_skills) from JD text and portal tags."""
    preferred_chunks: list[str] = []
    mandatory_chunks: list[str] = []

    for line in jd_text.splitlines():
        if PREFERRED_SECTION_RE.search(line):
            preferred_chunks.append(line)
        else:
            mandatory_chunks.append(line)

    # Also detect a "Preferred / Nice to have / Other Requirements" block spanning multiple lines
    split_pref = re.split(
        r"\n\s*(?:preferred|good to have|nice to have|bonus|desirable|other requirements)\b[^\n]*\n",
        jd_text,
        maxsplit=1,
        flags=re.IGNORECASE,
    )
    if len(split_pref) == 2:
        mandatory_text = split_pref[0]
        preferred_text = split_pref[1]
    else:
        mandatory_text = "\n".join(mandatory_chunks)
        preferred_text = "\n".join(preferred_chunks)

    mandatory: list[str] = []
    preferred: list[str] = []
    all_skills: list[str] = []
    seen_lower: set[str] = set()

    def _add(target: list[str], skill: str) -> None:
        canonical = CANONICAL_ALIASES.get(skill.strip().lower(), skill.strip())
        key = canonical.lower()
        if key in NON_SKILL_PERKS or not key:
            return
        if key not in seen_lower:
            seen_lower.add(key)
            target.append(canonical)
            all_skills.append(canonical)

    for skill in explicit_skills or []:
        cleaned = skill.strip()
        if cleaned:
            _add(mandatory, cleaned)

    for canonical, pattern in SKILL_PATTERNS.items():
        flags = 0 if canonical == "R" else re.IGNORECASE
        if re.search(pattern, mandatory_text, flags=flags):
            _add(mandatory, canonical)
        elif re.search(pattern, preferred_text, flags=flags):
            _add(preferred, canonical)

    return mandatory, preferred, all_skills


def detect_work_mode(text: str, job_location_type: Optional[str] = None) -> str:
    """Infer Remote / Hybrid / On-site from structured field or text."""
    if job_location_type and "TELECOMMUTE" in job_location_type.upper():
        return "Remote"
    low = text.lower()
    if any(k in low for k in ("work from home", "remote", "wfh")):
        if "hybrid" in low:
            return "Hybrid"
        return "Remote"
    if "hybrid" in low:
        return "Hybrid"
    if any(k in low for k in ("in-office", "on-site", "onsite", "in office")):
        return "On-site"
    return "Unknown"


def extract_experience_requirement(text: str) -> str:
    """Extract normalized experience requirement string if stated."""
    patterns = [
        r"\b(\d+\s*[-–to]+\s*\d+\s*(?:years?|yrs?))\b",
        r"\b(fresher|0\s*years?|no\s*prior\s*experience)\b",
        r"\b(\d+\+?\s*(?:years?|yrs?)\s*(?:of\s*)?experience)\b",
    ]
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            return re.sub(r"\s+", " ", m.group(1)).strip()
    return "None stated"


def analyze_undergrad_eligibility(
    job_title: str,
    jd_text: str,
    who_can_apply: str = "",
    employment_type: str = "",
    graduation_year: int = 2027,
) -> tuple[Optional[bool], str, list[str]]:
    """Determine if a current May 2027 B.Tech undergrad is eligible."""
    combined = f"{job_title}\n{who_can_apply}\n{jd_text}"
    low = combined.lower()

    batches = sorted(set(re.findall(r"\b(202[3-8])\b", combined)))
    notes: list[str] = []

    # Hard disqualifiers for current May 2027 undergrad
    if re.search(r"\b(?:requires?|only|must\s+(?:be|have))\s+(?:current\s+)?(?:m\.?tech|m\.?s\.?|masters?|phd)\b", low):
        return False, "Requires Master's/PhD degree (not B.Tech undergrad).", batches

    if batches and str(graduation_year) not in batches and any(b in ("2024", "2025", "2026") for b in batches):
        # e.g. explicitly asks for 2024-2026 graduates only
        if any(k in low for k in ("graduates", "passout", "pass-out", "batch")):
            return False, f"Mentions batch/graduates {', '.join(batches)} (excludes {graduation_year}).", batches

    # Check local city restrictions (e.g. Internshala "are from Pune only")
    city_only = re.search(r"\bare\s+from\s+([A-Za-z\s]+?)\s+only\b", combined, re.IGNORECASE)
    if city_only:
        notes.append(f"Location restriction: {city_only.group(0)}.")

    if "in-office" in low or "full time (in-office)" in low:
        notes.append("Requires full-time in-office attendance (verify college semester permission).")

    if str(graduation_year) in batches:
        notes.append(f"Explicitly lists {graduation_year} batch.")
        return True, " ".join(notes), batches

    if "intern" in employment_type.lower() or "intern" in job_title.lower():
        if who_can_apply:
            notes.append("Internship with 'Who can apply' rules; confirm college availability.")
        else:
            notes.append("Internship role; likely open to 2027 undergrads unless batch-restricted.")
        return True, " ".join(notes), batches

    if re.search(r"\b(?:b\.?tech|bachelor|undergraduate|pursuing)\b", low):
        notes.append("Accepts Bachelor's/undergraduate candidates.")
        return True, " ".join(notes), batches

    return None, ("Eligibility unclear from JD; verify manually." if not notes else " ".join(notes)), batches


def extract_qualifications(jd_text: str) -> tuple[list[str], list[str]]:
    """Extract concise mandatory and preferred qualification bullets."""
    mandatory: list[str] = []
    preferred: list[str] = []
    in_preferred = False

    for raw_line in jd_text.splitlines():
        line = raw_line.strip("•*- \t")
        if not line or len(line) < 12:
            continue
        low = line.lower()
        if any(h in low for h in ("preferred", "good to have", "nice to have", "bonus")):
            in_preferred = True
            continue
        if any(h in low for h in ("requirements", "qualifications", "who can apply", "skills required", "must have")):
            in_preferred = False
            continue
        if any(k in low for k in ("degree", "b.tech", "bachelor", "experience", "proficiency", "knowledge", "strong", "available", "only those")):
            target = preferred if in_preferred else mandatory
            if len(target) < 6 and line not in target:
                target.append(line[:200])

    return mandatory, preferred


def compute_days_ago(posted_date_str: Optional[str], reference_date: Optional[date] = None) -> Optional[int]:
    """Parse ISO or common date strings and return age in days relative to reference_date."""
    if not posted_date_str:
        return None
    ref = reference_date or date.today()
    cleaned = posted_date_str.strip()

    # Handle relative strings like "2 days ago"
    rel = re.search(r"(\d+)\s+days?\s+ago", cleaned, re.IGNORECASE)
    if rel:
        return int(rel.group(1))
    if "today" in cleaned.lower() or "just now" in cleaned.lower():
        return 0

    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%d %b %Y", "%d %B %Y"):
        try:
            dt = datetime.strptime(cleaned[:19], fmt).date()
            return max(0, (ref - dt).days)
        except ValueError:
            continue
    return None
