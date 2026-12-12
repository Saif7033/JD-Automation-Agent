"""Offline tests for Private Portal Connections and Email Sync / Approval Gates."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from src.agents.application_tracker import ApplicationTrackingAgent
from src.agents.resume_cover_letter import ResumeCoverLetterAgent
from src.agents.resume_matcher import ResumeMatchingAgent
from src.candidate.profile import load_verified_profile
from src.integrations.email_connector import (
    EmailConfig,
    EmailConnector,
    RecruiterEmailEvent,
    classify_recruiter_email,
)
from src.integrations.portal_sessions import PortalSessionManager
from src.models import JobListing, VerificationStatus


def test_portal_registration_isolation_and_disconnect(tmp_path: Path) -> None:
    db_file = tmp_path / "portals.db"
    profiles_dir = tmp_path / "profiles"
    mgr = PortalSessionManager(db_path=db_file, profiles_root=profiles_dir)

    portals = mgr.list_portals()
    keys = {p.portal_key for p in portals}
    assert {"unstop", "linkedin", "naukri", "internshala"}.issubset(keys)

    custom = mgr.register_custom_portal(
        display_name="Cutshort",
        login_url="https://cutshort.io/login",
        jobs_url="https://cutshort.io/jobs/data-science",
    )
    assert custom.portal_key == "cutshort"
    assert custom.status == "not_connected"

    # Simulate an established local browser profile directory
    pdir = Path(custom.profile_dir)
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "Cookies").write_text("local-browser-session", encoding="utf-8")
    mgr.mark_portal_status("cutshort", "connected")

    assert mgr.infer_portal_for_url("https://cutshort.io/jobs/ai-intern") == "cutshort"

    # Disconnecting removes the local profile directory cleanly
    mgr.disconnect_portal("cutshort")
    assert not pdir.exists()
    assert mgr.get_portal("cutshort").status == "not_connected"

    # Ensure zero password/OTP columns exist in connected_portals
    with sqlite3.connect(str(db_file)) as conn:
        cols = [r[1].lower() for r in conn.execute("PRAGMA table_info(connected_portals)").fetchall()]
    assert not any(bad in col for col in cols for bad in ("password", "otp", "secret", "cookie"))


def test_email_classification_sync_and_approval_gate(tmp_path: Path) -> None:
    db_file = tmp_path / "email_test.db"
    tracker = ApplicationTrackingAgent(db_path=db_file)
    profile = load_verified_profile()

    job = JobListing(
        job_uid="email-job-1",
        company_name="OakNorth",
        job_title="Intern - Gen AI",
        category="Generative AI Engineer",
        location="Gurugram",
        jd_url="https://jobs.ashbyhq.com/oaknorth/1",
        apply_url="https://jobs.ashbyhq.com/oaknorth/1/application",
        verification_status=VerificationStatus.VERIFIED_ACTIVE,
        jd_text="Gen AI Intern",
    )
    match = ResumeMatchingAgent().match_job(job, profile)
    tracker.upsert_jobs([(job, match)])
    pack = ResumeCoverLetterAgent().build_application_pack(profile, job, match, user_overrides=None)
    tracker.record_prepared_application(job, pack, status="submitted_manually")

    cls1, comp1 = classify_recruiter_email(
        subject="Interview invitation for Intern - Gen AI at OakNorth",
        body="Hi Saif, we would like to schedule a call via Google Meet.",
        sender="talent@oaknorth.co.uk",
        known_companies=["OakNorth", "Nexaora"],
    )
    assert cls1 == "interview_invite"
    assert comp1 == "OakNorth"

    cls2, comp2 = classify_recruiter_email(
        subject="Update on your Nexaora application",
        body="Unfortunately we are not moving forward at this time.",
        sender="hr@nexaora.com",
        known_companies=["OakNorth", "Nexaora"],
    )
    assert cls2 == "rejection"
    assert comp2 == "Nexaora"

    connector = EmailConnector(db_path=db_file)
    ev = RecruiterEmailEvent(
        message_uid="<msg-123@oaknorth>",
        sender="talent@oaknorth.co.uk",
        subject="Interview invitation for Intern - Gen AI at OakNorth",
        received_at="2026-12-13",
        company_name="OakNorth",
        classification="interview_invite",
        snippet="Schedule a call",
        matched_job_uid="email-job-1",
    )
    connector.save_email_events([ev], auto_update_tracker=True)

    with sqlite3.connect(str(db_file)) as conn:
        status_row = conn.execute(
            "SELECT status FROM applications WHERE job_uid='email-job-1'"
        ).fetchone()
    assert status_row[0] == "interview"

    # Approval gate must block sending unless approved_by_user=True
    cfg = EmailConfig(
        provider="gmail",
        email_address="saif@example.com",
        app_password="app-password-not-stored",
        imap_host="imap.gmail.com",
        smtp_host="smtp.gmail.com",
    )
    with pytest.raises(PermissionError):
        connector.send_approved_email(
            cfg,
            to_email="talent@oaknorth.co.uk",
            subject="Thank you",
            body="Looking forward to our call.",
            approved_by_user=False,
        )
