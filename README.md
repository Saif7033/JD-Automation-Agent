# AI-Powered Job Discovery & Application Assistant

Modular multi-agent recruitment assistant built for **Saif Alam** (`B.Tech AI & Data Science`, IES College of Technology, Bhopal, May 2027 batch). Extracts companies and role links from PDFs, verifies live job descriptions, scores suitability against your verified CV, generates ATS-friendly tailored resumes/cover letters, prepares browser application drafts under strict approval gates, and tracks every stage in SQLite.

## Architecture (8 Independent Agents)

| Agent | Module | Responsibility |
| :--- | :--- | :--- |
| **Agent 1: PDF & Company Extraction** | `src/agents/pdf_company_extractor.py` | Extracts companies, roles, and `/URI` or plain-text links from PDFs, heals table wraps, classifies ATS vs. job boards, deduplicates, and exports `extracted_companies.csv`. |
| **Agent 2: Job Discovery** | `src/agents/job_discovery.py` | Rate-limited HTTP fetching with retries, Schema.org `JobPosting` JSON-LD + portal DOM extraction (Internshala, Ashby, CareersAt.Tech), and career-page link scanning. |
| **Agent 3: JD Intelligence** | `src/agents/jd_intelligence.py` | Separates mandatory vs. preferred skills, classifies roles A–J, parses experience/work mode/deadlines, and checks May 2027 undergrad eligibility. |
| **Agent 4: Resume Matching** | `src/agents/resume_matcher.py` | Weighted ranking (`30%` Skills, `25%` Fresher Eligibility, `20%` Projects, `15%` Role, `10%` Location/Mode) without rejecting solely for missing preferred skills. |
| **Agent 5: Resume & Cover Letter** | `src/agents/resume_cover_letter.py` | Generates 5 role-specific resume variants (`.md` + ATS `.pdf`), tailored cover letters, outreach messages, and grounded screening Q&A (asks instead of guessing missing logistics). |
| **Agent 6: Application Preparation** | `src/agents/application_preparer.py` | Playwright ATS inspection & reusable semantic field mapping (Workday, Greenhouse, Lever, SmartRecruiters, iCIMS, Taleo, Ashby, Workable, Zoho Recruit, Oracle Cloud, Internshala). Never bypasses CAPTCHAs/logins and never auto-submits. |
| **Agent 7: Application Tracking** | `src/agents/application_tracker.py` | SQLite persistence across 10 normalized tables (`companies`, `job_listings`, `job_skills`, `candidate_profile`, `resume_versions`, `applications`, `application_answers`, `recruiter_contacts`, `follow_ups`, `research_logs`). |
| **Agent 8: Quality & Verification** | `src/agents/quality_verifier.py` | Detects HTTP 404/410 closed jobs, past deadlines, anti-bot gates, suspicious fees, and cross-portal duplicates. |

## Setup & Usage

1. **Activate virtual environment**:
   ```bash
   source .venv/bin/activate
   ```
2. **Run discovery, matching, SQLite sync, and report exports**:
   ```bash
   .venv/bin/python main.py research
   # Or limit to first 5 companies:
   .venv/bin/python main.py research --limit 5
   ```
3. **Prepare a single application preview (never auto-submits)**:
   ```bash
   .venv/bin/python main.py prepare <job_uid>
   ```
4. **Launch the 12-page Streamlit dashboard**:
   ```bash
   .venv/bin/python -m streamlit run app.py
   ```
5. **Connect Private Portals (Unstop, LinkedIn, Naukri.com, Internshala, or any custom website)**:
   ```bash
   # Opens a local browser window so YOU log in privately (no passwords/OTPs stored):
   .venv/bin/python main.py connect unstop
   .venv/bin/python main.py connect naukri
   .venv/bin/python main.py connect "Cutshort" --login-url "https://cutshort.io/login" --jobs-url "https://cutshort.io/jobs"
   # Then discover jobs using your connected session:
   .venv/bin/python main.py discover-portal unstop --limit 10
   ```
6. **Private Email Sync (Read-Only IMAP)**:
   ```bash
   # Configure JOB_EMAIL_ADDRESS and JOB_EMAIL_APP_PASSWORD in .env, then run:
   .venv/bin/python main.py sync-email --days 14 --update-tracker
   ```
7. **Schedule daily recurring research** (adds only genuinely new jobs and writes `output/new_high_match_notifications.json`):
   ```bash
   # Example crontab entry (9:00 AM daily):
   0 9 * * * cd "/Users/saif/Desktop/Job automation" && .venv/bin/python main.py research --recurring >> output/logs/cron.log 2>&1
   ```

## Generated Outputs (`output/`)
- `extracted_companies.csv` & `company_extraction_report.csv`
- `verified_jobs.xlsx` (clickable links) & `verified_jobs.csv`
- `application_tracker.xlsx` (clickable links)
- `research_summary.md`
- `resume_versions/*.pdf` (5 baseline variants), `tailored_resumes/`, `cover_letters/`, `previews/`

## Safety Guardrails
- Original CV (`Input/SAIF_CV_Upgraded.pdf`) is never modified, and no unverified skills or metrics are ever fabricated.
- No passwords or OTPs are stored.
- Never bypasses CAPTCHAs/logins and never clicks final Submit without explicit user action.
