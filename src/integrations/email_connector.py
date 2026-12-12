"""Private Email Integration (Read-Only IMAP Recruiter Sync & Approval-Gated SMTP).

Never stores passwords or OTPs in SQLite or log files. Credentials are read
only from environment variables or ephemeral in-memory session input.
"""

from __future__ import annotations

import email
import imaplib
import os
import re
import smtplib
from datetime import datetime, timedelta
from email.header import decode_header
from email.message import EmailMessage
from pathlib import Path
from typing import Optional

from pydantic import BaseModel

from src.config import DB_PATH, setup_logging
from src.storage.database import get_connection, init_db

logger = setup_logging(__name__)

EMAIL_PROVIDERS: dict[str, tuple[str, int, str, int]] = {
    "gmail": ("imap.gmail.com", 993, "smtp.gmail.com", 465),
    "outlook": ("outlook.office365.com", 993, "smtp.office365.com", 587),
    "yahoo": ("imap.mail.yahoo.com", 993, "smtp.mail.yahoo.com", 465),
}


class EmailConfig(BaseModel):
    """Ephemeral email connection settings (never persisted to SQLite)."""

    provider: str = "gmail"
    email_address: str
    app_password: str
    imap_host: str
    imap_port: int = 993
    smtp_host: str
    smtp_port: int = 465

    @classmethod
    def from_env(cls) -> Optional["EmailConfig"]:
        addr = os.getenv("JOB_EMAIL_ADDRESS", "").strip()
        pwd = os.getenv("JOB_EMAIL_APP_PASSWORD", "").strip()
        if not addr or not pwd:
            return None
        provider = os.getenv("JOB_EMAIL_PROVIDER", "gmail").strip().lower()
        d_imap, d_imap_port, d_smtp, d_smtp_port = EMAIL_PROVIDERS.get(
            provider, ("imap.gmail.com", 993, "smtp.gmail.com", 465)
        )
        return cls(
            provider=provider,
            email_address=addr,
            app_password=pwd,
            imap_host=os.getenv("JOB_EMAIL_IMAP_HOST", "").strip() or d_imap,
            imap_port=d_imap_port,
            smtp_host=os.getenv("JOB_EMAIL_SMTP_HOST", "").strip() or d_smtp,
            smtp_port=d_smtp_port,
        )


class RecruiterEmailEvent(BaseModel):
    message_uid: str
    sender: str
    subject: str
    received_at: str
    company_name: Optional[str] = None
    classification: str
    snippet: str
    matched_job_uid: Optional[str] = None


def _decode_mime_header(raw_val: Optional[str]) -> str:
    if not raw_val:
        return ""
    parts = decode_header(raw_val)
    decoded: list[str] = []
    for chunk, charset in parts:
        if isinstance(chunk, bytes):
            decoded.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            decoded.append(str(chunk))
    return "".join(decoded).strip()


def _extract_plain_body(msg: email.message.Message) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get("Content-Disposition") or "")
            if ctype == "text/plain" and "attachment" not in disp.lower():
                payload = part.get_payload(decode=True)
                if payload:
                    return payload.decode(part.get_content_charset() or "utf-8", errors="replace")
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            return payload.decode(msg.get_content_charset() or "utf-8", errors="replace")
    return ""


def classify_recruiter_email(
    subject: str,
    body: str,
    sender: str,
    known_companies: list[str],
) -> tuple[str, Optional[str]]:
    """Classify an email into interview/reply/assessment/rejection/confirmation and match company."""
    combined = f"{subject}\n{body[:1500]}\n{sender}".lower()

    matched_company: Optional[str] = None
    for comp in sorted(known_companies, key=len, reverse=True):
        if len(comp.strip()) >= 3 and re.search(rf"\b{re.escape(comp.strip().lower())}\b", combined):
            matched_company = comp
            break

    if any(k in combined for k in ("interview", "schedule a call", "shortlisted for", "meet the team", "google meet", "zoom")):
        return "interview_invite", matched_company
    if any(k in combined for k in ("coding test", "assessment", "hackerrank", "codility", "assignment", "take-home")):
        return "assessment_or_assignment", matched_company
    if any(k in combined for k in ("unfortunately", "not moving forward", "regret to inform", "not selected", "rejected")):
        return "rejection", matched_company
    if any(k in combined for k in ("thank you for applying", "application received", "successfully applied", "we received your application")):
        return "application_confirmation", matched_company
    if matched_company or any(k in combined for k in ("recruiter", "talent acquisition", "hiring team", "internship", "opportunity")):
        return "recruiter_reply", matched_company
    return "other", matched_company


class EmailConnector:
    """Private IMAP inbox sync and approval-gated SMTP sender."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = db_path or DB_PATH
        init_db(self.db_path)

    def test_connection(self, config: EmailConfig) -> tuple[bool, str]:
        """Verify IMAP authentication without modifying mailbox state."""
        try:
            with imaplib.IMAP4_SSL(config.imap_host, config.imap_port) as mail:
                mail.login(config.email_address, config.app_password)
                mail.select("INBOX", readonly=True)
            return True, f"Connected to {config.imap_host} as {config.email_address}"
        except Exception as exc:
            return False, f"IMAP connection failed: {exc}"

    def sync_recruiter_emails(
        self,
        config: EmailConfig,
        days_back: int = 14,
        max_messages: int = 40,
        auto_update_tracker: bool = False,
    ) -> list[RecruiterEmailEvent]:
        """Read recent inbox messages (read-only) and store matched recruiter events in SQLite."""
        since_str = (datetime.now() - timedelta(days=days_back)).strftime("%d-%b-%Y")

        with get_connection(self.db_path) as conn:
            comp_rows = conn.execute("SELECT DISTINCT company_name FROM companies").fetchall()
            job_rows = conn.execute("SELECT DISTINCT company_name, job_uid FROM job_listings").fetchall()
            app_rows = conn.execute("SELECT company_name, job_uid FROM applications").fetchall()

        known_companies = list({r["company_name"] for r in comp_rows} | {r["company_name"] for r in job_rows})
        app_by_company = {r["company_name"].lower(): r["job_uid"] for r in app_rows}

        events: list[RecruiterEmailEvent] = []
        with imaplib.IMAP4_SSL(config.imap_host, config.imap_port) as mail:
            mail.login(config.email_address, config.app_password)
            mail.select("INBOX", readonly=True)
            status, data = mail.search(None, f'(SINCE "{since_str}")')
            if status != "OK" or not data or not data[0]:
                return events

            msg_ids = data[0].split()[-max_messages:]
            for raw_id in reversed(msg_ids):
                f_status, msg_data = mail.fetch(raw_id, "(RFC822)")
                if f_status != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                    continue
                parsed = email.message_from_bytes(msg_data[0][1])
                msg_uid = (parsed.get("Message-ID") or raw_id.decode("utf-8")).strip()
                sender = _decode_mime_header(parsed.get("From"))
                subject = _decode_mime_header(parsed.get("Subject"))
                received_at = _decode_mime_header(parsed.get("Date"))
                body = _extract_plain_body(parsed)
                snippet = re.sub(r"\s+", " ", body).strip()[:280]

                classification, matched_company = classify_recruiter_email(
                    subject=subject,
                    body=body,
                    sender=sender,
                    known_companies=known_companies,
                )
                if classification == "other" and not matched_company:
                    continue

                matched_uid = app_by_company.get(matched_company.lower()) if matched_company else None
                ev = RecruiterEmailEvent(
                    message_uid=msg_uid,
                    sender=sender,
                    subject=subject,
                    received_at=received_at,
                    company_name=matched_company,
                    classification=classification,
                    snippet=snippet,
                    matched_job_uid=matched_uid,
                )
                events.append(ev)

        self.save_email_events(events, auto_update_tracker=auto_update_tracker)
        return events

    def save_email_events(
        self,
        events: list[RecruiterEmailEvent],
        auto_update_tracker: bool = False,
    ) -> None:
        status_map = {
            "interview_invite": "interview",
            "recruiter_reply": "recruiter_response",
            "rejection": "rejected",
        }
        with get_connection(self.db_path) as conn:
            for ev in events:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO email_events (
                        message_uid, sender, subject, received_at, company_name,
                        classification, snippet, matched_job_uid
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ev.message_uid,
                        ev.sender,
                        ev.subject,
                        ev.received_at,
                        ev.company_name,
                        ev.classification,
                        ev.snippet,
                        ev.matched_job_uid,
                    ),
                )
                if auto_update_tracker and ev.matched_job_uid and ev.classification in status_map:
                    conn.execute(
                        """
                        UPDATE applications
                        SET status=?, notes=COALESCE(notes, '') || ?, updated_at=datetime('now')
                        WHERE job_uid=?
                        """,
                        (
                            status_map[ev.classification],
                            f"\n[Email Sync] {ev.classification}: {ev.subject}",
                            ev.matched_job_uid,
                        ),
                    )

    def send_approved_email(
        self,
        config: EmailConfig,
        to_email: str,
        subject: str,
        body: str,
        approved_by_user: bool = False,
    ) -> None:
        """Send an email ONLY when approved_by_user=True (Part 9 safety gate)."""
        if not approved_by_user:
            raise PermissionError(
                "Sending recruiter emails requires explicit user approval (approved_by_user=True)."
            )

        msg = EmailMessage()
        msg["From"] = config.email_address
        msg["To"] = to_email
        msg["Subject"] = subject
        msg.set_content(body)

        if config.smtp_port == 465:
            with smtplib.SMTP_SSL(config.smtp_host, config.smtp_port, timeout=20) as server:
                server.login(config.email_address, config.app_password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=20) as server:
                server.starttls()
                server.login(config.email_address, config.app_password)
                server.send_message(msg)
        logger.info("Sent user-approved email to %s (subject: %s)", to_email, subject)
