"""LinkedIn & multi-portal job fetcher backed by python-jobspy + polite guest details."""

from __future__ import annotations

import logging
import math
import re
import time
from typing import Any

import httpx
from bs4 import BeautifulSoup

from app.config import FiltersConfig, SearchConfig
from app.jobs.base import JobSource
from app.jobs.filters import (
    detect_us_visa_or_w2_restriction,
    is_gta_location,
    is_remote_posting,
    parse_applicant_count,
)
from app.models import JobPosting

logger = logging.getLogger(__name__)

_LINKEDIN_JOB_ID_RE = re.compile(r"(?:/jobs/view/|-)(\d{6,})(?:[/?#]|$)")


def _clean_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, float) and math.isnan(val):
        return ""
    text = str(val).strip()
    return "" if text.lower() == "nan" else text


def _clean_bool(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, float) and math.isnan(val):
        return False
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in {"true", "1", "yes"}


def _format_salary(row: dict[str, Any]) -> str:
    min_amt = row.get("min_amount")
    max_amt = row.get("max_amount")
    currency = _clean_str(row.get("currency")) or "USD"
    interval = _clean_str(row.get("interval")) or ""
    if min_amt is not None and not (isinstance(min_amt, float) and math.isnan(min_amt)):
        if max_amt is not None and not (isinstance(max_amt, float) and math.isnan(max_amt)):
            return f"{currency} {min_amt:,.0f} - {max_amt:,.0f} {interval}".strip()
        return f"{currency} {min_amt:,.0f}+ {interval}".strip()
    return ""


def fetch_linkedin_guest_details(
    job_url: str, timeout: float = 12.0
) -> tuple[str, int | None]:
    """
    Politely fetch a single LinkedIn public guest posting to retrieve its
    description and applicant count. Gracefully returns ("", None) on 429/errors.
    """
    m = _LINKEDIN_JOB_ID_RE.search(job_url or "")
    if not m:
        return "", None
    job_id = m.group(1)
    guest_url = f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/128.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            resp = client.get(guest_url, headers=headers)
            if resp.status_code != 200:
                return "", None
        soup = BeautifulSoup(resp.text, "html.parser")
        desc_div = soup.find("div", class_="show-more-less-html__markup")
        description = desc_div.get_text(separator="\n").strip() if desc_div else ""

        applicant_tag = soup.find(
            class_=re.compile(r"num-applicants__(?:caption|figure)")
        )
        applicant_text = (
            applicant_tag.get_text(" ", strip=True)
            if applicant_tag
            else soup.get_text(" ", strip=True)
        )
        applicant_count = parse_applicant_count(applicant_text)
        return description, applicant_count
    except Exception as exc:
        logger.debug("LinkedIn guest detail fetch failed for %s: %s", job_url, exc)
        return "", None


class JobSpySource(JobSource):
    """Fetches jobs from LinkedIn (and optional JobSpy boards) into JobPosting models."""

    def fetch_jobs(
        self,
        search_config: SearchConfig,
        filters_cfg: FiltersConfig | None = None,
    ) -> list[JobPosting]:
        from jobspy import scrape_jobs

        collected: list[JobPosting] = []
        seen_hashes: set[str] = set()

        for query in search_config.queries:
            try:
                df = scrape_jobs(
                    site_name=search_config.sites,
                    search_term=query.search_term,
                    location=query.location,
                    is_remote=query.is_remote,
                    results_wanted=query.results_wanted,
                    hours_old=query.hours_old,
                    country_indeed=search_config.country,
                    # Fetch cards first to avoid burning LinkedIn rate limits on non-matching cards
                    linkedin_fetch_description=False,
                )
            except Exception as exc:
                logger.warning(
                    "JobSpy query '%s' failed: %s", query.search_term, exc
                )
                continue

            if df is None or df.empty:
                continue

            for row in df.to_dict(orient="records"):
                job_url = _clean_str(row.get("job_url") or row.get("job_url_direct"))
                title = _clean_str(row.get("title"))
                if not job_url or not title:
                    continue

                posting = JobPosting(
                    external_id=_clean_str(row.get("id")),
                    source=_clean_str(row.get("site")) or "linkedin",
                    title=title,
                    company=_clean_str(row.get("company")),
                    location=_clean_str(row.get("location")),
                    is_remote=_clean_bool(row.get("is_remote")),
                    job_url=job_url,
                    description=_clean_str(row.get("description")),
                    salary_text=_format_salary(row),
                    posted_date=_clean_str(row.get("date_posted")),
                )
                if posting.dedupe_hash in seen_hashes:
                    continue
                seen_hashes.add(posting.dedupe_hash)

                # Pre-filter obvious non-GTA / US-only cards before polite detail fetch
                if filters_cfg is not None:
                    if filters_cfg.block_us_visa_w2:
                        us_blocked, _ = detect_us_visa_or_w2_restriction(
                            posting.location, posting.description
                        )
                        if us_blocked:
                            collected.append(posting)
                            continue
                    if (
                        filters_cfg.require_gta_for_onsite_hybrid
                        and not is_remote_posting(posting, posting.description)
                        and posting.location.strip().lower()
                        not in {"", "canada", "ontario, canada", "ontario"}
                        and not is_gta_location(
                            posting.location,
                            posting.description,
                            filters_cfg.gta_locations,
                        )
                    ):
                        collected.append(posting)
                        continue

                if (
                    search_config.linkedin_fetch_description
                    and posting.source == "linkedin"
                    and not posting.description
                ):
                    desc, app_count = fetch_linkedin_guest_details(posting.job_url)
                    if desc:
                        posting.description = desc
                    if app_count is not None:
                        posting.applicant_count = app_count
                    time.sleep(1.0)
                elif posting.applicant_count is None and posting.description:
                    posting.applicant_count = parse_applicant_count(posting.description)

                collected.append(posting)

        return collected
