"""Weighted scam, phishing, and sketchy-email detector for job postings."""

from __future__ import annotations

import re

from app.models import JobPosting, SecurityAuditResult
from app.security.sanitizer import sanitize_untrusted_text
from app.security.url_validator import URL_SHORTENERS, validate_job_url


# Critical (+60 each -> immediately blocks posting)
_OFF_PLATFORM_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("scam:telegram_contact", re.compile(r"\b(telegram|t\.me/|@\w+.*telegram)\b", re.I)),
    ("scam:whatsapp_contact", re.compile(r"\b(whatsapp|wa\.me/)\b", re.I)),
    ("scam:signal_app", re.compile(r"\b(signal\s+messenger|contact\s+via\s+signal)\b", re.I)),
]

_FINANCIAL_SCAM_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("scam:pay_for_training", re.compile(r"\b(pay\s+for\s+training|training\s+fee|registration\s+fee|refundable\s+deposit)\b", re.I)),
    ("scam:equipment_check", re.compile(r"\b(equipment\s+check|mobile\s+deposit\s+check|purchase\s+your\s+own\s+equipment\s+from\s+our\s+vendor)\b", re.I)),
    ("scam:crypto_wire", re.compile(r"\b(wire\s+transfer|western\s+union|cashapp|zelle|venmo|crypto\s+wallet|usdt|bitcoin\s+payment)\b", re.I)),
    ("scam:reshipping", re.compile(r"\b(package\s+reshipping|reship\s+packages|parcel\s+inspection\s+from\s+home)\b", re.I)),
]

_PERSONAL_EMAIL_RE = re.compile(
    r"[a-zA-Z0-9._%+-]+@(?:gmail|yahoo|hotmail|outlook|live|aol|proton|protonmail|mail|yandex|gmx|icloud)\.(?:com|net|me|ru|org)\b",
    re.I,
)

_EMBEDDED_SHORTENER_RE = re.compile(
    r"https?://(?:" + "|".join(re.escape(d) for d in sorted(URL_SHORTENERS)) + r")/\S+",
    re.I,
)

_MALICIOUS_URL_FLAGS = {
    "url_shortener_blocked",
    "url_punycode_homograph_risk",
    "url_ip_literal_forbidden",
    "url_contains_userinfo",
    "url_localhost_forbidden",
}


def audit_job_posting(
    job: JobPosting,
    allowlisted_domains: list[str],
    max_jd_chars: int = 12000,
    block_personal_email_contacts: bool = True,
) -> tuple[SecurityAuditResult, str]:
    """
    Audit a scraped job posting for sketchy URLs, scam signals, personal email
    traps, and prompt-injection payloads.

    Returns (SecurityAuditResult, sanitized_description).
    """
    flags: list[str] = []
    risk_score = 0

    url_ok, sanitized_url, url_flags = validate_job_url(job.job_url, allowlisted_domains)
    flags.extend(url_flags)

    if not url_ok:
        is_critical_url = any(
            flag.split(":")[0] in _MALICIOUS_URL_FLAGS or flag.startswith("url_non_https_scheme:javascript") or flag.startswith("url_non_https_scheme:data")
            for flag in url_flags
        )
        risk_score += 65 if is_critical_url else 35

    sanitized_desc, injection_flags = sanitize_untrusted_text(
        job.description, max_chars=max_jd_chars
    )
    injection_detected = bool(injection_flags)
    if injection_flags:
        flags.extend(injection_flags)
        risk_score += 40

    combined_text = f"{job.title}\n{job.company}\n{sanitized_desc}"

    for label, pattern in _OFF_PLATFORM_PATTERNS:
        if pattern.search(combined_text):
            flags.append(label)
            risk_score += 60

    for label, pattern in _FINANCIAL_SCAM_PATTERNS:
        if pattern.search(combined_text):
            flags.append(label)
            risk_score += 60

    if block_personal_email_contacts:
        personal_emails = sorted(set(_PERSONAL_EMAIL_RE.findall(combined_text)))
        if personal_emails:
            flags.append(f"scam:personal_email_contact:{','.join(personal_emails[:3])}")
            risk_score += 35

    if _EMBEDDED_SHORTENER_RE.search(sanitized_desc):
        flags.append("scam:embedded_shortened_url")
        risk_score += 35

    if not (job.company or "").strip():
        flags.append("warn:missing_company_name")
        risk_score += 20

    capped_score = min(100, risk_score)
    if capped_score >= 60:
        status = "blocked"
    elif capped_score >= 25:
        status = "warn"
    else:
        status = "safe"

    return (
        SecurityAuditResult(
            status=status,
            risk_score=capped_score,
            flags=flags,
            sanitized_url=sanitized_url,
            injection_detected=injection_detected,
        ),
        sanitized_desc,
    )
