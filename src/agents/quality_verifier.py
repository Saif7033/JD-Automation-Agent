"""Agent 8: Quality & Verification Agent.

Validates active job status, checks expired/closed signals, flags suspicious
or fee-charging listings, and deduplicates vacancies across portals.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, datetime
from typing import Iterable, Optional

from src.models import JobListing, VerificationStatus

CLOSED_OR_EXPIRED_PATTERNS = (
    r"\bpage\s+not\s+found\b",
    r"\b404\b",
    r"\bno\s+longer\s+accepting\s+applications\b",
    r"\bthis\s+(?:job|internship|position|listing)\s+(?:has\s+)?(?:expired|closed|been\s+filled)\b",
    r"\bapplication\s+(?:window\s+)?closed\b",
    r"\bjob\s+not\s+found\b",
    r"\bposting\s+has\s+expired\b",
)

SUSPICIOUS_PATTERNS = (
    r"\bregistration\s+fee\b",
    r"\bsecurity\s+deposit\b",
    r"\btraining\s+fee\b",
    r"\bpay\s+to\s+apply\b",
    r"\bwhatsapp\s+only.*fee\b",
)

BLOCKED_OR_GATED_PATTERNS = (
    r"just a moment\.\.\.",
    r"cf-browser-verification",
    r"enable cookies and reload",
    r"verify you are human",
    r"captcha",
)


def make_job_uid(
    company_name: str,
    job_title: str,
    apply_url: str,
    location: str = "",
    external_job_id: Optional[str] = None,
) -> str:
    """Create a deterministic unique identifier for job deduplication."""
    base = "|".join(
        [
            re.sub(r"\s+", " ", company_name.strip().lower()),
            re.sub(r"\s+", " ", job_title.strip().lower()),
            (external_job_id or "").strip().lower(),
            apply_url.strip().lower().rstrip("/"),
            re.sub(r"\s+", " ", location.strip().lower()),
        ]
    )
    return hashlib.sha256(base.encode("utf-8")).hexdigest()[:16]


def _parse_deadline(deadline_str: Optional[str]) -> Optional[date]:
    if not deadline_str:
        return None
    cleaned = deadline_str.strip().replace("'", " 20")
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(cleaned[:19], fmt).date()
        except ValueError:
            continue
    return None


def verify_job_listing(
    listing: JobListing,
    raw_page_text: str,
    http_status: Optional[int],
    reference_date: Optional[date] = None,
) -> JobListing:
    """Evaluate active status, expiration, anti-bot gating, and suspicious flags."""
    ref_date = reference_date or date.today()
    notes: list[str] = []

    if http_status is None:
        listing.verification_status = VerificationStatus.UNREACHABLE
        listing.verification_notes = "Network error or timeout while fetching URL."
        return listing

    if http_status in (404, 410):
        listing.verification_status = VerificationStatus.EXPIRED_OR_CLOSED
        listing.verification_notes = f"HTTP {http_status} returned by target server."
        return listing

    if http_status in (401, 403, 429):
        listing.verification_status = VerificationStatus.BLOCKED_OR_GATED
        listing.verification_notes = f"HTTP {http_status} (access gated or rate-limited); manual check required."
        return listing

    low_page = raw_page_text.lower()
    if any(re.search(pat, low_page) for pat in BLOCKED_OR_GATED_PATTERNS) and len(listing.jd_text) < 120:
        listing.verification_status = VerificationStatus.BLOCKED_OR_GATED
        listing.verification_notes = "Anti-bot / JavaScript challenge detected; manual review required."
        return listing

    for pat in CLOSED_OR_EXPIRED_PATTERNS:
        if re.search(pat, low_page):
            listing.verification_status = VerificationStatus.EXPIRED_OR_CLOSED
            listing.verification_notes = f"Closed/expired indicator matched ({pat})."
            return listing

    deadline_dt = _parse_deadline(listing.application_deadline)
    if deadline_dt and deadline_dt < ref_date:
        listing.verification_status = VerificationStatus.EXPIRED_OR_CLOSED
        listing.verification_notes = f"Application deadline ({deadline_dt.isoformat()}) has passed."
        return listing

    for pat in SUSPICIOUS_PATTERNS:
        m = re.search(pat, low_page)
        if m:
            prefix = low_page[max(0, m.start() - 25) : m.start()]
            if any(neg in prefix for neg in ("never", "do not", "don't", "no ")):
                continue
            notes.append(f"WARNING: Potential fee/suspicious wording matched ({pat}).")

    if len(listing.jd_text.strip()) < 80:
        listing.verification_status = VerificationStatus.UNCERTAIN_NEEDS_CHECK
        notes.append("Job description text too short or JS-rendered; confirm manually.")
    else:
        listing.verification_status = VerificationStatus.VERIFIED_ACTIVE
        notes.append("Active listing verified via HTTP 200 and full JD extraction.")

    if listing.accepts_undergrad is False:
        notes.append(f"Eligibility warning: {listing.eligibility_notes}")

    listing.verification_notes = " ".join(notes)
    return listing


def deduplicate_jobs(jobs: Iterable[JobListing]) -> list[JobListing]:
    """Deduplicate jobs by (company, title, job_id/url, location)."""
    seen_keys: set[tuple[str, ...]] = set()
    unique: list[JobListing] = []
    for job in jobs:
        comp = re.sub(r"[^a-z0-9]+", "", job.company_name.lower())
        title = re.sub(r"[^a-z0-9]+", "", job.job_title.lower())
        loc = re.sub(r"[^a-z0-9]+", "", job.location.lower())
        url_key = job.apply_url.lower().rstrip("/")
        id_key = (job.external_job_id or "").lower()

        sig_url = ("url", url_key)
        sig_composite = ("comp", comp, title, loc, id_key)

        if sig_url in seen_keys or sig_composite in seen_keys:
            continue
        seen_keys.add(sig_url)
        seen_keys.add(sig_composite)
        unique.append(job)
    return unique
