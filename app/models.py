"""Pydantic v2 domain models for AIApply."""

from __future__ import annotations

import hashlib
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field


def compute_job_dedupe_hash(company: str, title: str, job_url: str) -> str:
    """Create a deterministic SHA-256 deduplication key for a job posting."""
    parsed = urlparse((job_url or "").strip())
    norm_url_path = f"{parsed.netloc.lower()}{parsed.path.rstrip('/').lower()}"
    raw = f"{(company or '').strip().lower()}|{(title or '').strip().lower()}|{norm_url_path}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class JobPosting(BaseModel):
    external_id: str = ""
    dedupe_hash: str = ""
    source: str = "linkedin"
    title: str
    company: str = ""
    location: str = ""
    is_remote: bool = False
    job_url: str
    description: str = ""
    salary_text: str = ""
    posted_date: str = ""
    applicant_count: int | None = None

    def model_post_init(self, __context: object) -> None:
        if not self.dedupe_hash:
            self.dedupe_hash = compute_job_dedupe_hash(
                self.company, self.title, self.job_url
            )


class RecruiterPostInput(BaseModel):
    author_name: str = ""
    title: str
    company: str = ""
    location: str = ""
    is_remote: bool = False
    post_url: str
    post_text: str


class SecurityAuditResult(BaseModel):
    status: Literal["safe", "warn", "blocked"]
    risk_score: int = Field(ge=0, le=100)
    flags: list[str] = Field(default_factory=list)
    sanitized_url: str | None = None
    injection_detected: bool = False


class JobEvaluation(BaseModel):
    overall_score: float = Field(ge=1.0, le=5.0)
    grade: Literal["A", "B", "C", "D", "F"]
    role_match: float = Field(ge=1.0, le=5.0)
    skills_overlap: float = Field(ge=1.0, le=5.0)
    seniority_fit: float = Field(ge=1.0, le=5.0)
    domain_fit: float = Field(ge=1.0, le=5.0)
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    red_flags: list[str] = Field(default_factory=list)
    summary_reason: str
    recommended_action: Literal["apply", "review", "skip"]


class ExperienceItem(BaseModel):
    title: str
    company: str
    location: str = ""
    dates: str = ""
    bullets: list[str] = Field(default_factory=list)


class ProjectItem(BaseModel):
    name: str
    description: str
    highlights: list[str] = Field(default_factory=list)


class TailoredResumeData(BaseModel):
    contact_name: str
    contact_line: str
    headline: str
    summary: str
    skills_grouped: dict[str, list[str]] = Field(default_factory=dict)
    experience: list[ExperienceItem] = Field(default_factory=list)
    projects: list[ProjectItem] = Field(default_factory=list)
    education: list[str] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    ats_keywords_used: list[str] = Field(default_factory=list)
    ats_keywords_missing: list[str] = Field(default_factory=list)
    cover_note: str = ""


class LinkedInPostDraft(BaseModel):
    title: str
    hook: str
    body: str
    hashtags: list[str] = Field(default_factory=list)
    best_time_hint: str = ""
    source_topic: str = ""
    target_recruiter_signal: str = ""


class LinkedInPostDraftBatch(BaseModel):
    posts: list[LinkedInPostDraft] = Field(default_factory=list)


class LinkedInReplyOption(BaseModel):
    angle: str
    comment_text: str
    why_it_works: str


class LinkedInReplyBatch(BaseModel):
    replies: list[LinkedInReplyOption] = Field(default_factory=list)


class ProfileSEOReport(BaseModel):
    top_missing_keywords: list[str] = Field(default_factory=list)
    headline_options: list[str] = Field(default_factory=list)
    about_improvements: list[str] = Field(default_factory=list)
    skills_to_pin: list[str] = Field(default_factory=list)
    search_visibility_tips: list[str] = Field(default_factory=list)
