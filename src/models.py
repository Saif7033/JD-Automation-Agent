"""Pydantic schemas for structured multi-agent data exchange."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class LinkCategory(str, Enum):
    OFFICIAL_CAREER_PAGE = "official_career_page"
    ATS_PORTAL = "ats_portal"
    THIRD_PARTY_JOB_BOARD = "third_party_job_board"
    COMPANY_WEBSITE = "company_website"
    INVALID = "invalid"


class VerificationStatus(str, Enum):
    VERIFIED_ACTIVE = "verified_active"
    EXPIRED_OR_CLOSED = "expired_or_closed"
    UNCERTAIN_NEEDS_CHECK = "uncertain_needs_check"
    UNREACHABLE = "unreachable"
    BLOCKED_OR_GATED = "blocked_or_gated"
    DUPLICATE = "duplicate"


class JobListing(BaseModel):
    """Structured job/internship record produced by Agents 2, 3, and 8."""

    job_uid: str
    company_name: str
    job_title: str
    category: str = "Other"
    location: str = "Unknown"
    experience: str = "Not stated"
    employment_type: str = "Unknown"
    work_mode: str = "Unknown"
    posted_date: Optional[str] = None
    posted_days_ago: Optional[int] = None
    application_deadline: Optional[str] = None
    salary: str = "Not disclosed"
    mandatory_skills: list[str] = Field(default_factory=list)
    preferred_skills: list[str] = Field(default_factory=list)
    all_skills: list[str] = Field(default_factory=list)
    mandatory_qualifications: list[str] = Field(default_factory=list)
    preferred_qualifications: list[str] = Field(default_factory=list)
    accepts_undergrad: Optional[bool] = None
    eligibility_notes: Optional[str] = None
    graduation_batches: list[str] = Field(default_factory=list)
    jd_url: str
    apply_url: str
    source: str = "Unknown"
    ats_platform: Optional[str] = None
    external_job_id: Optional[str] = None
    verification_status: VerificationStatus = VerificationStatus.UNCERTAIN_NEEDS_CHECK
    verification_notes: Optional[str] = None
    http_status: Optional[int] = None
    jd_text: str = ""
    last_checked: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class ApplyRecommendation(str, Enum):
    APPLY = "APPLY"
    APPLY_WITH_CAUTION = "APPLY_WITH_CAUTION"
    SKIP = "SKIP"


class MatchResult(BaseModel):
    """Transparent suitability score and gap analysis from Agent 4."""

    job_uid: str
    company_name: str
    job_title: str
    total_score: float  # 0-100
    skill_score: float  # 0-30
    eligibility_score: float  # 0-25
    project_score: float  # 0-20
    role_score: float  # 0-15
    location_score: float  # 0-10
    matching_skills: list[str] = Field(default_factory=list)
    missing_mandatory_skills: list[str] = Field(default_factory=list)
    missing_preferred_skills: list[str] = Field(default_factory=list)
    educational_eligibility: str
    recommended_projects: list[str] = Field(default_factory=list)
    recommended_resume_variant: str
    recommendation: ApplyRecommendation
    match_explanation: str


class ApplicationQuestionAnswer(BaseModel):
    """Structured answer for a screening/application question."""

    question: str
    answer: Optional[str] = None
    needs_user_input: bool = False
    prompt_for_user: Optional[str] = None
    grounded_facts_used: list[str] = Field(default_factory=list)


class TailoredApplicationPack(BaseModel):
    """Generated documents and Q&A pack from Agent 5."""

    job_uid: str
    company_name: str
    job_title: str
    resume_variant: str
    resume_path: str
    cover_letter_path: str
    recruiter_message: str
    question_answers: list[ApplicationQuestionAnswer] = Field(default_factory=list)
    missing_user_inputs: list[str] = Field(default_factory=list)


class FormField(BaseModel):
    """A single form control detected on an application page."""

    selector: str
    tag: str
    field_type: str
    name: str = ""
    label: str = ""
    placeholder: str = ""
    required: bool = False
    options: list[str] = Field(default_factory=list)


class MappedFieldValue(BaseModel):
    """Mapping from an application form field to a verified candidate value."""

    selector: str
    label: str
    field_type: str
    mapped_category: str
    proposed_value: Optional[str] = None
    requires_user_input: bool = False
    requires_explicit_approval: bool = False
    approval_reason: Optional[str] = None


class ApplicationPreview(BaseModel):
    """Complete pre-submission preview produced by Agent 6 (Feature 3)."""

    job_uid: str
    company_name: str
    job_title: str
    apply_url: str
    ats_platform: str
    automation_status: str  # "ready_for_preview", "draft_prefilled", "manual_required", "blocked"
    blocker_reason: Optional[str] = None
    detected_fields_count: int = 0
    mapped_fields: list[MappedFieldValue] = Field(default_factory=list)
    required_documents: list[str] = Field(default_factory=list)
    missing_user_inputs: list[str] = Field(default_factory=list)
    approval_required_actions: list[str] = Field(default_factory=list)
    manual_checklist: list[str] = Field(default_factory=list)
    screenshot_path: Optional[str] = None
    awaiting_user_approval: bool = True





class CompanyRecord(BaseModel):
    """Structured record extracted from a company/role PDF."""

    company_name: str
    url: str
    normalized_url: str
    link_category: LinkCategory
    ats_platform: Optional[str] = None
    role_title: Optional[str] = None
    location: Optional[str] = None
    experience_stated: Optional[str] = None
    job_type: Optional[str] = None
    work_mode: Optional[str] = None
    posted_date_raw: Optional[str] = None
    stipend_or_salary: Optional[str] = None
    pdf_score: Optional[float] = None
    source_name: Optional[str] = None
    source_pdf: str
    source_pages: list[int] = Field(default_factory=list)
    extraction_method: str = "pdf_text"
    is_valid_url: bool = True
    validation_error: Optional[str] = None
    notes: Optional[str] = None
    extracted_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class ExtractionSummary(BaseModel):
    """Summary of PDF & Company Extraction run."""

    source_pdf: str
    total_pages: int
    total_raw_records: int
    deduplicated_records: int
    valid_urls: int
    invalid_urls: int
    official_career_pages: int
    ats_portals: int
    third_party_boards: int
    ocr_pages_attempted: int = 0
    warnings: list[str] = Field(default_factory=list)
    output_csv: str
    report_csv: str


class ProjectItem(BaseModel):
    title: str
    highlights: list[str]
    technologies: list[str]
    metrics: list[str] = Field(default_factory=list)


class ExperienceItem(BaseModel):
    role: str
    organization: str
    experience_type: str  # "internship" or "virtual_experience"
    location: str
    period: str
    notes: Optional[str] = None


class CandidateProfile(BaseModel):
    """Verified candidate profile grounded strictly in user-provided CV facts."""

    name: str
    email: Optional[str] = None
    phone: Optional[str] = None
    linkedin_url: Optional[str] = None
    github_url: Optional[str] = None
    city: Optional[str] = None
    degree: str
    institution: str
    education_period: str
    graduation_date: str
    cgpa: float
    relevant_coursework: list[str] = Field(default_factory=list)
    skills_by_category: dict[str, list[str]]
    all_skills: list[str]
    projects: list[ProjectItem]
    experience: list[ExperienceItem]
    cv_source: str
