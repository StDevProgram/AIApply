"""Strict URL allowlist and phishing/shortener validator for job apply links."""

from __future__ import annotations

import ipaddress
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse


URL_SHORTENERS = {
    "bit.ly",
    "tinyurl.com",
    "t.co",
    "rb.gy",
    "cutt.ly",
    "ow.ly",
    "is.gd",
    "shorturl.at",
    "linktr.ee",
    "goo.gl",
    "buff.ly",
    "rebrand.ly",
    "tiny.cc",
    "lnkd.in",
}

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "refId",
    "trackingId",
    "trk",
    "trkInfo",
    "eBP",
}


def _host_matches_allowlist(hostname: str, allowlisted_domains: list[str]) -> bool:
    host = hostname.lower().rstrip(".")
    for allowed in allowlisted_domains:
        domain = allowed.strip().lower().lstrip(".")
        if not domain:
            continue
        if host == domain or host.endswith(f".{domain}"):
            return True
    return False


def validate_job_url(
    url: str, allowlisted_domains: list[str]
) -> tuple[bool, str | None, list[str]]:
    """
    Validate an external job URL against security and domain allowlist rules.

    Returns (is_valid, sanitized_url_or_none, list_of_flags).
    """
    flags: list[str] = []
    raw = (url or "").strip()
    if not raw:
        return False, None, ["url_missing"]

    try:
        parsed = urlparse(raw)
    except ValueError:
        return False, None, ["url_unparseable"]

    scheme = (parsed.scheme or "").lower()
    if scheme != "https":
        flags.append(f"url_non_https_scheme:{scheme or 'none'}")
        return False, None, flags

    if not parsed.netloc:
        return False, None, ["url_missing_host"]

    if "@" in parsed.netloc or parsed.username or parsed.password:
        flags.append("url_contains_userinfo")
        return False, None, flags

    hostname = (parsed.hostname or "").lower().strip()
    if not hostname:
        return False, None, ["url_missing_hostname"]

    if hostname in {"localhost", "127.0.0.1", "0.0.0.0"} or hostname.endswith(".local"):
        flags.append("url_localhost_forbidden")
        return False, None, flags

    # Reject raw IPv4 / IPv6 literals
    try:
        ipaddress.ip_address(hostname)
        flags.append("url_ip_literal_forbidden")
        return False, None, flags
    except ValueError:
        pass

    # Reject IDN / Punycode lookalike domains
    if "xn--" in hostname:
        flags.append("url_punycode_homograph_risk")
        return False, None, flags

    # Reject URL shorteners
    if _host_matches_allowlist(hostname, list(URL_SHORTENERS)):
        flags.append(f"url_shortener_blocked:{hostname}")
        return False, None, flags

    # Check against allowlisted job boards / ATS domains
    if not _host_matches_allowlist(hostname, allowlisted_domains):
        flags.append(f"url_domain_not_allowlisted:{hostname}")
        return False, None, flags

    # Strip noisy tracking query params while preserving essential job IDs
    filtered_query = [
        (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k not in TRACKING_PARAMS
    ]
    cleaned = urlunparse(
        (
            "https",
            parsed.netloc.lower(),
            parsed.path or "/",
            "",
            urlencode(filtered_query),
            "",
        )
    )
    return True, cleaned, flags
