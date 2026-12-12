"""Private Website & Job Portal Session Manager (Playwright Persistent Contexts).

Allows the user to interactively sign in to Unstop, LinkedIn, Naukri.com,
Internshala, or any custom website in their own local browser window without
the platform ever asking for, reading, or storing passwords or OTPs.
"""

from __future__ import annotations

import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from pydantic import BaseModel

from src.agents.job_discovery import JobDiscoveryAgent, TARGET_ROLE_KEYWORDS
from src.config import DB_PATH, OUTPUT_DIR, USER_AGENT, setup_logging
from src.models import JobListing, VerificationStatus
from src.storage.database import get_connection, init_db

logger = setup_logging(__name__)

PRESET_PORTALS: dict[str, dict[str, str]] = {
    "unstop": {
        "display_name": "Unstop",
        "login_url": "https://unstop.com/auth/login",
        "jobs_url": "https://unstop.com/internships",
    },
    "linkedin": {
        "display_name": "LinkedIn",
        "login_url": "https://www.linkedin.com/login",
        "jobs_url": "https://www.linkedin.com/jobs/",
    },
    "naukri": {
        "display_name": "Naukri.com",
        "login_url": "https://www.naukri.com/nlogin/login",
        "jobs_url": "https://www.naukri.com/data-science-jobs",
    },
    "internshala": {
        "display_name": "Internshala",
        "login_url": "https://internshala.com/login/user",
        "jobs_url": "https://internshala.com/internships/",
    },
    "indeed": {
        "display_name": "Indeed India",
        "login_url": "https://secure.indeed.com/auth",
        "jobs_url": "https://in.indeed.com/",
    },
    "wellfound": {
        "display_name": "Wellfound",
        "login_url": "https://wellfound.com/login",
        "jobs_url": "https://wellfound.com/jobs",
    },
    "foundit": {
        "display_name": "Foundit",
        "login_url": "https://www.foundit.in/rio/login",
        "jobs_url": "https://www.foundit.in/",
    },
}


class PortalConnectionInfo(BaseModel):
    portal_key: str
    display_name: str
    login_url: str
    jobs_url: Optional[str] = None
    profile_dir: str
    status: str
    last_used_at: Optional[str] = None


def _slugify_portal(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_") or "custom_portal"


def _ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


class PortalSessionManager:
    """Manages private local browser session profiles for any website or job board."""

    def __init__(
        self,
        db_path: Optional[Path] = None,
        profiles_root: Optional[Path] = None,
    ) -> None:
        self.db_path = db_path or DB_PATH
        self.profiles_root = profiles_root or (OUTPUT_DIR / "browser_profiles")
        _ensure_private_dir(self.profiles_root)
        init_db(self.db_path)
        self._seed_presets()

    def _seed_presets(self) -> None:
        with get_connection(self.db_path) as conn:
            for key, meta in PRESET_PORTALS.items():
                pdir = self.profiles_root / key
                conn.execute(
                    """
                    INSERT OR IGNORE INTO connected_portals (
                        portal_key, display_name, login_url, jobs_url, profile_dir, status
                    ) VALUES (?, ?, ?, ?, ?, 'not_connected')
                    """,
                    (key, meta["display_name"], meta["login_url"], meta["jobs_url"], str(pdir)),
                )

    def register_custom_portal(
        self,
        display_name: str,
        login_url: str,
        jobs_url: Optional[str] = None,
    ) -> PortalConnectionInfo:
        """Register any custom website (e.g., company portal or niche board) for private login."""
        key = _slugify_portal(display_name)
        pdir = self.profiles_root / key
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO connected_portals (
                    portal_key, display_name, login_url, jobs_url, profile_dir, status, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'not_connected', datetime('now'))
                ON CONFLICT(portal_key) DO UPDATE SET
                    display_name=excluded.display_name,
                    login_url=excluded.login_url,
                    jobs_url=COALESCE(excluded.jobs_url, connected_portals.jobs_url),
                    updated_at=datetime('now')
                """,
                (key, display_name.strip(), login_url.strip(), (jobs_url or "").strip() or None, str(pdir)),
            )
        return self.get_portal(key)  # type: ignore[return-value]

    def get_portal(self, portal_key: str) -> Optional[PortalConnectionInfo]:
        key = _slugify_portal(portal_key)
        with get_connection(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM connected_portals WHERE portal_key=?",
                (key,),
            ).fetchone()
        if not row:
            return None
        return PortalConnectionInfo(
            portal_key=row["portal_key"],
            display_name=row["display_name"],
            login_url=row["login_url"],
            jobs_url=row["jobs_url"],
            profile_dir=row["profile_dir"],
            status=row["status"],
            last_used_at=row["last_used_at"],
        )

    def list_portals(self) -> list[PortalConnectionInfo]:
        with get_connection(self.db_path) as conn:
            rows = conn.execute("SELECT * FROM connected_portals ORDER BY display_name").fetchall()
        return [
            PortalConnectionInfo(
                portal_key=r["portal_key"],
                display_name=r["display_name"],
                login_url=r["login_url"],
                jobs_url=r["jobs_url"],
                profile_dir=r["profile_dir"],
                status=r["status"],
                last_used_at=r["last_used_at"],
            )
            for r in rows
        ]

    def infer_portal_for_url(self, url: str) -> Optional[str]:
        """Match a target URL to a connected portal profile if available."""
        host = urlparse(url).netloc.lower()
        for portal in self.list_portals():
            if portal.status != "connected":
                continue
            login_host = urlparse(portal.login_url).netloc.lower()
            jobs_host = urlparse(portal.jobs_url or "").netloc.lower()
            if (login_host and (host in login_host or login_host in host)) or (
                jobs_host and (host in jobs_host or jobs_host in host)
            ):
                if Path(portal.profile_dir).exists():
                    return portal.portal_key
        return None

    def mark_portal_status(self, portal_key: str, status: str) -> None:
        key = _slugify_portal(portal_key)
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                UPDATE connected_portals
                SET status=?, last_used_at=datetime('now'), updated_at=datetime('now')
                WHERE portal_key=?
                """,
                (status, key),
            )

    def disconnect_portal(self, portal_key: str) -> None:
        """Delete local browser session directory and mark portal disconnected."""
        portal = self.get_portal(portal_key)
        if not portal:
            return
        pdir = Path(portal.profile_dir)
        if pdir.exists():
            shutil.rmtree(pdir, ignore_errors=True)
        self.mark_portal_status(portal.portal_key, "not_connected")
        logger.info("Disconnected and cleared local session profile for %s", portal.display_name)

    def launch_interactive_login(
        self,
        portal_key: str,
        timeout_seconds: int = 300,
    ) -> PortalConnectionInfo:
        """Open a visible local Chromium browser so the user logs in privately.

        SECURITY INVARIANT: Passwords, OTPs, and CAPTCHAs are handled solely by
        the user directly inside the browser window. Nothing sensitive is logged
        or stored in SQLite. Close the browser window when login is complete.
        """
        from playwright.sync_api import sync_playwright
        import sys

        if sys.platform.startswith("linux") and not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
            raise RuntimeError(
                "Interactive browser login requires a desktop display and cannot open on a headless cloud server. "
                "Run `.venv/bin/python main.py connect <portal>` locally on your computer."
            )

        portal = self.get_portal(portal_key)
        if not portal:
            raise ValueError(f"Unknown portal: {portal_key}")

        pdir = Path(portal.profile_dir)
        _ensure_private_dir(pdir)

        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(pdir),
                headless=False,
                user_agent=USER_AGENT,
            )
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(portal.login_url, wait_until="domcontentloaded", timeout=30000)
            logger.info(
                "Opened interactive login window for %s. Waiting for user to sign in and close browser.",
                portal.display_name,
            )
            # Wait until user closes the browser/page or timeout elapses
            try:
                page.wait_for_event("close", timeout=timeout_seconds * 1000)
            except Exception:
                pass
            finally:
                try:
                    context.close()
                except Exception:
                    pass

        self.mark_portal_status(portal.portal_key, "connected")
        return self.get_portal(portal.portal_key)  # type: ignore[return-value]

    def discover_jobs_from_connected_portal(
        self,
        portal_key: str,
        search_url: Optional[str] = None,
        max_jobs: int = 10,
    ) -> list[JobListing]:
        """Use the user's private persistent browser context to inspect a logged-in job board."""
        from playwright.sync_api import sync_playwright
        import sys

        if sys.platform.startswith("linux") and not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
            raise RuntimeError(
                "Interactive browser login requires a desktop display and cannot open on a headless cloud server. "
                "Run `.venv/bin/python main.py connect <portal>` locally on your computer."
            )

        portal = self.get_portal(portal_key)
        if not portal:
            raise ValueError(f"Unknown portal: {portal_key}")
        pdir = Path(portal.profile_dir)
        if not pdir.exists():
            raise RuntimeError(
                f"Portal '{portal.display_name}' is not connected yet. Run interactive login first."
            )

        target_url = search_url or portal.jobs_url or portal.login_url
        discovery = JobDiscoveryAgent()
        discovered: list[JobListing] = []

        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(pdir),
                headless=True,
                user_agent=USER_AGENT,
            )
            page = context.new_page()
            try:
                page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
                page.wait_for_timeout(2000)
                html = page.content()
                soup = BeautifulSoup(html, "lxml")

                # Collect job/internship links matching target role keywords
                candidate_urls: list[str] = []
                seen: set[str] = set()
                for anchor in soup.find_all("a", href=True):
                    txt = anchor.get_text(" ", strip=True).lower()
                    href = urljoin(page.url, anchor["href"])
                    if not href.startswith("http") or href in seen:
                        continue
                    if any(kw in txt or kw in href.lower() for kw in TARGET_ROLE_KEYWORDS) and any(
                        seg in href.lower() for seg in ("/job", "/internship", "/opportunity", "/detail", "/view")
                    ):
                        seen.add(href)
                        candidate_urls.append(href)
                    if len(candidate_urls) >= max_jobs:
                        break

                for job_url in candidate_urls:
                    try:
                        page.goto(job_url, wait_until="domcontentloaded", timeout=20000)
                        page.wait_for_timeout(1200)
                        job_html = page.content()
                        listing = discovery.parse_job_html(
                            html=job_html,
                            url=page.url,
                            http_status=200,
                        )
                        listing.source = portal.display_name
                        discovered.append(listing)
                    except Exception as exc:
                        logger.warning("Failed inspecting %s via %s: %s", job_url, portal.display_name, exc)
            finally:
                context.close()

        self.mark_portal_status(portal.portal_key, "connected")
        return discovered
