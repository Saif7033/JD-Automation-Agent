"""Agent 6: Application Preparation Agent (Playwright + Reusable Field Mapper).

Inspects ATS/company application portals, detects blockers (login walls,
CAPTCHAs, unsupported portals) without bypassing them, maps form fields to
verified candidate information, stages approved documents, and generates a
complete pre-submission preview awaiting explicit user approval.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from src.config import OUTPUT_DIR, USER_AGENT, setup_logging
from src.models import (
    ApplicationPreview,
    CandidateProfile,
    FormField,
    JobListing,
    MappedFieldValue,
    TailoredApplicationPack,
)

logger = setup_logging(__name__)

ATS_SIGNATURES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Workday", ("myworkdayjobs.com", "workday.com", "data-automation-id=\"apply")),
    ("Greenhouse", ("greenhouse.io", "grnhse", "boards.greenhouse.io")),
    ("Lever", ("lever.co", "jobs.lever.co")),
    ("SmartRecruiters", ("smartrecruiters.com",)),
    ("iCIMS", ("icims.com",)),
    ("Taleo", ("taleo.net",)),
    ("Ashby", ("ashbyhq.com", "ashby-job-posting")),
    ("Workable", ("workable.com",)),
    ("Zoho Recruit", ("zohorecruit.com",)),
    ("Oracle Cloud HCM", ("oraclecloud.com", "candidateexperience")),
    ("Internshala", ("internshala.com",)),
)

CAPTCHA_INDICATORS = (
    "g-recaptcha",
    "h-captcha",
    "cf-turnstile",
    "verify you are human",
    "i am not a robot",
    "captcha",
)

LOGIN_WALL_INDICATORS = (
    "sign in to apply",
    "login to apply",
    "continue with google",
    "student / employer login",
    "create an account to apply",
    "already have an account",
)

# Reusable semantic rules: (category, keywords, requires_approval, approval_reason)
FIELD_MAPPING_RULES: list[tuple[str, tuple[str, ...], bool, Optional[str]]] = [
    ("first_name", ("first name", "fname", "given name"), False, None),
    ("last_name", ("last name", "lname", "family name", "surname"), False, None),
    ("full_name", ("full name", "your name", "candidate name", "name"), False, None),
    ("email", ("email", "e-mail"), False, None),
    ("phone", ("phone", "mobile", "contact number", "whatsapp"), False, None),
    ("city", ("city", "current location", "location", "address"), False, None),
    ("linkedin", ("linkedin", "linkdin"), False, None),
    ("github", ("github", "git repository", "social network", "portfolio"), False, None),
    ("institution", ("college", "university", "school", "institute"), False, None),
    ("degree", ("degree", "qualification", "course", "program"), False, None),
    ("graduation_year", ("graduation", "passing year", "passout", "batch"), False, None),
    ("cgpa", ("cgpa", "gpa", "percentage", "grade"), False, None),
    ("resume_upload", ("resume", "cv", "curriculum vitae"), True, "Requires explicit approval before uploading resume to an external portal."),
    ("cover_letter", ("cover letter", "cover_letter"), False, None),
    ("salary_expectation", ("salary", "stipend", "compensation", "ctc", "pay expectation"), True, "Requires explicit approval before confirming salary/stipend expectations."),
    ("availability", ("availability", "start date", "notice period", "join", "duration"), True, "Requires user confirmation of start date and duration."),
    ("legal_declaration", ("terms", "privacy", "consent", "agree", "declaration", "certify", "authorized", "acknowledge"), True, "Requires explicit approval before agreeing to legal declarations."),
    ("sensitive_personal", ("aadhaar", "pan ", "passport", "ssn", "dob", "date of birth", "gender", "disability", "veteran", "race", "ethnicity"), True, "Sensitive/EEO personal info requires explicit user decision."),
]


def detect_ats_platform(url: str, html: str = "") -> str:
    """Identify the recruitment/ATS platform from URL and page markup."""
    combined = f"{url}\n{html[:8000]}".lower()
    for name, tokens in ATS_SIGNATURES:
        if any(tok in combined for tok in tokens):
            return name
    host = urlparse(url).netloc.lower()
    return f"Company Portal ({host})" if host else "Company Portal"


def detect_automation_blockers(html: str, fields: list[FormField], ats_platform: str) -> Optional[str]:
    """Detect CAPTCHA, login gates, or missing/unsupported forms without bypassing."""
    low = html.lower()
    if any(tok in low for tok in CAPTCHA_INDICATORS):
        return "CAPTCHA / anti-bot verification detected; automated submission is prohibited. Complete manually."

    # Check if page asks for login and has no real application fields (or password input present)
    has_password = any(f.field_type == "password" for f in fields)
    if has_password or (len(fields) == 0 and any(tok in low for tok in LOGIN_WALL_INDICATORS)):
        return f"Authentication / login wall detected on {ats_platform}; sign in manually before filling."

    if len(fields) == 0:
        return f"No standard HTML form fields detected on {ats_platform} (may require login or JS click on 'Apply')."

    return None


def inspect_form_fields_from_html(html: str) -> list[FormField]:
    """Extract form controls and associated labels from rendered HTML."""
    soup = BeautifulSoup(html, "lxml")
    label_by_for: dict[str, str] = {}
    for lbl in soup.find_all("label"):
        for_id = lbl.get("for")
        txt = lbl.get_text(" ", strip=True)
        if for_id and txt:
            label_by_for[for_id] = txt

    fields: list[FormField] = []
    seen_selectors: set[str] = set()

    for idx, el in enumerate(soup.find_all(["input", "textarea", "select"])):
        tag = el.name
        ftype = (el.get("type") or ("textarea" if tag == "textarea" else "select" if tag == "select" else "text")).lower()
        if ftype in ("hidden", "submit", "button", "reset", "image"):
            continue

        el_id = el.get("id") or ""
        el_name = el.get("name") or ""
        placeholder = el.get("placeholder") or ""
        aria = el.get("aria-label") or ""

        label = ""
        if el_id and el_id in label_by_for:
            label = label_by_for[el_id]
        elif aria:
            label = aria
        else:
            parent_lbl = el.find_parent("label")
            if parent_lbl:
                label = parent_lbl.get_text(" ", strip=True)

        if el_id:
            selector = f"#{el_id}"
        elif el_name:
            selector = f'{tag}[name="{el_name}"]'
        else:
            selector = f"{tag}:nth-of-type({idx + 1})"

        if selector in seen_selectors:
            continue
        seen_selectors.add(selector)

        options: list[str] = []
        if tag == "select":
            options = [opt.get_text(" ", strip=True) for opt in el.find_all("option") if opt.get_text(strip=True)]

        fields.append(
            FormField(
                selector=selector,
                tag=tag,
                field_type=ftype,
                name=el_name,
                label=label or placeholder or el_name,
                placeholder=placeholder,
                required=el.has_attr("required") or el.get("aria-required") == "true",
                options=options[:25],
            )
        )
    return fields


def _lookup_verified_value(
    category: str,
    profile: CandidateProfile,
    pack: TailoredApplicationPack,
    cover_letter_text: str,
    user_overrides: dict[str, str],
) -> Optional[str]:
    first, _, last = profile.name.partition(" ")
    mapping: dict[str, Optional[str]] = {
        "first_name": first,
        "last_name": last or first,
        "full_name": profile.name,
        "email": profile.email,
        "phone": profile.phone,
        "city": profile.city or "Bhopal, MP",
        "linkedin": profile.linkedin_url,
        "github": profile.github_url,
        "institution": profile.institution,
        "degree": profile.degree,
        "graduation_year": profile.graduation_date,
        "cgpa": str(profile.cgpa),
        "resume_upload": pack.resume_path,
        "cover_letter": cover_letter_text,
        "salary_expectation": user_overrides.get("expected_compensation"),
        "availability": user_overrides.get("availability"),
    }
    return mapping.get(category)


def map_fields_to_candidate(
    fields: list[FormField],
    profile: CandidateProfile,
    pack: TailoredApplicationPack,
    user_overrides: Optional[dict[str, str]] = None,
) -> tuple[list[MappedFieldValue], list[str], list[str], list[str]]:
    """Map discovered form fields to verified candidate data and collect approval gates."""
    overrides = user_overrides or {}
    cover_letter_text = ""
    cl_path = Path(pack.cover_letter_path)
    if cl_path.exists():
        cover_letter_text = cl_path.read_text(encoding="utf-8")

    mapped: list[MappedFieldValue] = []
    required_docs: list[str] = []
    missing_inputs: list[str] = list(pack.missing_user_inputs)
    approval_actions: list[str] = ["Explicit user approval required before final application submission."]

    qa_by_key = {qa.question.lower(): qa for qa in pack.question_answers}

    for f in fields:
        search_text = f"{f.label} {f.name} {f.placeholder}".lower()

        if f.field_type == "file":
            doc_kind = "Cover Letter" if "cover" in search_text else "Resume / CV"
            required_docs.append(f"{doc_kind}: {pack.resume_path if doc_kind == 'Resume / CV' else pack.cover_letter_path}")
            mapped.append(
                MappedFieldValue(
                    selector=f.selector,
                    label=f.label or doc_kind,
                    field_type=f.field_type,
                    mapped_category="resume_upload" if doc_kind == "Resume / CV" else "cover_letter_upload",
                    proposed_value=pack.resume_path if doc_kind == "Resume / CV" else pack.cover_letter_path,
                    requires_explicit_approval=True,
                    approval_reason=f"Uploading {doc_kind} to external portal requires approval.",
                )
            )
            approval_actions.append(f"Approve file upload ({doc_kind}) for field '{f.label or f.selector}'.")
            continue

        matched_rule = None
        for cat, keywords, req_approval, reason in FIELD_MAPPING_RULES:
            if any(kw in search_text for kw in keywords):
                matched_rule = (cat, req_approval, reason)
                break

        if matched_rule:
            cat, req_approval, reason = matched_rule
            val = _lookup_verified_value(cat, profile, pack, cover_letter_text, overrides)
            needs_input = val is None
            if needs_input and cat not in ("legal_declaration", "sensitive_personal"):
                missing_inputs.append(f"Field '{f.label or f.selector}' requires user input ({cat}).")
            if req_approval and reason and reason not in approval_actions:
                approval_actions.append(reason)
            mapped.append(
                MappedFieldValue(
                    selector=f.selector,
                    label=f.label or cat,
                    field_type=f.field_type,
                    mapped_category=cat,
                    proposed_value=val,
                    requires_user_input=needs_input,
                    requires_explicit_approval=req_approval,
                    approval_reason=reason,
                )
            )
            continue

        # Check Agent 5 screening question matches (e.g. "Why do you want to join", "relevant project")
        qa_answer = None
        if any(k in search_text for k in ("why", "about yourself", "more about you", "tell us", "suitable", "project", "motivation")):
            for q_text, qa_obj in qa_by_key.items():
                if ("why" in search_text and "why" in q_text) or ("project" in search_text and "project" in q_text) or (("about" in search_text or "tell us" in search_text) and "about yourself" in q_text):
                    qa_answer = qa_obj.answer
                    break
            if qa_answer is None:
                qa_answer = pack.question_answers[0].answer if pack.question_answers else None

        needs_input = qa_answer is None
        if needs_input and f.required:
            missing_inputs.append(f"Required custom question needs answer: '{f.label or f.selector}'.")

        mapped.append(
            MappedFieldValue(
                selector=f.selector,
                label=f.label or f.selector,
                field_type=f.field_type,
                mapped_category="screening_question" if qa_answer else "unmapped",
                proposed_value=qa_answer,
                requires_user_input=needs_input,
            )
        )

    # Deduplicate list items preserving order
    missing_inputs = list(dict.fromkeys(missing_inputs))
    approval_actions = list(dict.fromkeys(approval_actions))
    required_docs = list(dict.fromkeys(required_docs))
    return mapped, required_docs, missing_inputs, approval_actions


def _build_manual_checklist(
    job: JobListing,
    pack: TailoredApplicationPack,
    blocker_reason: Optional[str],
    missing_inputs: list[str],
) -> list[str]:
    checklist = [
        f"1. Open direct application URL in your browser: {job.apply_url}",
        f"2. Upload tailored resume ({pack.resume_variant}): {pack.resume_path}",
        f"3. Use tailored cover letter if requested: {pack.cover_letter_path}",
        "4. Review pre-generated screening answers and fill any missing availability/stipend inputs.",
        "5. Confirm legal declarations and submit manually, then log submission in Application Tracker.",
    ]
    if blocker_reason:
        checklist.insert(0, f"Blocker note: {blocker_reason}")
    if missing_inputs:
        checklist.append(f"Items needing your decision: {'; '.join(missing_inputs)}")
    return checklist


class ApplicationPreparationAgent:
    """Agent 6: Inspects application forms via Playwright and prepares draft previews."""

    def prepare_from_html(
        self,
        job: JobListing,
        profile: CandidateProfile,
        pack: TailoredApplicationPack,
        html: str,
        user_overrides: Optional[dict[str, str]] = None,
    ) -> ApplicationPreview:
        """Prepare an ApplicationPreview from already-fetched HTML (offline/unit-test safe)."""
        ats = detect_ats_platform(job.apply_url, html)
        fields = inspect_form_fields_from_html(html)
        blocker = detect_automation_blockers(html, fields, ats)
        mapped, req_docs, missing, approvals = map_fields_to_candidate(
            fields, profile, pack, user_overrides=user_overrides
        )
        status = "manual_required" if blocker else "ready_for_preview"
        checklist = _build_manual_checklist(job, pack, blocker, missing) if blocker else []

        return ApplicationPreview(
            job_uid=job.job_uid,
            company_name=job.company_name,
            job_title=job.job_title,
            apply_url=job.apply_url,
            ats_platform=ats,
            automation_status=status,
            blocker_reason=blocker,
            detected_fields_count=len(fields),
            mapped_fields=mapped,
            required_documents=req_docs,
            missing_user_inputs=missing,
            approval_required_actions=approvals,
            manual_checklist=checklist,
            awaiting_user_approval=True,
        )

    def prepare_live_application(
        self,
        job: JobListing,
        profile: CandidateProfile,
        pack: TailoredApplicationPack,
        fill_draft: bool = False,
        approve_upload: bool = False,
        user_overrides: Optional[dict[str, str]] = None,
        portal_profile_dir: Optional[Path] = None,
        timeout_ms: int = 20000,
    ) -> ApplicationPreview:
        """Open job.apply_url in headless Chromium, inspect form, and optionally prefill draft.

        If `portal_profile_dir` is provided (from PortalSessionManager), reuses
        the user's privately authenticated persistent browser context.
        SAFETY INVARIANT: Never clicks Submit, never bypasses CAPTCHA/login, and
        only attaches files when `approve_upload=True`.
        """
        from playwright.sync_api import sync_playwright

        preview_dir = OUTPUT_DIR / "previews"
        preview_dir.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "_", f"{job.company_name}_{job.job_title}".lower()).strip("_")[:50]
        screenshot_file = preview_dir / f"{slug}.png"

        with sync_playwright() as p:
            browser = None
            if portal_profile_dir and Path(portal_profile_dir).exists():
                context = p.chromium.launch_persistent_context(
                    user_data_dir=str(portal_profile_dir),
                    headless=True,
                    user_agent=USER_AGENT,
                )
                page = context.pages[0] if context.pages else context.new_page()
            else:
                browser = p.chromium.launch(headless=True)
                context = browser.new_context(user_agent=USER_AGENT)
                page = context.new_page()
            try:
                page.goto(job.apply_url, wait_until="domcontentloaded", timeout=timeout_ms)
                # Give SPAs (Ashby, Greenhouse, Workday) a brief moment to render form controls
                try:
                    page.wait_for_selector("input, textarea, select", timeout=5000)
                except Exception:
                    pass
                html = page.content()
                ats = detect_ats_platform(page.url, html)
                fields = inspect_form_fields_from_html(html)
                blocker = detect_automation_blockers(html, fields, ats)
                mapped, req_docs, missing, approvals = map_fields_to_candidate(
                    fields, profile, pack, user_overrides=user_overrides
                )

                status = "manual_required" if blocker else "ready_for_preview"
                if fill_draft and not blocker:
                    for item in mapped:
                        if item.requires_explicit_approval and not (item.mapped_category == "resume_upload" and approve_upload):
                            continue
                        if not item.proposed_value:
                            continue
                        try:
                            locator = page.locator(item.selector).first
                            if item.field_type == "file" and approve_upload:
                                locator.set_input_files(item.proposed_value)
                            elif item.field_type in ("text", "email", "tel", "url", "textarea", "number"):
                                locator.fill(item.proposed_value)
                        except Exception as fill_exc:
                            logger.debug("Could not prefill %s: %s", item.selector, fill_exc)
                    status = "draft_prefilled"

                page.screenshot(path=str(screenshot_file), full_page=False)
                checklist = _build_manual_checklist(job, pack, blocker, missing) if blocker else []
                return ApplicationPreview(
                    job_uid=job.job_uid,
                    company_name=job.company_name,
                    job_title=job.job_title,
                    apply_url=page.url,
                    ats_platform=ats,
                    automation_status=status,
                    blocker_reason=blocker,
                    detected_fields_count=len(fields),
                    mapped_fields=mapped,
                    required_documents=req_docs,
                    missing_user_inputs=missing,
                    approval_required_actions=approvals,
                    manual_checklist=checklist,
                    screenshot_path=str(screenshot_file),
                    awaiting_user_approval=True,
                )
            finally:
                context.close()
                if browser is not None:
                    browser.close()
