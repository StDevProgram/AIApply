"""Job discovery, deterministic filtering, recruiter posts, and career-ops scoring."""

from app.jobs.base import JobSource
from app.jobs.canadian_gov import CanadianGovSource, get_canadian_gov_portal_links
from app.jobs.filters import (
    detect_us_visa_or_w2_restriction,
    evaluate_job_filters,
    is_gta_location,
    is_remote_posting,
    normalize_company_name,
    parse_applicant_count,
)
from app.jobs.linkedin_jobspy import JobSpySource, fetch_linkedin_guest_details
from app.jobs.recruiter_posts import (
    build_recruiter_hiring_search_links,
    recruiter_post_to_job_posting,
)
from app.jobs.scorer import evaluate_job

__all__ = [
    "CanadianGovSource",
    "JobSource",
    "JobSpySource",
    "build_recruiter_hiring_search_links",
    "detect_us_visa_or_w2_restriction",
    "evaluate_job",
    "evaluate_job_filters",
    "fetch_linkedin_guest_details",
    "get_canadian_gov_portal_links",
    "is_gta_location",
    "is_remote_posting",
    "normalize_company_name",
    "parse_applicant_count",
    "recruiter_post_to_job_posting",
]
