"""SQLite database initialization and connection management (Part 6 schema)."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from src.config import DB_PATH

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_key TEXT NOT NULL UNIQUE,
    company_name TEXT NOT NULL,
    url TEXT NOT NULL,
    normalized_url TEXT NOT NULL,
    link_category TEXT NOT NULL,
    ats_platform TEXT,
    source_pdf TEXT,
    source_pages TEXT,
    is_valid_url INTEGER NOT NULL DEFAULT 1,
    validation_error TEXT,
    last_checked TEXT,
    check_status TEXT DEFAULT 'pending',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS job_listings (
    job_uid TEXT PRIMARY KEY,
    company_name TEXT NOT NULL,
    job_title TEXT NOT NULL,
    category TEXT NOT NULL,
    location TEXT,
    experience TEXT,
    employment_type TEXT,
    work_mode TEXT,
    posted_date TEXT,
    posted_days_ago INTEGER,
    application_deadline TEXT,
    salary TEXT,
    accepts_undergrad INTEGER,
    eligibility_notes TEXT,
    jd_url TEXT NOT NULL,
    apply_url TEXT NOT NULL,
    source TEXT,
    ats_platform TEXT,
    external_job_id TEXT,
    verification_status TEXT NOT NULL,
    verification_notes TEXT,
    jd_text TEXT,
    match_score REAL,
    match_explanation TEXT,
    recommendation TEXT,
    resume_recommendation TEXT,
    last_checked TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS job_skills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_uid TEXT NOT NULL,
    skill_name TEXT NOT NULL,
    requirement_type TEXT NOT NULL CHECK (requirement_type IN ('mandatory', 'preferred')),
    is_matched INTEGER NOT NULL DEFAULT 0,
    UNIQUE (job_uid, skill_name, requirement_type),
    FOREIGN KEY (job_uid) REFERENCES job_listings(job_uid) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS candidate_profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    name TEXT NOT NULL,
    email TEXT,
    phone TEXT,
    linkedin_url TEXT,
    github_url TEXT,
    city TEXT,
    degree TEXT NOT NULL,
    institution TEXT NOT NULL,
    education_period TEXT NOT NULL,
    graduation_date TEXT NOT NULL,
    cgpa REAL NOT NULL,
    skills_json TEXT NOT NULL,
    projects_json TEXT NOT NULL,
    experience_json TEXT NOT NULL,
    cv_source TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS resume_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    variant_name TEXT NOT NULL UNIQUE,
    file_path TEXT NOT NULL,
    target_category TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_uid TEXT NOT NULL UNIQUE,
    company_name TEXT NOT NULL,
    job_title TEXT NOT NULL,
    apply_url TEXT NOT NULL,
    ats_platform TEXT,
    status TEXT NOT NULL DEFAULT 'prepared',
    resume_variant TEXT,
    resume_path TEXT,
    cover_letter_path TEXT,
    applied_date TEXT,
    approval_status TEXT NOT NULL DEFAULT 'awaiting_approval',
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (job_uid) REFERENCES job_listings(job_uid) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS application_answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_uid TEXT NOT NULL,
    question TEXT NOT NULL,
    answer TEXT,
    needs_user_input INTEGER NOT NULL DEFAULT 0,
    prompt_for_user TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (job_uid, question),
    FOREIGN KEY (job_uid) REFERENCES job_listings(job_uid) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS recruiter_contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_name TEXT NOT NULL,
    contact_name TEXT,
    role_title TEXT,
    email TEXT,
    linkedin_url TEXT,
    outreach_message TEXT,
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS follow_ups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER NOT NULL,
    follow_up_date TEXT NOT NULL,
    channel TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (application_id) REFERENCES applications(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS research_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_type TEXT NOT NULL,
    source_input TEXT,
    companies_checked INTEGER NOT NULL DEFAULT 0,
    active_jobs_found INTEGER NOT NULL DEFAULT 0,
    new_jobs_added INTEGER NOT NULL DEFAULT 0,
    failed_checks INTEGER NOT NULL DEFAULT 0,
    notes TEXT,
    started_at TEXT NOT NULL DEFAULT (datetime('now')),
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS connected_portals (
    portal_key TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    login_url TEXT NOT NULL,
    jobs_url TEXT,
    profile_dir TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'not_connected',
    last_used_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS email_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_uid TEXT NOT NULL UNIQUE,
    sender TEXT NOT NULL,
    subject TEXT NOT NULL,
    received_at TEXT,
    company_name TEXT,
    classification TEXT NOT NULL,
    snippet TEXT,
    matched_job_uid TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def init_db(db_path: Optional[Path] = None) -> Path:
    """Initialize SQLite database and create all required tables if absent."""
    target = db_path or DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target))
    try:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()
    return target


@contextmanager
def get_connection(db_path: Optional[Path] = None) -> Iterator[sqlite3.Connection]:
    """Yield a configured SQLite connection with Row factory and foreign keys enabled."""
    target = init_db(db_path)
    conn = sqlite3.connect(str(target))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()
