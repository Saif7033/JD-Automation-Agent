"""End-to-end pipeline, recurring research, Excel clickable hyperlink, and app smoke tests."""

from __future__ import annotations

import csv
import importlib
from pathlib import Path

import openpyxl

from src.agents.job_discovery import JobDiscoveryAgent
from src.config import INPUT_DIR
from src.reports.exporter import JOB_EXPORT_COLUMNS
from src.workflows.pipeline import run_discovery_pipeline


def test_end_to_end_pipeline_recurring_and_excel_exports(
    tmp_path: Path,
    monkeypatch,
) -> None:
    sample_html = """
    <html><head>
      <script type="application/ld+json">
      {
        "@type": "JobPosting",
        "title": "AI Engineer Intern",
        "description": "<p>Build LangChain and RAG workflows using Python, SQL, and Scikit-learn. Open to 2027 batch.</p>",
        "hiringOrganization": {"name": "OakNorth"},
        "datePosted": "2026-12-12",
        "jobLocationType": "TELECOMMUTE",
        "employmentType": "INTERN"
      }
      </script>
    </head><body></body></html>
    """

    def fake_fetch(self, url: str):
        return 200, url, sample_html

    monkeypatch.setattr(JobDiscoveryAgent, "fetch_url", fake_fetch)

    db_file = tmp_path / "e2e.db"
    out_dir = tmp_path / "output"
    pdf_path = tmp_path / "companies_e2e.pdf"

    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 60), "OakNorth: https://jobs.ashbyhq.com/oaknorth/1")
    page.insert_text((50, 90), "Nexaora: https://internshala.com/internship/detail/example-1")
    page.insert_text((50, 120), "Codeatrix: https://internshala.com/internship/detail/example-2")
    doc.save(str(pdf_path))
    doc.close()

    # First run: discovers new high-match jobs
    res1 = run_discovery_pipeline(
        pdf_path=pdf_path,
        limit_companies=3,
        run_type="manual_research",
        db_path=db_file,
        output_dir=out_dir,
    )
    assert res1["companies_checked"] == 3
    assert res1["new_jobs_added"] >= 1
    assert len(res1["high_match_notifications"]) >= 1

    # Second recurring run on same data: 0 genuinely new jobs added
    res2 = run_discovery_pipeline(
        pdf_path=pdf_path,
        limit_companies=3,
        run_type="recurring_daily",
        db_path=db_file,
        output_dir=out_dir,
    )
    assert res2["new_jobs_added"] == 0

    # Verify Part 8 reports & clickable hyperlinks in Excel
    xlsx_jobs = out_dir / "verified_jobs.xlsx"
    csv_jobs = out_dir / "verified_jobs.csv"
    xlsx_apps = out_dir / "application_tracker.xlsx"
    summary_md = out_dir / "research_summary.md"
    comp_rep = out_dir / "company_extraction_report.csv"

    for p in (xlsx_jobs, csv_jobs, xlsx_apps, summary_md, comp_rep):
        assert p.exists(), f"Missing expected report: {p}"

    with csv_jobs.open(encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        assert reader.fieldnames == JOB_EXPORT_COLUMNS
        rows = list(reader)
        assert len(rows) >= 1

    wb = openpyxl.load_workbook(str(xlsx_jobs))
    ws = wb["Verified Jobs"]
    apply_col = JOB_EXPORT_COLUMNS.index("Direct Apply URL") + 1
    assert ws.cell(row=2, column=apply_col).hyperlink is not None


def test_streamlit_app_imports_cleanly() -> None:
    module = importlib.import_module("app")
    assert hasattr(module, "main")
    assert len(module.NAV_PAGES) == 12


def test_streamlit_dashboard_clickable_kpi_navigation() -> None:
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file("app.py", default_timeout=15)
    at.run()
    assert not at.exception

    # Click "New Jobs (Last 7 Days)" KPI card button and verify redirect to Discover Jobs
    btn_7d = next(b for b in at.button if b.key == "kpi_7d")
    btn_7d.click().run()
    assert not at.exception
    assert at.session_state["nav_page"] == "Discover Jobs"
    assert at.session_state["nav_filter"] == {"max_days": 7}


def test_streamlit_dashboard_empty_db_no_keyerror(tmp_path: Path, monkeypatch) -> None:
    from streamlit.testing.v1 import AppTest
    import src.config as cfg
    import src.storage.database as db_mod

    empty_db = tmp_path / "empty.db"
    monkeypatch.setattr(cfg, "DB_PATH", empty_db)
    monkeypatch.setattr(db_mod, "DB_PATH", empty_db)

    at = AppTest.from_file("app.py", default_timeout=15)
    at.run()
    assert not at.exception
