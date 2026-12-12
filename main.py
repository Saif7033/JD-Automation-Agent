"""CLI entrypoint for Job Discovery & Application Assistant."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from src.agents.application_preparer import ApplicationPreparationAgent
from src.agents.application_tracker import ApplicationTrackingAgent
from src.agents.resume_cover_letter import ResumeCoverLetterAgent
from src.agents.resume_matcher import ResumeMatchingAgent
from src.candidate.profile import load_preferences, load_verified_profile
from src.integrations.email_connector import EmailConfig, EmailConnector
from src.integrations.portal_sessions import PortalSessionManager
from src.models import JobListing, VerificationStatus
from src.reports.exporter import export_all_reports
from src.storage.database import get_connection
from src.workflows.pipeline import run_discovery_pipeline


def _cmd_research(args: argparse.Namespace) -> None:
    pdf_path = Path(args.pdf) if args.pdf else None
    summary = run_discovery_pipeline(
        pdf_path=pdf_path,
        limit_companies=args.limit,
        run_type="recurring_daily" if args.recurring else "manual_research",
    )
    print(json.dumps(summary, indent=2))


def _cmd_prepare(args: argparse.Namespace) -> None:
    profile = load_verified_profile()
    prefs = load_preferences()
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM job_listings WHERE job_uid=?", (args.job_uid,)).fetchone()
    if not row:
        raise SystemExit(f"Job UID not found in SQLite: {args.job_uid}")

    job = JobListing(
        job_uid=row["job_uid"],
        company_name=row["company_name"],
        job_title=row["job_title"],
        category=row["category"],
        location=row["location"] or "",
        experience=row["experience"] or "",
        employment_type=row["employment_type"] or "",
        work_mode=row["work_mode"] or "",
        posted_date=row["posted_date"],
        posted_days_ago=row["posted_days_ago"],
        application_deadline=row["application_deadline"],
        salary=row["salary"] or "",
        jd_url=row["jd_url"],
        apply_url=row["apply_url"],
        source=row["source"] or "",
        ats_platform=row["ats_platform"],
        verification_status=VerificationStatus(row["verification_status"]),
        jd_text=row["jd_text"] or "",
    )
    match = ResumeMatchingAgent().match_job(job, profile, prefs)
    pack = ResumeCoverLetterAgent().build_application_pack(profile, job, match)
    portal_mgr = PortalSessionManager()
    p_key = portal_mgr.infer_portal_for_url(job.apply_url)
    p_info = portal_mgr.get_portal(p_key) if p_key else None
    preview = ApplicationPreparationAgent().prepare_live_application(
        job,
        profile,
        pack,
        fill_draft=args.fill_draft,
        approve_upload=args.approve_upload,
        portal_profile_dir=Path(p_info.profile_dir) if p_info else None,
    )
    tracker = ApplicationTrackingAgent()
    tracker.record_prepared_application(job, pack, status="awaiting_approval")
    print(preview.model_dump_json(indent=2))


def _cmd_connect(args: argparse.Namespace) -> None:
    mgr = PortalSessionManager()
    if args.login_url:
        info = mgr.register_custom_portal(args.portal, args.login_url, args.jobs_url)
        key = info.portal_key
    else:
        key = args.portal
    updated = mgr.launch_interactive_login(key, timeout_seconds=args.timeout)
    print(updated.model_dump_json(indent=2))


def _cmd_discover_portal(args: argparse.Namespace) -> None:
    mgr = PortalSessionManager()
    jobs = mgr.discover_jobs_from_connected_portal(args.portal, search_url=args.url, max_jobs=args.limit)
    profile = load_verified_profile()
    ranked = ResumeMatchingAgent().rank_jobs(jobs, profile, load_preferences())
    tracker = ApplicationTrackingAgent()
    new_cnt, upd_cnt, _ = tracker.upsert_jobs(ranked)
    export_all_reports()
    print(json.dumps({"portal": args.portal, "discovered": len(jobs), "new": new_cnt, "updated": upd_cnt}, indent=2))


def _cmd_sync_email(args: argparse.Namespace) -> None:
    cfg = EmailConfig.from_env()
    if cfg is None:
        raise SystemExit("Set JOB_EMAIL_ADDRESS and JOB_EMAIL_APP_PASSWORD in environment / .env first.")
    connector = EmailConnector()
    events = connector.sync_recruiter_emails(cfg, days_back=args.days, auto_update_tracker=args.update_tracker)
    print(json.dumps([e.model_dump() for e in events], indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="AI Job Discovery & Application Assistant")
    sub = parser.add_subparsers(dest="command", required=True)

    res_p = sub.add_parser("research", help="Run PDF extraction, job discovery, matching, and exports")
    res_p.add_argument("--pdf", type=str, default=None, help="Path to companies/shortlist PDF")
    res_p.add_argument("--limit", type=int, default=None, help="Optional max companies to check")
    res_p.add_argument("--recurring", action="store_true", help="Tag run as recurring daily research")
    res_p.set_defaults(func=_cmd_research)

    prep_p = sub.add_parser("prepare", help="Prepare draft application preview for a job_uid (never auto-submits)")
    prep_p.add_argument("job_uid", type=str, help="job_uid from SQLite job_listings")
    prep_p.add_argument("--fill-draft", action="store_true", help="Prefill non-sensitive form fields in draft mode")
    prep_p.add_argument("--approve-upload", action="store_true", help="Explicitly approve uploading resume PDF")
    prep_p.set_defaults(func=_cmd_prepare)

    conn_p = sub.add_parser("connect", help="Open private local browser window to sign in to any portal")
    conn_p.add_argument("portal", type=str, help="Portal key (unstop, linkedin, naukri, internshala, or custom name)")
    conn_p.add_argument("--login-url", type=str, default=None, help="Login URL when registering a custom website")
    conn_p.add_argument("--jobs-url", type=str, default=None, help="Optional jobs/search URL for custom website")
    conn_p.add_argument("--timeout", type=int, default=300, help="Seconds to wait for interactive login")
    conn_p.set_defaults(func=_cmd_connect)

    d_port = sub.add_parser("discover-portal", help="Discover jobs using an already-connected private portal session")
    d_port.add_argument("portal", type=str, help="Connected portal key")
    d_port.add_argument("--url", type=str, default=None, help="Optional custom search URL")
    d_port.add_argument("--limit", type=int, default=10, help="Max jobs to inspect")
    d_port.set_defaults(func=_cmd_discover_portal)

    mail_p = sub.add_parser("sync-email", help="Read-only IMAP sync for recruiter replies and interview invites")
    mail_p.add_argument("--days", type=int, default=14, help="Lookback days")
    mail_p.add_argument("--update-tracker", action="store_true", help="Automatically update application status from replies")
    mail_p.set_defaults(func=_cmd_sync_email)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
