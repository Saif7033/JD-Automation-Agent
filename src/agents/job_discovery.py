"""Agent 2: Job Discovery Agent.

Fetches job postings and career pages with rate limiting, retries, and
portal-aware HTML/JSON-LD parsing, delegating JD analysis to Agent 3 and
verification/deduplication to Agent 8.
"""

from __future__ import annotations

import json
import re
import time
from datetime import date
from typing import Optional
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from src.agents.jd_intelligence import (
    analyze_undergrad_eligibility,
    classify_role_category,
    compute_days_ago,
    detect_work_mode,
    extract_experience_requirement,
    extract_qualifications,
    extract_skills_from_text,
    html_to_clean_text,
)
from src.agents.quality_verifier import deduplicate_jobs, make_job_uid, verify_job_listing
from src.config import HTTP_TIMEOUT, RATE_LIMIT_SECONDS, USER_AGENT, setup_logging
from src.models import CompanyRecord, JobListing, LinkCategory, VerificationStatus

logger = setup_logging(__name__)

TARGET_ROLE_KEYWORDS = (
    "data analyst",
    "data science",
    "data scientist",
    "machine learning",
    "ai ",
    "artificial intelligence",
    "generative ai",
    "gen ai",
    "nlp",
    "mlops",
    "python",
    "analytics",
    "intern",
)


def _extract_jobposting_jsonld(soup: BeautifulSoup) -> Optional[dict]:
    """Return the first Schema.org JobPosting dictionary found in JSON-LD tags."""
    for script in soup.find_all("script", type="application/ld+json"):
        raw = script.string or script.get_text() or ""
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        candidates = data if isinstance(data, list) else [data]
        for item in candidates:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                return item
    return None


def _extract_location_from_jsonld(job_ld: dict) -> str:
    loc = job_ld.get("jobLocation")
    if isinstance(loc, list) and loc:
        loc = loc[0]
    if isinstance(loc, dict):
        addr = loc.get("address")
        if isinstance(addr, dict):
            parts = [
                addr.get("addressLocality"),
                addr.get("addressRegion"),
                addr.get("addressCountry"),
            ]
            cleaned = [str(p).strip() for p in parts if p]
            if cleaned:
                return ", ".join(dict.fromkeys(cleaned))
    return ""


def _extract_salary_from_jsonld(job_ld: dict) -> str:
    salary = job_ld.get("baseSalary")
    if not isinstance(salary, dict):
        return ""
    currency = salary.get("currency", "")
    val = salary.get("value")
    if isinstance(val, dict):
        min_v = val.get("minValue")
        max_v = val.get("maxValue")
        unit = val.get("unitText", "")
        if min_v is not None and max_v is not None:
            return f"{currency} {min_v}-{max_v} /{unit}".strip()
        if val.get("value") is not None:
            return f"{currency} {val.get('value')} /{unit}".strip()
    return ""


class JobDiscoveryAgent:
    """Agent 2: Fetches, parses, enriches, and verifies job postings."""

    def __init__(
        self,
        timeout: int = HTTP_TIMEOUT,
        rate_limit_seconds: float = RATE_LIMIT_SECONDS,
        max_retries: int = 2,
    ) -> None:
        self.timeout = timeout
        self.rate_limit_seconds = rate_limit_seconds
        self.max_retries = max_retries
        self._last_request_by_host: dict[str, float] = {}
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"})

    def _respect_rate_limit(self, url: str) -> None:
        host = urlparse(url).netloc.lower()
        last_ts = self._last_request_by_host.get(host)
        if last_ts is not None:
            elapsed = time.monotonic() - last_ts
            if elapsed < self.rate_limit_seconds:
                time.sleep(self.rate_limit_seconds - elapsed)
        self._last_request_by_host[host] = time.monotonic()

    def fetch_url(self, url: str) -> tuple[Optional[int], str, str]:
        """Fetch URL with polite per-host rate limiting and retry handling."""
        for attempt in range(self.max_retries + 1):
            try:
                self._respect_rate_limit(url)
                resp = self.session.get(url, timeout=self.timeout, allow_redirects=True)
                return resp.status_code, str(resp.url), resp.text
            except requests.RequestException as exc:
                logger.warning("Fetch attempt %d failed for %s: %s", attempt + 1, url, exc)
                if attempt < self.max_retries:
                    time.sleep(0.8 * (attempt + 1))
        return None, url, ""

    def parse_job_html(
        self,
        html: str,
        url: str,
        http_status: Optional[int],
        seed: Optional[CompanyRecord] = None,
        reference_date: Optional[date] = None,
    ) -> JobListing:
        """Parse fetched HTML into a verified JobListing using JSON-LD + portal adapters."""
        soup = BeautifulSoup(html, "lxml") if html else BeautifulSoup("", "lxml")
        raw_page_text = soup.get_text("\n", strip=True)
        job_ld = _extract_jobposting_jsonld(soup) or {}

        host = urlparse(url).netloc.lower()

        # Core fields with JSON-LD -> seed fallback
        company_name = (
            (job_ld.get("hiringOrganization") or {}).get("name")
            if isinstance(job_ld.get("hiringOrganization"), dict)
            else None
        ) or (seed.company_name if seed else "Unknown Company")

        job_title = (
            job_ld.get("title")
            or (seed.role_title if seed and seed.role_title else None)
            or (soup.title.get_text(strip=True) if soup.title else "Unknown Role")
        )

        jd_html = job_ld.get("description") or ""
        jd_text = html_to_clean_text(jd_html)

        who_can_apply = ""
        explicit_skills: list[str] = []
        apply_url = url
        posted_raw = job_ld.get("datePosted") or (seed.posted_date_raw if seed else None)
        deadline = job_ld.get("validThrough")
        salary = _extract_salary_from_jsonld(job_ld) or (seed.stipend_or_salary if seed and seed.stipend_or_salary else "Not disclosed")
        employment_type = str(job_ld.get("employmentType") or (seed.job_type if seed else "") or "Unknown")
        location = _extract_location_from_jsonld(job_ld) or (seed.location if seed and seed.location else "Unknown")
        external_job_id: Optional[str] = None

        if isinstance(job_ld.get("identifier"), dict):
            external_job_id = str(job_ld["identifier"].get("value") or "") or None

        if isinstance(job_ld.get("skills"), str):
            explicit_skills.extend([s.strip() for s in job_ld["skills"].split(",") if s.strip()])
        elif isinstance(job_ld.get("skills"), list):
            explicit_skills.extend([str(s).strip() for s in job_ld["skills"] if str(s).strip()])

        # Portal-specific enrichment: Internshala
        if "internshala.com" in host:
            who_el = soup.select_one(".who_can_apply")
            if who_el:
                who_can_apply = who_el.get_text(" ", strip=True)
            skills_el = soup.select(".round_tabs_container .round_tabs")
            if skills_el:
                explicit_skills.extend([el.get_text(" ", strip=True) for el in skills_el if el.get_text(strip=True)])
            detail_el = soup.select_one(".detail_view")
            if detail_el:
                detail_txt = detail_el.get_text(" ", strip=True)
                apply_by = re.search(r"APPLY BY\s+([0-9]{1,2}\s+[A-Za-z]+'\s*\d{2})", detail_txt)
                if apply_by and not deadline:
                    deadline = apply_by.group(1).replace("' ", " '")
                posted_ago = re.search(r"Posted\s+(\d+\s+days?\s+ago|today)", detail_txt, re.IGNORECASE)
                if posted_ago and not posted_raw:
                    posted_raw = posted_ago.group(1)
            if not jd_text:
                det = soup.select_one(".internship_details")
                if det:
                    jd_text = det.get_text("\n", strip=True)

        # Portal-specific enrichment: Ashby
        elif "ashbyhq.com" in host:
            if not url.rstrip("/").endswith("/application"):
                apply_url = f"{url.rstrip('/')}/application"

        # Portal-specific enrichment: CareersAt.Tech
        elif "careersat.tech" in host:
            for anchor in soup.find_all("a", href=True):
                anchor_txt = anchor.get_text(" ", strip=True).lower()
                href = anchor["href"]
                if "apply now" in anchor_txt and href.startswith("http"):
                    apply_url = href
                    break

        full_analysis_text = f"{jd_text}\n{who_can_apply}".strip()
        mandatory_skills, preferred_skills, all_skills = extract_skills_from_text(
            full_analysis_text,
            explicit_skills=explicit_skills,
        )
        mandatory_quals, preferred_quals = extract_qualifications(full_analysis_text)
        work_mode = (
            seed.work_mode
            if seed and seed.work_mode and seed.work_mode != "Unknown"
            else detect_work_mode(f"{url} {raw_page_text[:1500]} {full_analysis_text}", job_ld.get("jobLocationType"))
        )
        experience = (
            seed.experience_stated
            if seed and seed.experience_stated and seed.experience_stated != "None stated"
            else extract_experience_requirement(f"{raw_page_text[:1500]} {full_analysis_text}")
        )
        accepts_undergrad, eligibility_notes, batches = analyze_undergrad_eligibility(
            job_title=job_title,
            jd_text=jd_text,
            who_can_apply=who_can_apply,
            employment_type=employment_type,
        )
        category = classify_role_category(job_title, jd_text)
        days_ago = compute_days_ago(posted_raw, reference_date=reference_date)

        uid = make_job_uid(
            company_name=company_name,
            job_title=job_title,
            apply_url=apply_url,
            location=location,
            external_job_id=external_job_id,
        )

        listing = JobListing(
            job_uid=uid,
            company_name=company_name,
            job_title=job_title,
            category=category,
            location=location,
            experience=experience,
            employment_type=employment_type,
            work_mode=work_mode,
            posted_date=posted_raw,
            posted_days_ago=days_ago,
            application_deadline=deadline,
            salary=salary,
            mandatory_skills=mandatory_skills,
            preferred_skills=preferred_skills,
            all_skills=all_skills,
            mandatory_qualifications=mandatory_quals,
            preferred_qualifications=preferred_quals,
            accepts_undergrad=accepts_undergrad,
            eligibility_notes=eligibility_notes,
            graduation_batches=batches,
            jd_url=url,
            apply_url=apply_url,
            source=(seed.source_name if seed and seed.source_name else host),
            ats_platform=(seed.ats_platform if seed else None),
            external_job_id=external_job_id,
            http_status=http_status,
            jd_text=full_analysis_text[:8000],
        )
        return verify_job_listing(
            listing=listing,
            raw_page_text=raw_page_text,
            http_status=http_status,
            reference_date=reference_date,
        )

    def discover_from_company_records(
        self,
        records: list[CompanyRecord],
        limit: Optional[int] = None,
        reference_date: Optional[date] = None,
    ) -> list[JobListing]:
        """Visit company/job URLs, inspect JDs, verify active status, and deduplicate."""
        targets = records[:limit] if limit else records
        discovered: list[JobListing] = []

        for rec in targets:
            if not rec.is_valid_url:
                continue
            status, final_url, html = self.fetch_url(rec.normalized_url)

            # If this is a generic company career page (not a single job posting), extract matching job links
            soup = BeautifulSoup(html, "lxml") if html else None
            has_job_ld = bool(soup and _extract_jobposting_jsonld(soup))
            if (
                rec.link_category in (LinkCategory.OFFICIAL_CAREER_PAGE, LinkCategory.COMPANY_WEBSITE)
                and not has_job_ld
                and status == 200
                and soup is not None
            ):
                child_urls = self._discover_links_on_career_page(soup, final_url)
                if child_urls:
                    for child_url in child_urls[:5]:
                        c_status, c_final, c_html = self.fetch_url(child_url)
                        discovered.append(
                            self.parse_job_html(
                                html=c_html,
                                url=c_final,
                                http_status=c_status,
                                seed=rec,
                                reference_date=reference_date,
                            )
                        )
                    continue

            listing = self.parse_job_html(
                html=html,
                url=final_url,
                http_status=status,
                seed=rec,
                reference_date=reference_date,
            )
            discovered.append(listing)

        return deduplicate_jobs(discovered)

    def _discover_links_on_career_page(self, soup: BeautifulSoup, base_url: str) -> list[str]:
        """Find candidate job links on a company's career landing page matching target roles."""
        links: list[str] = []
        seen: set[str] = set()
        for a in soup.find_all("a", href=True):
            txt = a.get_text(" ", strip=True).lower()
            href = urljoin(base_url, a["href"])
            if not href.startswith("http") or href in seen:
                continue
            if any(kw in txt for kw in TARGET_ROLE_KEYWORDS):
                seen.add(href)
                links.append(href)
        return links
