"""Part 8 Report Exporter: Excel (clickable links), CSV, and Markdown summaries."""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path
from typing import Optional

import openpyxl
from openpyxl.styles import Font, PatternFill

from src.config import DB_PATH, OUTPUT_DIR, setup_logging
from src.storage.database import get_connection

logger = setup_logging(__name__)

JOB_EXPORT_COLUMNS = [
    "Company",
    "Job Title",
    "Category",
    "Location",
    "Experience",
    "Employment Type",
    "Work Mode",
    "Posted Date",
    "Salary",
    "Skills",
    "Match Score",
    "Match Explanation",
    "Resume Recommendation",
    "Job Description URL",
    "Direct Apply URL",
    "Source",
    "Verification Status",
    "Last Checked",
]


def _style_header_and_widths(ws, headers: list[str]) -> None:
    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    for col_idx, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = max(16, min(42, len(header) + 6))
    ws.freeze_panes = "A2"


def _apply_clickable_links(ws, headers: list[str], link_columns: tuple[str, ...]) -> None:
    link_font = Font(color="0563C1", underline="single")
    for col_name in link_columns:
        if col_name not in headers:
            continue
        col_idx = headers.index(col_name) + 1
        for row_idx in range(2, ws.max_row + 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            val = str(cell.value or "").strip()
            if val.startswith(("http://", "https://")):
                cell.hyperlink = val
                cell.font = link_font


def _fetch_job_rows(db_path: Optional[Path] = None) -> list[dict]:
    with get_connection(db_path) as conn:
        jobs = conn.execute(
            """
            SELECT * FROM job_listings
            ORDER BY COALESCE(match_score, 0) DESC, COALESCE(posted_days_ago, 999) ASC
            """
        ).fetchall()

        rows: list[dict] = []
        for j in jobs:
            skill_rows = conn.execute(
                "SELECT skill_name FROM job_skills WHERE job_uid=? ORDER BY requirement_type, id",
                (j["job_uid"],),
            ).fetchall()
            skills_str = ", ".join(r["skill_name"] for r in skill_rows)
            rows.append(
                {
                    "Company": j["company_name"],
                    "Job Title": j["job_title"],
                    "Category": j["category"],
                    "Location": j["location"] or "",
                    "Experience": j["experience"] or "",
                    "Employment Type": j["employment_type"] or "",
                    "Work Mode": j["work_mode"] or "",
                    "Posted Date": j["posted_date"] or "",
                    "Salary": j["salary"] or "",
                    "Skills": skills_str,
                    "Match Score": j["match_score"] if j["match_score"] is not None else "",
                    "Match Explanation": j["match_explanation"] or "",
                    "Resume Recommendation": j["resume_recommendation"] or "",
                    "Job Description URL": j["jd_url"],
                    "Direct Apply URL": j["apply_url"],
                    "Source": j["source"] or "",
                    "Verification Status": j["verification_status"],
                    "Last Checked": j["last_checked"],
                }
            )
        return rows


def export_verified_jobs(
    db_path: Optional[Path] = None,
    output_dir: Optional[Path] = None,
) -> tuple[Path, Path]:
    """Export job_listings to output/verified_jobs.csv and output/verified_jobs.xlsx."""
    out = output_dir or OUTPUT_DIR
    out.mkdir(parents=True, exist_ok=True)
    csv_path = out / "verified_jobs.csv"
    xlsx_path = out / "verified_jobs.xlsx"

    rows = _fetch_job_rows(db_path)

    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=JOB_EXPORT_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Verified Jobs"
    ws.append(JOB_EXPORT_COLUMNS)
    for row in rows:
        ws.append([row[col] for col in JOB_EXPORT_COLUMNS])

    _style_header_and_widths(ws, JOB_EXPORT_COLUMNS)
    _apply_clickable_links(ws, JOB_EXPORT_COLUMNS, ("Job Description URL", "Direct Apply URL"))
    wb.save(str(xlsx_path))
    logger.info("Exported %d jobs to %s and %s", len(rows), csv_path, xlsx_path)
    return xlsx_path, csv_path


def export_application_tracker(
    db_path: Optional[Path] = None,
    output_dir: Optional[Path] = None,
) -> Path:
    """Export applications + follow-ups to output/application_tracker.xlsx with clickable links."""
    out = output_dir or OUTPUT_DIR
    out.mkdir(parents=True, exist_ok=True)
    xlsx_path = out / "application_tracker.xlsx"

    headers = [
        "Application ID",
        "Company",
        "Job Title",
        "Status",
        "Approval Status",
        "ATS Platform",
        "Resume Variant",
        "Applied Date",
        "Apply URL",
        "Resume Path",
        "Cover Letter Path",
        "Notes",
        "Updated At",
    ]

    with get_connection(db_path) as conn:
        apps = conn.execute("SELECT * FROM applications ORDER BY updated_at DESC").fetchall()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Application Tracker"
    ws.append(headers)
    for a in apps:
        ws.append(
            [
                a["id"],
                a["company_name"],
                a["job_title"],
                a["status"],
                a["approval_status"],
                a["ats_platform"] or "",
                a["resume_variant"] or "",
                a["applied_date"] or "",
                a["apply_url"],
                a["resume_path"] or "",
                a["cover_letter_path"] or "",
                a["notes"] or "",
                a["updated_at"],
            ]
        )

    _style_header_and_widths(ws, headers)
    _apply_clickable_links(ws, headers, ("Apply URL",))
    wb.save(str(xlsx_path))
    logger.info("Exported %d applications to %s", len(apps), xlsx_path)
    return xlsx_path


def export_research_summary(
    db_path: Optional[Path] = None,
    output_dir: Optional[Path] = None,
) -> Path:
    """Generate output/research_summary.md summarizing discovery, matches, and tracking."""
    out = output_dir or OUTPUT_DIR
    out.mkdir(parents=True, exist_ok=True)
    md_path = out / "research_summary.md"

    with get_connection(db_path) as conn:
        total_companies = conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
        checked_companies = conn.execute("SELECT COUNT(*) FROM companies WHERE last_checked IS NOT NULL").fetchone()[0]
        total_jobs = conn.execute("SELECT COUNT(*) FROM job_listings").fetchone()[0]
        active_jobs = conn.execute(
            "SELECT COUNT(*) FROM job_listings WHERE verification_status='verified_active'"
        ).fetchone()[0]
        top_matches = conn.execute(
            """
            SELECT company_name, job_title, category, location, work_mode, match_score, recommendation, apply_url
            FROM job_listings
            WHERE verification_status='verified_active'
            ORDER BY COALESCE(match_score, 0) DESC
            LIMIT 10
            """
        ).fetchall()
        app_counts = conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM applications GROUP BY status"
        ).fetchall()
        logs = conn.execute(
            "SELECT run_type, source_input, companies_checked, active_jobs_found, new_jobs_added, failed_checks, started_at FROM research_logs ORDER BY id DESC LIMIT 5"
        ).fetchall()

    lines = [
        "# Job Discovery & Application Research Summary",
        f"_Generated at: {datetime.now().isoformat(timespec='seconds')}_",
        "",
        "## Overview",
        f"- **Companies extracted:** {total_companies}",
        f"- **Companies checked:** {checked_companies}",
        f"- **Total job records:** {total_jobs}",
        f"- **Verified active jobs:** {active_jobs}",
        "",
        "## Top Verified Matches",
        "| Company | Role | Category | Location | Mode | Score | Recommendation | Apply |",
        "| :--- | :--- | :--- | :--- | :--- | :---: | :--- | :--- |",
    ]
    for r in top_matches:
        score = f"{r['match_score']:.1f}" if r["match_score"] is not None else "N/A"
        lines.append(
            f"| {r['company_name']} | {r['job_title']} | {r['category']} | {r['location']} | {r['work_mode']} | {score} | {r['recommendation'] or ''} | [Apply]({r['apply_url']}) |"
        )

    lines.extend(["", "## Application Status Counts"])
    if app_counts:
        for row in app_counts:
            lines.append(f"- **{row['status']}**: {row['cnt']}")
    else:
        lines.append("- No applications prepared yet.")

    lines.extend(["", "## Recent Research Runs"])
    if logs:
        for lg in logs:
            lines.append(
                f"- `{lg['started_at']}` ({lg['run_type']} / {lg['source_input']}): checked={lg['companies_checked']}, active={lg['active_jobs_found']}, new={lg['new_jobs_added']}, failed={lg['failed_checks']}"
            )
    else:
        lines.append("- No research runs logged yet.")

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    logger.info("Exported research summary to %s", md_path)
    return md_path


def export_all_reports(
    db_path: Optional[Path] = None,
    output_dir: Optional[Path] = None,
) -> dict[str, Path]:
    """Generate all Part 8 outputs."""
    target_db = db_path or DB_PATH
    xlsx_jobs, csv_jobs = export_verified_jobs(target_db, output_dir)
    xlsx_apps = export_application_tracker(target_db, output_dir)
    summary_md = export_research_summary(target_db, output_dir)
    return {
        "verified_jobs_xlsx": xlsx_jobs,
        "verified_jobs_csv": csv_jobs,
        "application_tracker_xlsx": xlsx_apps,
        "research_summary_md": summary_md,
    }
