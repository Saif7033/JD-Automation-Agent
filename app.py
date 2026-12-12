"""Part 7: Streamlit Dashboard for the AI Job Discovery & Application Assistant."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from src.agents.application_preparer import ApplicationPreparationAgent
from src.agents.application_tracker import ApplicationTrackingAgent, VALID_APPLICATION_STATUSES
from src.agents.pdf_company_extractor import find_input_pdfs
from src.agents.resume_cover_letter import ResumeCoverLetterAgent
from src.agents.resume_matcher import ResumeMatchingAgent
from src.candidate.profile import load_preferences, load_verified_profile
from src.config import DB_PATH, INPUT_DIR, OUTPUT_DIR
from src.integrations.email_connector import EMAIL_PROVIDERS, EmailConfig, EmailConnector
from src.integrations.portal_sessions import PortalSessionManager
from src.models import JobListing, VerificationStatus
from src.reports.exporter import export_all_reports
from src.storage.database import get_connection, init_db
from src.workflows.pipeline import run_discovery_pipeline

st.set_page_config(
    page_title="AI Job Discovery & Application Assistant",
    page_icon="💼",
    layout="wide",
    initial_sidebar_state="expanded",
)

NAV_PAGES = [
    "Dashboard",
    "Company Database",
    "Discover Jobs",
    "Best Matches",
    "Job Details",
    "Resume Tailoring",
    "Cover Letter Generator",
    "Application Assistant",
    "Application Tracker",
    "Private Connections",
    "Interview Preparation",
    "Settings",
]

CUSTOM_CSS = """
<style>
.block-container {
    padding-top: 1.4rem;
    padding-bottom: 2rem;
}
.hero-banner {
    background: linear-gradient(135deg, #0f172a 0%, #1e3a5f 55%, #0f766e 100%);
    color: #f8fafc;
    padding: 1.35rem 1.6rem;
    border-radius: 14px;
    margin-bottom: 1.1rem;
    border: 1px solid rgba(255, 255, 255, 0.12);
}
.hero-banner h1 {
    margin: 0 0 0.25rem 0;
    font-size: 1.65rem;
    font-weight: 700;
    color: #ffffff;
}
.hero-banner p {
    margin: 0;
    font-size: 0.94rem;
    color: #cbd5e1;
}
.kpi-value {
    font-size: 2rem;
    font-weight: 700;
    line-height: 1.15;
    margin: 0.2rem 0 0.1rem 0;
}
.kpi-label {
    font-size: 0.84rem;
    font-weight: 600;
    opacity: 0.8;
}
.kpi-sub {
    font-size: 0.76rem;
    opacity: 0.65;
    margin-bottom: 0.55rem;
}
.badge {
    display: inline-block;
    padding: 0.18rem 0.55rem;
    border-radius: 999px;
    font-size: 0.76rem;
    font-weight: 600;
}
.badge-green { background: #dcfce7; color: #166534; }
.badge-amber { background: #fef3c7; color: #92400e; }
.badge-red { background: #fee2e2; color: #991b1b; }
.badge-blue { background: #dbeafe; color: #1e40af; }
</style>
"""


def _navigate_to(page_name: str, filters: dict | None = None) -> None:
    """Callback for clickable KPI cards and buttons to switch pages cleanly."""
    st.session_state["nav_page"] = page_name
    st.session_state["nav_filter"] = filters or {}


def _load_jobs_df(active_only: bool = False) -> pd.DataFrame:
    with get_connection() as conn:
        query = "SELECT * FROM job_listings"
        if active_only:
            query += " WHERE verification_status='verified_active'"
        query += " ORDER BY COALESCE(match_score, 0) DESC, COALESCE(posted_days_ago, 999) ASC"
        rows = conn.execute(query).fetchall()
    return pd.DataFrame([dict(r) for r in rows])


def _row_to_job_listing(row: dict) -> JobListing:
    with get_connection() as conn:
        skill_rows = conn.execute(
            "SELECT skill_name, requirement_type FROM job_skills WHERE job_uid=?",
            (row["job_uid"],),
        ).fetchall()
    mand = [r["skill_name"] for r in skill_rows if r["requirement_type"] == "mandatory"]
    pref = [r["skill_name"] for r in skill_rows if r["requirement_type"] == "preferred"]
    return JobListing(
        job_uid=row["job_uid"],
        company_name=row["company_name"],
        job_title=row["job_title"],
        category=row["category"],
        location=row["location"] or "Unknown",
        experience=row["experience"] or "None stated",
        employment_type=row["employment_type"] or "Unknown",
        work_mode=row["work_mode"] or "Unknown",
        posted_date=row["posted_date"],
        posted_days_ago=row["posted_days_ago"],
        application_deadline=row["application_deadline"],
        salary=row["salary"] or "Not disclosed",
        mandatory_skills=mand,
        preferred_skills=pref,
        all_skills=mand + pref,
        accepts_undergrad=None if row["accepts_undergrad"] is None else bool(row["accepts_undergrad"]),
        eligibility_notes=row["eligibility_notes"],
        jd_url=row["jd_url"],
        apply_url=row["apply_url"],
        source=row["source"] or "Unknown",
        ats_platform=row["ats_platform"],
        external_job_id=row["external_job_id"],
        verification_status=VerificationStatus(row["verification_status"]),
        verification_notes=row["verification_notes"],
        jd_text=row["jd_text"] or "",
        last_checked=row["last_checked"],
    )


def _select_job_widget(df: pd.DataFrame, key_prefix: str) -> dict | None:
    if df.empty:
        st.info("No jobs in the database yet. Go to **Discover Jobs** to run extraction and discovery.")
        return None
    labels = {
        f"{r['company_name']} — {r['job_title']} ({r['match_score'] or 0:.1f}%) [{r['verification_status']}]": r
        for _, r in df.iterrows()
    }
    default_idx = 0
    selected_uid = st.session_state.get("selected_job_uid")
    if selected_uid:
        for idx, (_, row) in enumerate(labels.items()):
            if row["job_uid"] == selected_uid:
                default_idx = idx
                break
    choice = st.selectbox("Select a job", list(labels.keys()), index=default_idx, key=f"{key_prefix}_job_select")
    return dict(labels[choice])


def _open_job_in(page_name: str, job_uid: str) -> None:
    st.session_state["selected_job_uid"] = job_uid
    st.session_state["nav_page"] = page_name


def _render_kpi_card(
    col,
    icon: str,
    label: str,
    value: int,
    subtitle: str,
    target_page: str,
    filters: dict | None = None,
    key: str = "",
) -> None:
    with col:
        with st.container(border=True):
            st.markdown(
                f"""
                <div class="kpi-label">{icon} {label}</div>
                <div class="kpi-value">{value}</div>
                <div class="kpi-sub">{subtitle}</div>
                """,
                unsafe_allow_html=True,
            )
            st.button(
                f"Open {target_page} →",
                key=key,
                use_container_width=True,
                on_click=_navigate_to,
                args=(target_page, filters or {}),
            )


def _render_dashboard_direct_apply(tracker: ApplicationTrackingAgent, jobs_df: pd.DataFrame) -> None:
    st.subheader("Direct Apply Hub (Approval-Gated — No Uncontrolled Auto-Apply)")
    st.caption(
        "Select any verified opportunity below to open its direct application link, prepare a tailored resume "
        "& cover letter, inspect/prefill supported form fields, and review before you submit manually."
    )

    if jobs_df.empty or "verification_status" not in jobs_df.columns:
        st.info("No verified active jobs yet. Go to **Discover Jobs** to upload a PDF and run discovery.")
        return

    active_df = jobs_df[jobs_df["verification_status"] == "verified_active"].copy()
    if active_df.empty:
        st.info("No verified active jobs yet. Run discovery from **Discover Jobs**.")
        return

    f1, f2, f3 = st.columns([2, 1, 1])
    search_q = f1.text_input("Filter Direct Apply queue by company, role, or location", key="dash_apply_q")
    mode_sel = f2.selectbox("Work Mode", ["All", "Remote", "Hybrid", "On-site"], key="dash_apply_mode")
    rec_sel = f3.selectbox("Recommendation", ["APPLY & CAUTION", "APPLY only", "All"], key="dash_apply_rec")

    view = active_df.copy()
    if search_q:
        mask = (
            view["company_name"].str.contains(search_q, case=False, na=False)
            | view["job_title"].str.contains(search_q, case=False, na=False)
            | view["location"].str.contains(search_q, case=False, na=False)
        )
        view = view[mask]
    if mode_sel != "All":
        view = view[view["work_mode"].str.contains(mode_sel, case=False, na=False)]
    if rec_sel == "APPLY only":
        view = view[view["recommendation"] == "APPLY"]
    elif rec_sel == "APPLY & CAUTION":
        view = view[view["recommendation"].isin(["APPLY", "APPLY_WITH_CAUTION"])]

    with get_connection() as conn:
        app_status_map = {
            r["job_uid"]: r["status"]
            for r in conn.execute("SELECT job_uid, status FROM applications").fetchall()
        }

    profile = load_verified_profile()
    prefs = load_preferences()

    for _, row in view.head(10).iterrows():
        job_uid = row["job_uid"]
        score = float(row["match_score"] or 0.0)
        rec = row["recommendation"] or "APPLY"
        app_status = app_status_map.get(job_uid, "not_started")
        score_cls = "badge-green" if score >= 85 else ("badge-amber" if score >= 70 else "badge-red")
        rec_cls = "badge-green" if rec == "APPLY" else ("badge-amber" if rec == "APPLY_WITH_CAUTION" else "badge-red")

        with st.container(border=True):
            top_l, top_r = st.columns([3.2, 1.8])
            with top_l:
                st.markdown(
                    f"**{row['company_name']}** — {row['job_title']} &nbsp; "
                    f"<span class='badge {score_cls}'>Match {score:.1f}/100</span> &nbsp; "
                    f"<span class='badge {rec_cls}'>{rec}</span> &nbsp; "
                    f"<span class='badge badge-blue'>App: {app_status}</span>",
                    unsafe_allow_html=True,
                )
                st.caption(
                    f"📍 {row['location']} ({row['work_mode']}) · 🗓️ Posted: {row['posted_date'] or 'Unknown'} · "
                    f"💰 {row['salary'] or 'Not disclosed'} · 📄 Resume: {row['resume_recommendation']}"
                )
            with top_r:
                b1, b2, b3 = st.columns(3)
                b1.link_button("Direct Apply ↗", row["apply_url"], use_container_width=True)
                if b2.button("Prepare", key=f"dash_prep_{job_uid}", use_container_width=True):
                    job_obj = _row_to_job_listing(dict(row))
                    match_obj = ResumeMatchingAgent().match_job(job_obj, profile, prefs)
                    pack = ResumeCoverLetterAgent().build_application_pack(profile, job_obj, match_obj)
                    tracker.record_prepared_application(
                        job_obj,
                        pack,
                        status="awaiting_approval",
                        notes="Prepared directly from Dashboard Direct Apply Hub",
                    )
                    st.session_state["dash_prepared_uid"] = job_uid
                    st.session_state["dash_prepared_pack"] = pack.model_dump()
                    st.rerun()
                b3.button(
                    "Full Assist",
                    key=f"dash_assist_{job_uid}",
                    use_container_width=True,
                    on_click=_open_job_in,
                    args=("Application Assistant", job_uid),
                )

            if st.session_state.get("dash_prepared_uid") == job_uid:
                pack_data = st.session_state.get("dash_prepared_pack", {})
                st.success(
                    f"Prepared tailored **{pack_data.get('resume_variant')}**, cover letter, and screening answers "
                    "for your review (awaiting your approval—never auto-submitted)."
                )
                dl1, dl2, dl3 = st.columns(3)
                r_path = Path(pack_data.get("resume_path", ""))
                cl_path = Path(pack_data.get("cover_letter_path", ""))
                if r_path.exists():
                    dl1.download_button(
                        "Download Tailored Resume (PDF)",
                        data=r_path.read_bytes(),
                        file_name=r_path.name,
                        mime="application/pdf",
                        key=f"dl_res_{job_uid}",
                        use_container_width=True,
                    )
                if cl_path.exists():
                    dl2.download_button(
                        "Download Cover Letter (MD)",
                        data=cl_path.read_bytes(),
                        file_name=cl_path.name,
                        mime="text/markdown",
                        key=f"dl_cl_{job_uid}",
                        use_container_width=True,
                    )
                if dl3.button("Mark Submitted Manually ✓", key=f"dash_sub_{job_uid}", use_container_width=True):
                    tracker.update_application_status(
                        job_uid,
                        "submitted_manually",
                        approval_status="approved_by_user",
                        notes="Submitted manually from Dashboard Direct Apply Hub",
                    )
                    st.success("Recorded as submitted_manually!")
                    st.rerun()

                missing = pack_data.get("missing_user_inputs", [])
                if missing:
                    st.warning("Confirm before submitting: " + " | ".join(missing))


def page_dashboard(tracker: ApplicationTrackingAgent) -> None:
    profile = load_verified_profile()
    st.markdown(
        f"""
        <div class="hero-banner">
            <h1>Job Discovery & Application Dashboard</h1>
            <p>Candidate: <b>{profile.name}</b> · {profile.degree} ({profile.graduation_date} batch, CGPA {profile.cgpa}) · Approval-gated career automation</p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    kpis = tracker.get_dashboard_metrics()

    r1 = st.columns(4)
    _render_kpi_card(
        r1[0], "🏢", "Total Companies Extracted", kpis["total_companies_extracted"],
        "Inspect all extracted companies", "Company Database", {}, "kpi_companies",
    )
    _render_kpi_card(
        r1[1], "✅", "Companies Checked", kpis["companies_successfully_checked"],
        "View verified company links", "Company Database", {"checked_only": True}, "kpi_checked",
    )
    _render_kpi_card(
        r1[2], "🟢", "Active Vacancies Found", kpis["active_vacancies_found"],
        "Browse verified active listings", "Discover Jobs", {"status": "verified_active"}, "kpi_active",
    )
    _render_kpi_card(
        r1[3], "🎯", "Jobs Matching Profile", kpis["jobs_matching_profile"],
        "See ranked suitability scores", "Best Matches", {}, "kpi_matches",
    )

    r2 = st.columns(4)
    _render_kpi_card(
        r2[0], "🆕", "New Jobs (Last 7 Days)", kpis["new_jobs_last_7_days"],
        "Filter newest opportunities", "Discover Jobs", {"max_days": 7}, "kpi_7d",
    )
    _render_kpi_card(
        r2[1], "⏳", "Applications Pending", kpis["applications_pending"],
        "Review & approve prepared drafts", "Application Tracker", {"status_group": "pending"}, "kpi_pending",
    )
    _render_kpi_card(
        r2[2], "📨", "Applications Submitted", kpis["applications_submitted"],
        "Track responses & interviews", "Application Tracker", {"status_group": "submitted"}, "kpi_submitted",
    )
    _render_kpi_card(
        r2[3], "⚠️", "Failed Website Checks", kpis["failed_website_checks"],
        "Inspect blocked or unreachable links", "Discover Jobs", {"status_group": "failed"}, "kpi_failed",
    )

    st.divider()
    jobs_df = _load_jobs_df()
    _render_dashboard_direct_apply(tracker, jobs_df)

    st.divider()
    col_left, col_right = st.columns([2, 1])
    with col_left:
        if not jobs_df.empty:
            fig = px.bar(
                jobs_df.head(12),
                x="match_score",
                y="company_name",
                color="recommendation",
                orientation="h",
                hover_data=["job_title", "location", "work_mode"],
                title="Top Ranked Vacancies by Match Score",
                color_discrete_map={
                    "APPLY": "#16a34a",
                    "APPLY_WITH_CAUTION": "#d97706",
                    "SKIP": "#dc2626",
                },
            )
            fig.update_layout(yaxis={"categoryorder": "total ascending"}, height=380, margin=dict(l=10, r=10, t=40, b=10))
            st.plotly_chart(fig, use_container_width=True)
        else:
            st.info("Run job discovery from **Discover Jobs** to populate charts.")

    with col_right:
        st.subheader("Quick Actions & Exports")
        if st.button("Generate Excel / CSV / MD Reports", use_container_width=True):
            paths = export_all_reports()
            st.success("All reports exported to output/!")
            for name, p in paths.items():
                st.caption(f"{name}: `{p}`")

        st.button(
            "Connect Email & Portals (Unstop, LinkedIn, Naukri) →",
            use_container_width=True,
            on_click=_navigate_to,
            args=("Private Connections", {}),
        )
        st.button(
            "Upload New Company/Shortlist PDF →",
            use_container_width=True,
            on_click=_navigate_to,
            args=("Discover Jobs", {}),
        )

        notif_file = OUTPUT_DIR / "new_high_match_notifications.json"
        if notif_file.exists():
            notifs = json.loads(notif_file.read_text(encoding="utf-8"))
            st.subheader(f"High-Match Alerts ({len(notifs)})")
            for n in notifs[:4]:
                st.markdown(f"- **{n['company_name']}** — {n['job_title']} (`{n['score']}`)")

    st.subheader("Recent Research History")
    with get_connection() as conn:
        logs = conn.execute("SELECT * FROM research_logs ORDER BY id DESC LIMIT 10").fetchall()
    if logs:
        st.dataframe(pd.DataFrame([dict(r) for r in logs]), use_container_width=True)
    else:
        st.caption("No research runs logged yet.")


def page_company_database() -> None:
    st.title("Company Database")
    nav_filter = st.session_state.get("nav_filter", {})
    with get_connection() as conn:
        rows = conn.execute("SELECT * FROM companies ORDER BY company_name").fetchall()
    df = pd.DataFrame([dict(r) for r in rows])
    if df.empty:
        st.info("No companies extracted yet.")
        return

    col1, col2, col3 = st.columns([2, 1.2, 1])
    search = col1.text_input("Search company or URL")
    cats = ["All"] + sorted(df["link_category"].dropna().unique().tolist())
    cat_filter = col2.selectbox("Link Category", cats)
    checked_only = col3.checkbox("Checked only", value=bool(nav_filter.get("checked_only", False)))

    filtered = df.copy()
    if search:
        mask = filtered["company_name"].str.contains(search, case=False, na=False) | filtered[
            "normalized_url"
        ].str.contains(search, case=False, na=False)
        filtered = filtered[mask]
    if cat_filter != "All":
        filtered = filtered[filtered["link_category"] == cat_filter]
    if checked_only:
        filtered = filtered[filtered["last_checked"].notna()]

    st.dataframe(
        filtered[
            [
                "company_name",
                "link_category",
                "ats_platform",
                "normalized_url",
                "source_pdf",
                "source_pages",
                "is_valid_url",
                "check_status",
            ]
        ],
        use_container_width=True,
        column_config={"normalized_url": st.column_config.LinkColumn("URL")},
    )


def page_discover_jobs() -> None:
    st.title("Discover Jobs from PDFs & Career Links")
    nav_filter = st.session_state.get("nav_filter", {})

    uploaded = st.file_uploader("Upload a company/shortlist PDF into Input/", type=["pdf"])
    if uploaded is not None:
        dest = INPUT_DIR / uploaded.name
        dest.write_bytes(uploaded.getbuffer())
        st.success(f"Saved {uploaded.name} to Input/")

    pdfs = find_input_pdfs(INPUT_DIR)
    if not pdfs:
        st.warning("No company/shortlist PDFs found in Input/.")
        return

    selected_pdf = st.selectbox("Select PDF to process", pdfs, format_func=lambda p: p.name)
    limit = st.number_input("Max companies/links to check (0 = all)", min_value=0, max_value=500, value=5)

    if st.button("Run Extraction, Discovery, Matching & Exports", type="primary"):
        with st.spinner("Running multi-agent discovery pipeline..."):
            summary = run_discovery_pipeline(
                pdf_path=selected_pdf,
                limit_companies=(None if limit == 0 else int(limit)),
            )
        st.success(
            f"Checked {summary['companies_checked']} links -> "
            f"{summary['active_jobs']} active jobs ({summary['new_jobs_added']} new)."
        )
        st.json(summary)

    st.divider()
    df = _load_jobs_df()
    if not df.empty:
        st.subheader("Discovered Jobs Filter")
        f1, f2, f3, f4 = st.columns(4)
        loc_q = f1.text_input("Location contains")
        cat_opts = ["All"] + sorted(df["category"].dropna().unique().tolist())
        cat_sel = f2.selectbox("Category", cat_opts)

        day_opts = ["All", 7, 15, 30]
        default_day_idx = day_opts.index(nav_filter["max_days"]) if nav_filter.get("max_days") in day_opts else 0
        max_days = f3.selectbox("Posted within", day_opts, index=default_day_idx)

        status_opts = ["All", "Failed / Blocked Only"] + sorted(df["verification_status"].dropna().unique().tolist())
        default_status_idx = 0
        if nav_filter.get("status_group") == "failed":
            default_status_idx = 1
        elif nav_filter.get("status") in status_opts:
            default_status_idx = status_opts.index(nav_filter["status"])
        status_sel = f4.selectbox("Verification Status", status_opts, index=default_status_idx)

        view = df.copy()
        if loc_q:
            view = view[view["location"].str.contains(loc_q, case=False, na=False)]
        if cat_sel != "All":
            view = view[view["category"] == cat_sel]
        if max_days != "All":
            view = view[view["posted_days_ago"].fillna(999) <= int(max_days)]
        if status_sel == "Failed / Blocked Only":
            view = view[view["verification_status"].isin(["unreachable", "blocked_or_gated"])]
        elif status_sel != "All":
            view = view[view["verification_status"] == status_sel]

        st.dataframe(
            view[
                [
                    "company_name",
                    "job_title",
                    "category",
                    "location",
                    "work_mode",
                    "posted_date",
                    "match_score",
                    "recommendation",
                    "verification_status",
                    "apply_url",
                ]
            ],
            use_container_width=True,
            column_config={"apply_url": st.column_config.LinkColumn("Direct Apply")},
        )


def page_best_matches() -> None:
    st.title("Best Matches (Ranked Recommendations)")
    df = _load_jobs_df(active_only=True)
    if df.empty:
        st.info("No verified active jobs found yet.")
        return

    for _, row in df.iterrows():
        score = row["match_score"] or 0.0
        with st.expander(
            f"{row['company_name']} — {row['job_title']} | Score: {score:.1f}/100 | {row['recommendation']}",
            expanded=(score >= 85),
        ):
            c1, c2, c3, c4 = st.columns(4)
            c1.write(f"**Location:** {row['location']} ({row['work_mode']})")
            c2.write(f"**Experience:** {row['experience']}")
            c3.write(f"**Posted:** {row['posted_date'] or 'Unknown'}")
            c4.write(f"**Resume:** {row['resume_recommendation']}")
            st.write(f"**Explanation:** {row['match_explanation']}")
            b1, b2, b3 = st.columns(3)
            b1.link_button("Open Direct Application Link ↗", row["apply_url"], use_container_width=True)
            b2.button(
                "Prepare in Application Assistant",
                key=f"bm_assist_{row['job_uid']}",
                use_container_width=True,
                on_click=_open_job_in,
                args=("Application Assistant", row["job_uid"]),
            )
            b3.button(
                "Inspect Job Details",
                key=f"bm_det_{row['job_uid']}",
                use_container_width=True,
                on_click=_open_job_in,
                args=("Job Details", row["job_uid"]),
            )


def page_job_details() -> None:
    st.title("Job Details & Eligibility Intelligence")
    df = _load_jobs_df()
    row = _select_job_widget(df, "details")
    if not row:
        return
    job = _row_to_job_listing(row)
    st.subheader(f"{job.company_name} — {job.job_title}")
    st.write(
        f"**Category:** {job.category} | **Location:** {job.location} ({job.work_mode}) | "
        f"**Status:** `{job.verification_status.value}`"
    )
    st.write(f"**Accepts Undergrad (May 2027):** `{job.accepts_undergrad}` — {job.eligibility_notes}")
    st.write(f"**Mandatory Skills:** {', '.join(job.mandatory_skills) or 'None extracted'}")
    st.write(f"**Preferred Skills:** {', '.join(job.preferred_skills) or 'None extracted'}")
    c1, c2 = st.columns(2)
    c1.link_button("Job Description URL ↗", job.jd_url, use_container_width=True)
    c2.link_button("Direct Apply URL ↗", job.apply_url, use_container_width=True)
    st.text_area("Extracted Job Description", value=job.jd_text, height=340)


def page_resume_tailoring() -> None:
    st.title("Resume Tailoring (Verified CV Grounded)")
    profile = load_verified_profile()
    gen = ResumeCoverLetterAgent()

    st.subheader("5 Verified Baseline Resume Variants")
    if st.button("Regenerate 5 Baseline Variants"):
        variants = gen.ensure_base_resume_variants(profile)
        st.success(f"Generated {len(variants)} variants in output/resume_versions/")

    variants_dir = OUTPUT_DIR / "resume_versions"
    if variants_dir.exists():
        cols = st.columns(3)
        for idx, pdf_file in enumerate(sorted(variants_dir.glob("*.pdf"))):
            cols[idx % 3].download_button(
                f"Download {pdf_file.name}",
                data=pdf_file.read_bytes(),
                file_name=pdf_file.name,
                mime="application/pdf",
                use_container_width=True,
            )

    st.divider()
    st.subheader("Tailor Resume for a Specific Job")
    df = _load_jobs_df()
    row = _select_job_widget(df, "resume")
    if row and st.button("Generate Tailored Resume for Selected Job", type="primary"):
        job = _row_to_job_listing(row)
        match = ResumeMatchingAgent().match_job(job, profile, load_preferences())
        pdf_path = gen.generate_tailored_resume(profile, job, match)
        md_path = pdf_path.with_suffix(".md")
        st.success(f"Created tailored resume: `{pdf_path}`")
        st.download_button(
            "Download Tailored Resume (PDF)",
            data=pdf_path.read_bytes(),
            file_name=pdf_path.name,
            mime="application/pdf",
        )
        st.markdown(md_path.read_text(encoding="utf-8"))


def page_cover_letter_generator() -> None:
    st.title("Cover Letter & Recruiter Outreach Generator")
    df = _load_jobs_df()
    row = _select_job_widget(df, "cover")
    if not row:
        return
    if st.button("Generate Cover Letter & Recruiter Message", type="primary"):
        profile = load_verified_profile()
        job = _row_to_job_listing(row)
        match = ResumeMatchingAgent().match_job(job, profile, load_preferences())
        gen = ResumeCoverLetterAgent()
        cl_path = gen.generate_cover_letter(profile, job, match)
        msg = gen.draft_recruiter_message(profile, job, match)
        st.subheader("Tailored Cover Letter")
        st.text_area("Cover Letter", value=cl_path.read_text(encoding="utf-8"), height=260)
        st.subheader("Short Recruiter Outreach Message")
        st.text_area("Recruiter Message", value=msg, height=110)


def page_application_assistant(tracker: ApplicationTrackingAgent) -> None:
    st.title("One-Click Application Assistant (Approval-Gated)")
    st.info(
        "Safety Mode Active: This assistant inspects forms, prepares documents, and pre-fills supported "
        "fields in draft mode. It NEVER auto-submits applications, bypasses CAPTCHAs, or uploads documents without approval."
    )

    df = _load_jobs_df()
    row = _select_job_widget(df, "assist")
    if not row:
        return
    job = _row_to_job_listing(row)
    profile = load_verified_profile()
    match = ResumeMatchingAgent().match_job(job, profile, load_preferences())

    with st.expander("Optional Logistical Inputs (Never Guessed)", expanded=True):
        avail = st.text_input("Availability / earliest start date", key="assist_avail")
        stipend = st.text_input("Expected stipend / salary", key="assist_stipend")
        duration = st.text_input("Internship duration available (e.g., 3 months)", key="assist_dur")
        overrides = {
            k: v
            for k, v in {
                "availability": avail.strip(),
                "expected_compensation": stipend.strip(),
                "internship_duration": duration.strip(),
            }.items()
            if v
        }

    c1, c2 = st.columns(2)
    fill_draft = c1.checkbox("Pre-fill non-sensitive fields in headless draft", value=False)
    approve_upload = c2.checkbox("Approve attaching tailored resume PDF (only if portal allows)", value=False)

    b1, b2 = st.columns(2)
    if b1.button("Prepare & Preview Application", type="primary", use_container_width=True):
        gen = ResumeCoverLetterAgent()
        pack = gen.build_application_pack(profile, job, match, user_overrides=overrides)
        portal_mgr = PortalSessionManager(DB_PATH)
        matched_portal_key = portal_mgr.infer_portal_for_url(job.apply_url)
        portal_info = portal_mgr.get_portal(matched_portal_key) if matched_portal_key else None
        portal_dir = Path(portal_info.profile_dir) if portal_info else None
        if portal_info:
            st.caption(f"Using your private connected session for **{portal_info.display_name}**.")
        with st.spinner(f"Inspecting {job.apply_url} via Playwright..."):
            preview = ApplicationPreparationAgent().prepare_live_application(
                job,
                profile,
                pack,
                fill_draft=fill_draft,
                approve_upload=approve_upload,
                user_overrides=overrides,
                portal_profile_dir=portal_dir,
            )
        tracker.record_prepared_application(
            job,
            pack,
            status="awaiting_approval",
            notes=f"ATS={preview.ats_platform}; status={preview.automation_status}",
        )
        st.subheader(f"Preview: {preview.company_name} ({preview.ats_platform})")
        st.write(f"**Automation Status:** `{preview.automation_status}` | **Fields Detected:** {preview.detected_fields_count}")
        if preview.blocker_reason:
            st.warning(preview.blocker_reason)
        if preview.manual_checklist:
            st.markdown("**Manual Continuation Checklist:**")
            for step in preview.manual_checklist:
                st.write(f"- {step}")
        if preview.mapped_fields:
            st.dataframe(pd.DataFrame([m.model_dump() for m in preview.mapped_fields]), use_container_width=True)
        if preview.screenshot_path and Path(preview.screenshot_path).exists():
            st.image(preview.screenshot_path, caption="Application Form Preview")
        if preview.approval_required_actions:
            st.warning("Pending Approval Gates:\n" + "\n".join(f"- {a}" for a in preview.approval_required_actions))

    b2.link_button("Open Direct Application URL ↗", job.apply_url, use_container_width=True)

    st.divider()
    if st.button("Mark Selected Job as Submitted Manually"):
        gen = ResumeCoverLetterAgent()
        pack = gen.build_application_pack(profile, job, match, user_overrides=overrides)
        tracker.record_prepared_application(job, pack, status="submitted_manually")
        tracker.update_application_status(job.job_uid, "submitted_manually", approval_status="approved_by_user")
        st.success(f"Marked {job.company_name} — {job.job_title} as submitted_manually!")


def page_application_tracker(tracker: ApplicationTrackingAgent) -> None:
    st.title("Application Tracker")
    nav_filter = st.session_state.get("nav_filter", {})
    with get_connection() as conn:
        apps = conn.execute("SELECT * FROM applications ORDER BY updated_at DESC").fetchall()
    if not apps:
        st.info("No applications recorded yet.")
        return

    df = pd.DataFrame([dict(r) for r in apps])
    group_opts = ["All", "Pending (Prepared / Awaiting Approval)", "Submitted / Active Pipeline"]
    default_grp_idx = 0
    if nav_filter.get("status_group") == "pending":
        default_grp_idx = 1
    elif nav_filter.get("status_group") == "submitted":
        default_grp_idx = 2

    grp = st.selectbox("Filter Applications", group_opts, index=default_grp_idx)
    view = df.copy()
    if grp == "Pending (Prepared / Awaiting Approval)":
        view = view[view["status"].isin(["prepared", "awaiting_approval"])]
    elif grp == "Submitted / Active Pipeline":
        view = view[view["status"].isin(["submitted_manually", "recruiter_response", "interview"])]

    st.dataframe(
        view[["id", "company_name", "job_title", "status", "approval_status", "resume_variant", "applied_date", "apply_url", "notes"]],
        use_container_width=True,
        column_config={"apply_url": st.column_config.LinkColumn("Apply URL")},
    )

    st.subheader("Update Application Status")
    app_choices = {f"#{r['id']} {r['company_name']} — {r['job_title']} ({r['status']})": r for _, r in df.iterrows()}
    sel = st.selectbox("Application", list(app_choices.keys()))
    chosen = app_choices[sel]
    new_status = st.selectbox("New Status", list(VALID_APPLICATION_STATUSES))
    note_txt = st.text_input("Status / Interview / Follow-up Note", value=chosen["notes"] or "")
    if st.button("Save Status Update"):
        tracker.update_application_status(chosen["job_uid"], new_status, notes=note_txt)
        st.success("Application updated!")
        st.rerun()


def page_private_connections(tracker: ApplicationTrackingAgent) -> None:
    st.title("Private Portal & Email Connections")
    st.info(
        "Privacy Guarantee: Passwords, OTPs, and CAPTCHAs are NEVER collected, logged, or stored in SQLite. "
        "Websites open in your own local browser window so you sign in privately; Email uses ephemeral session "
        "inputs or environment variables (`JOB_EMAIL_ADDRESS`, `JOB_EMAIL_APP_PASSWORD`)."
    )

    tab_portals, tab_email = st.tabs(["Job Portals & Custom Websites", "Private Email Sync & Approved Outreach"])

    with tab_portals:
        mgr = PortalSessionManager(DB_PATH)
        portals = mgr.list_portals()
        st.subheader("Connected & Supported Portals (Unstop, LinkedIn, Naukri.com, Internshala & Custom)")

        for p in portals:
            with st.container(border=True):
                c1, c2, c3, c4 = st.columns([2, 3, 1.5, 2.5])
                c1.write(f"**{p.display_name}** (`{p.status}`)")
                c2.caption(p.jobs_url or p.login_url)
                if c3.button("Connect (Browser)", key=f"conn_{p.portal_key}", use_container_width=True):
                    try:
                        st.info(f"Opening Chromium to {p.login_url}. Sign in privately, then close the browser window.")
                        mgr.launch_interactive_login(p.portal_key)
                        st.success(f"Session saved locally for {p.display_name}!")
                        st.rerun()
                    except RuntimeError as exc:
                        st.warning(str(exc))
                if p.status == "connected":
                    if c4.button("Discover Jobs", key=f"disc_{p.portal_key}", use_container_width=True):
                        with st.spinner(f"Scanning {p.display_name} using your private session..."):
                            jobs = mgr.discover_jobs_from_connected_portal(p.portal_key, max_jobs=8)
                            profile = load_verified_profile()
                            ranked = ResumeMatchingAgent().rank_jobs(jobs, profile, load_preferences())
                            new_cnt, upd_cnt, _ = tracker.upsert_jobs(ranked)
                            export_all_reports(DB_PATH, OUTPUT_DIR)
                        st.success(f"Found {len(jobs)} jobs from {p.display_name} ({new_cnt} new, {upd_cnt} updated).")
                    if c4.button("Disconnect", key=f"disconn_{p.portal_key}", use_container_width=True):
                        mgr.disconnect_portal(p.portal_key)
                        st.warning(f"Cleared local session for {p.display_name}.")
                        st.rerun()

        st.divider()
        st.subheader("Add Any Custom Website")
        with st.form("custom_portal_form"):
            cname = st.text_input("Website / Portal Name (e.g., Cutshort, Company Career Portal)")
            clogin = st.text_input("Login URL (https://...)")
            cjobs = st.text_input("Jobs / Search URL (optional, https://...)")
            if st.form_submit_button("Register Website"):
                if cname.strip() and clogin.strip().startswith("http"):
                    mgr.register_custom_portal(cname, clogin, cjobs or None)
                    st.success(f"Registered '{cname}'. Click 'Connect (Browser)' above to sign in privately.")
                    st.rerun()
                else:
                    st.error("Please enter a valid portal name and https:// login URL.")

    with tab_email:
        st.subheader("Connect Your Email (IMAP Read-Only Recruiter Sync)")
        env_cfg = EmailConfig.from_env()
        provider = st.selectbox("Provider", ["gmail", "outlook", "yahoo", "custom"], index=0)
        d_imap, d_iport, d_smtp, d_sport = EMAIL_PROVIDERS.get(
            provider, ("imap.gmail.com", 993, "smtp.gmail.com", 465)
        )
        e_addr = st.text_input("Email Address", value=env_cfg.email_address if env_cfg else "")
        e_pass = st.text_input(
            "App Password (kept in memory only; never saved)",
            type="password",
            value=env_cfg.app_password if env_cfg else "",
        )
        col_h1, col_h2 = st.columns(2)
        imap_host = col_h1.text_input("IMAP Host", value=env_cfg.imap_host if env_cfg else d_imap)
        smtp_host = col_h2.text_input("SMTP Host", value=env_cfg.smtp_host if env_cfg else d_smtp)

        connector = EmailConnector(DB_PATH)
        if st.button("Test & Sync Recruiter Inbox (Last 14 Days)"):
            if not e_addr or not e_pass:
                st.error("Enter email address and App Password (or set JOB_EMAIL_ADDRESS / JOB_EMAIL_APP_PASSWORD).")
            else:
                cfg = EmailConfig(
                    provider=provider,
                    email_address=e_addr,
                    app_password=e_pass,
                    imap_host=imap_host,
                    imap_port=d_iport,
                    smtp_host=smtp_host,
                    smtp_port=d_sport,
                )
                ok, msg = connector.test_connection(cfg)
                if not ok:
                    st.error(msg)
                else:
                    st.success(msg)
                    events = connector.sync_recruiter_emails(cfg, days_back=14, auto_update_tracker=True)
                    st.info(f"Synced {len(events)} recruiter/application emails.")

        with get_connection(DB_PATH) as conn:
            ev_rows = conn.execute(
                "SELECT received_at, company_name, classification, sender, subject, snippet FROM email_events ORDER BY id DESC LIMIT 25"
            ).fetchall()
        if ev_rows:
            st.subheader("Synced Recruiter & Application Email Events")
            st.dataframe(pd.DataFrame([dict(r) for r in ev_rows]), use_container_width=True)

        st.divider()
        st.subheader("Send Recruiter Outreach / Follow-up (Approval Required)")
        to_addr = st.text_input("Recipient Email")
        subj = st.text_input("Subject")
        body = st.text_area("Message Body", height=140)
        approve_send = st.checkbox("I explicitly approve sending this email right now", value=False)
        if st.button("Send Approved Email"):
            if not (e_addr and e_pass and to_addr and subj and body):
                st.error("Fill in email credentials, recipient, subject, and body.")
            else:
                cfg = EmailConfig(
                    provider=provider,
                    email_address=e_addr,
                    app_password=e_pass,
                    imap_host=imap_host,
                    imap_port=d_iport,
                    smtp_host=smtp_host,
                    smtp_port=d_sport,
                )
                try:
                    connector.send_approved_email(cfg, to_addr, subj, body, approved_by_user=approve_send)
                    st.success(f"Sent email to {to_addr}.")
                except PermissionError as exc:
                    st.warning(str(exc))


def page_interview_prep() -> None:
    st.title("Interview Preparation (Grounded in Your Verified CV)")
    profile = load_verified_profile()
    st.subheader("Verified Project Talking Points")
    for proj in profile.projects:
        with st.expander(proj.title, expanded=True):
            for h in proj.highlights:
                st.write(f"- {h}")
            st.caption(f"Technologies: {', '.join(proj.technologies)}")

    st.info(
        "Technical Readiness Note from your Shortlist Audit: Be ready to explain train/test split and "
        "leakage checks behind the R² = 0.969 Real Estate model and clarify the unit for MAE = 0.189."
    )


def page_settings() -> None:
    st.title("Settings & Recurring Research")
    profile = load_verified_profile()
    st.subheader("Verified Candidate Profile")
    st.json(profile.model_dump())

    prefs_path = INPUT_DIR / "preferences.json"
    prefs = load_preferences(prefs_path)
    st.subheader("Preferences (Input/preferences.json)")
    edited = st.text_area("preferences.json", value=json.dumps(prefs, indent=2), height=300)
    if st.button("Save Preferences"):
        try:
            parsed = json.loads(edited)
            prefs_path.write_text(json.dumps(parsed, indent=2), encoding="utf-8")
            st.success("Saved Input/preferences.json")
        except json.JSONDecodeError as exc:
            st.error(f"Invalid JSON: {exc}")

    st.subheader("Recurring Daily Research Command")
    st.code(".venv/bin/python main.py research --recurring", language="bash")


def main() -> None:
    init_db(DB_PATH)
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)
    st.session_state.setdefault("nav_page", "Dashboard")
    st.session_state.setdefault("nav_filter", {})

    tracker = ApplicationTrackingAgent(DB_PATH)
    st.sidebar.markdown("### 💼 Career AI Assistant")
    st.sidebar.caption("Saif Alam · May 2027 Batch")
    page = st.sidebar.radio("Navigation", NAV_PAGES, key="nav_page")

    if page == "Dashboard":
        page_dashboard(tracker)
    elif page == "Company Database":
        page_company_database()
    elif page == "Discover Jobs":
        page_discover_jobs()
    elif page == "Best Matches":
        page_best_matches()
    elif page == "Job Details":
        page_job_details()
    elif page == "Resume Tailoring":
        page_resume_tailoring()
    elif page == "Cover Letter Generator":
        page_cover_letter_generator()
    elif page == "Application Assistant":
        page_application_assistant(tracker)
    elif page == "Application Tracker":
        page_application_tracker(tracker)
    elif page == "Private Connections":
        page_private_connections(tracker)
    elif page == "Interview Preparation":
        page_interview_prep()
    elif page == "Settings":
        page_settings()


if __name__ == "__main__":
    main()
