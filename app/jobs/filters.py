"""Deterministic filters for GTA location, US visa/W2 exclusion, applicant caps, and company dedupe."""

from __future__ import annotations

import re

from app.config import FiltersConfig
from app.models import JobPosting

_COMPANY_SUFFIXES = (
    "financial group",
    "technologies",
    "technology",
    "incorporated",
    "corporation",
    "solutions",
    "services",
    "systems",
    "limited",
    "canada",
    "global",
    "group",
    "corp",
    "inc",
    "ltd",
    "llc",
    "llp",
    "co",
)

_OVER_APPLICANTS_RE = re.compile(
    r"(?:over|more\s+than)\s+(\d[\d,]*)\s+applicants?", re.I
)
_PLUS_APPLICANTS_RE = re.compile(
    r"(\d[\d,]*)\s*\+\s*(?:applicants?|people\s+clicked\s+apply)", re.I
)
_FIRST_N_APPLICANTS_RE = re.compile(
    r"be\s+among\s+the\s+first\s+(\d[\d,]*)\s+applicants?", re.I
)
_EXACT_APPLICANTS_RE = re.compile(
    r"\b(\d[\d,]*)\s+(?:applicants?|people\s+clicked\s+apply)\b", re.I
)

_ONSITE_HYBRID_RE = re.compile(
    r"(?<!no\s)(?<!not\s)\b(hybrid|on-?site|in-?person)\b"
    r"|\b\d+\s+days?\s+(?:a\s+week\s+|per\s+week\s+)?(?:in\s+(?:the\s+)?office|on-?site)\b",
    re.I,
)
_REMOTE_CUE_RE = re.compile(
    r"\b(100%\s+remote|fully\s+remote|remote\s+work|remote\s+position|work\s+from\s+home|work\s+remotely|remote)\b",
    re.I,
)

_US_VISA_W2_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("w2_only", re.compile(r"\bw-?2\b", re.I)),
    (
        "us_work_auth_or_visa",
        re.compile(
            r"\b(us\s+citizen(?:ship)?|u\.s\.\s+citizen(?:ship)?|usc\s+only|"
            r"green\s+card(?:\s+holder)?|gc\s+ead|h-?1b|opt\s+ead|cpt\b|tn\s+visa)\b",
            re.I,
        ),
    ),
    (
        "us_work_authorization",
        re.compile(
            r"\bauthorized\s+to\s+work\s+in\s+the\s+(?:us|u\.s\.|united\s+states)\b",
            re.I,
        ),
    ),
    (
        "us_residency_required",
        re.compile(
            r"\bmust\s+(?:reside|be\s+located|live)\s+in\s+the\s+(?:us|u\.s\.|united\s+states)\b"
            r"|\b(?:united\s+states\s+only|us\s+only|u\.s\.\s+only|usa\s+only|"
            r"us\s+residents?\s+only|us-based\s+only)\b",
            re.I,
        ),
    ),
]

_US_LOCATION_RE = re.compile(
    r"(?:,\s*(?:United States|USA|U\.S\.A\.|U\.S\.|US)\b"
    r"|,\s*(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY)(?:\s*,\s*United States|\s*$))",
    re.I,
)
_CANADA_ELIGIBLE_RE = re.compile(
    r"\b(canada|work\s+from\s+canada|north\s+america|canadian)\b", re.I
)


def normalize_company_name(name: str) -> str:
    """Normalize a company name for strict 1-per-company deduplication."""
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (name or "").lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return ""
    changed = True
    while changed:
        changed = False
        for suffix in _COMPANY_SUFFIXES:
            token = f" {suffix}"
            if cleaned.endswith(token):
                cleaned = cleaned[: -len(token)].strip()
                changed = True
                break
    return cleaned


def parse_applicant_count(text: str) -> int | None:
    """Parse LinkedIn applicant count strings like 'Over 200 applicants' or '42 applicants'."""
    if not text:
        return None
    m = _OVER_APPLICANTS_RE.search(text)
    if m:
        return int(m.group(1).replace(",", "")) + 1
    m = _PLUS_APPLICANTS_RE.search(text)
    if m:
        return int(m.group(1).replace(",", "")) + 1
    m = _FIRST_N_APPLICANTS_RE.search(text)
    if m:
        return int(m.group(1).replace(",", ""))
    m = _EXACT_APPLICANTS_RE.search(text)
    if m:
        return int(m.group(1).replace(",", ""))
    return None


def is_remote_posting(job: JobPosting, description: str = "") -> bool:
    """Determine if a posting is truly remote (not hybrid/onsite)."""
    desc = description or job.description or ""
    loc_and_title = f"{job.title} {job.location}"
    if _ONSITE_HYBRID_RE.search(loc_and_title):
        return False
    if _ONSITE_HYBRID_RE.search(desc):
        return False

    if job.is_remote:
        return True
    if _REMOTE_CUE_RE.search(loc_and_title):
        return True
    if re.search(
        r"\b(100%\s+remote|fully\s+remote|remote\s+work|remote\s+position|work\s+from\s+home)\b",
        desc,
        re.I,
    ):
        return True
    return False


def is_gta_location(
    location: str, description: str, gta_locations: list[str]
) -> bool:
    """Return True if the job is in the Greater Toronto Area (GTA)."""
    loc_lower = (location or "").lower().strip()
    for place in gta_locations:
        p = place.strip().lower()
        if p and re.search(rf"\b{re.escape(p)}\b", loc_lower):
            return True

    # If location is generic ("Canada", "Ontario, Canada", or blank), inspect description
    if loc_lower in {"", "canada", "ontario, canada", "ontario"}:
        desc_lower = (description or "").lower()
        for place in gta_locations:
            p = place.strip().lower()
            if p and re.search(rf"\b{re.escape(p)}\b", desc_lower):
                return True
    return False


def detect_us_visa_or_w2_restriction(
    location: str, description: str
) -> tuple[bool, list[str]]:
    """Detect US-only, W2, or US visa/work-authorization requirements."""
    reasons: list[str] = []
    combined = f"{location}\n{description}"

    for label, pattern in _US_VISA_W2_PATTERNS:
        if pattern.search(combined):
            reasons.append(f"filtered:us_visa_or_w2:{label}")

    if _US_LOCATION_RE.search(location or "") and not _CANADA_ELIGIBLE_RE.search(
        description or ""
    ):
        reasons.append(f"filtered:us_location:{location}")

    return bool(reasons), reasons


def evaluate_job_filters(
    job: JobPosting, filters_cfg: FiltersConfig, description: str = ""
) -> tuple[bool, list[str]]:
    """
    Evaluate deterministic job filters:
    1. Reject if applicant_count > max_applicants
    2. Reject if US visa / W2 / US-only restrictions apply
    3. Reject if hybrid/in-person outside GTA (remote allowed anywhere Canada-eligible)
    """
    desc = description or job.description or ""
    reasons: list[str] = []

    count = job.applicant_count
    if count is None:
        count = parse_applicant_count(desc)
    if count is not None and count > filters_cfg.max_applicants:
        reasons.append(
            f"filtered:too_many_applicants:{count}>{filters_cfg.max_applicants}"
        )

    if filters_cfg.block_us_visa_w2:
        us_blocked, us_reasons = detect_us_visa_or_w2_restriction(job.location, desc)
        if us_blocked:
            reasons.extend(us_reasons)

    if filters_cfg.require_gta_for_onsite_hybrid:
        if not is_remote_posting(job, desc):
            if not is_gta_location(job.location, desc, filters_cfg.gta_locations):
                reasons.append(
                    f"filtered:outside_gta_onsite_hybrid:{job.location or 'unspecified'}"
                )

    return len(reasons) == 0, reasons
