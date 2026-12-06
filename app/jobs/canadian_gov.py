"""Canadian Federal (GC Jobs) and GTA Municipal government recruitment fetchers."""

from __future__ import annotations

import logging
import re
import time
from urllib.parse import quote_plus, urljoin

from bs4 import BeautifulSoup

from app.config import GovPortalConfig, SearchConfig
from app.jobs.base import JobSource
from app.models import JobPosting

logger = logging.getLogger(__name__)

_GC_FIELD_LABELS = {
    "closing date:",
    "apply",
    "reference number",
    "selection process number",
    "location",
    "salary",
    "level",
    "who can apply",
    "organization information",
    "on this page",
}


def parse_gc_job_detail_html(html: str, url: str) -> JobPosting | None:
    """Parse a Federal GC Jobs (page1800?poster=...) HTML page into a JobPosting."""
    if not html:
        return None
    soup = BeautifulSoup(html, "html.parser")
    main = soup.find("main") or soup
    h1 = main.find("h1")
    if not h1:
        return None
    title = h1.get_text(" ", strip=True)
    if not title:
        return None

    raw_text = main.get_text("\n", strip=True).replace("\xa0", " ")
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in raw_text.splitlines()]
    lines = [ln for ln in lines if ln]

    department = ""
    location_parts: list[str] = []
    salary = ""

    # Department normally appears immediately after the h1 title line
    try:
        title_idx = next(i for i, ln in enumerate(lines) if ln == title)
    except StopIteration:
        title_idx = 0

    if title_idx + 1 < len(lines):
        cand = lines[title_idx + 1]
        if cand.lower() not in _GC_FIELD_LABELS:
            department = cand

    i = 0
    while i < len(lines):
        low = lines[i].lower()
        if low == "location":
            j = i + 1
            while j < len(lines) and lines[j].lower() not in _GC_FIELD_LABELS:
                location_parts.append(lines[j])
                j += 1
            i = j
            continue
        if low == "salary" and i + 1 < len(lines):
            if lines[i + 1].lower() not in _GC_FIELD_LABELS:
                salary = lines[i + 1]
        i += 1

    location = ", ".join(location_parts).strip()
    is_remote = bool(
        re.search(
            r"\b(telework|virtual|remote|various locations|anywhere in canada)\b",
            f"{location}\n{raw_text}",
            re.I,
        )
    )

    return JobPosting(
        source="gov_canada_federal",
        title=title,
        company=department or "Government of Canada",
        location=location,
        is_remote=is_remote,
        job_url=url,
        description=raw_text,
        salary_text=salary,
        applicant_count=None,
    )


def parse_successfactors_search_html(
    html: str, base_url: str
) -> list[tuple[str, str]]:
    """Parse City of Toronto / Mississauga SuccessFactors search links."""
    if not html:
        return []
    soup = BeautifulSoup(html, "html.parser")
    seen: set[str] = set()
    results: list[tuple[str, str]] = []
    for a in soup.select("a.jobTitle-link"):
        href = (a.get("href") or "").strip()
        title = a.get_text(" ", strip=True)
        if not href or not title:
            continue
        full_url = urljoin(base_url, href)
        if full_url not in seen:
            seen.add(full_url)
            results.append((title, full_url))
    return results


def parse_successfactors_detail_html(html: str) -> str:
    """Extract clean job description text from SuccessFactors job pages."""
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    node = soup.select_one(".jobdescription, [itemprop='description'], main")
    if not node:
        return ""
    return node.get_text("\n", strip=True)


def fetch_gc_jobs(gov_cfg: GovPortalConfig) -> list[JobPosting]:
    """Fetch public Federal Government (GC Jobs) postings politely."""
    if not gov_cfg.gc_jobs_enabled or not gov_cfg.gc_jobs_queries:
        return []

    from curl_cffi import requests as creq
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
    from playwright.sync_api import sync_playwright

    poster_urls: list[str] = []
    seen_urls: set[str] = set()
    base = "https://emploisfp-psjobs.cfp-psc.gc.ca"

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                for q in gov_cfg.gc_jobs_queries:
                    search_url = (
                        f"{base}/psrs-srfp/applicant/page2440"
                        f"?tab=1&title={quote_plus(q)}"
                    )
                    try:
                        page.goto(search_url, wait_until="domcontentloaded", timeout=20000)
                        try:
                            page.wait_for_selector(
                                'a[href*="page1800?poster="]', timeout=5000
                            )
                        except PlaywrightTimeoutError:
                            continue

                        links = page.locator('a[href*="page1800?poster="]').all()
                        count_for_query = 0
                        for link in links:
                            if count_for_query >= gov_cfg.gc_jobs_max_per_query:
                                break
                            href = (link.get_attribute("href") or "").strip()
                            if not href:
                                continue
                            # Strip ;jsessionid=... for canonical shareable URL
                            clean_href = re.sub(r";jsessionid=[^?]+", "", href)
                            full_url = urljoin(base, clean_href)
                            if full_url not in seen_urls:
                                seen_urls.add(full_url)
                                poster_urls.append(full_url)
                                count_for_query += 1
                    except Exception as exc:
                        logger.warning("GC Jobs query '%s' failed: %s", q, exc)
            finally:
                browser.close()
    except Exception as exc:
        logger.warning("GC Jobs Playwright search failed: %s", exc)
        return []

    postings: list[JobPosting] = []
    session = creq.Session(impersonate="chrome")
    for url in poster_urls:
        try:
            resp = session.get(url, timeout=15)
            if resp.status_code != 200:
                continue
            posting = parse_gc_job_detail_html(resp.text, url)
            if posting:
                postings.append(posting)
            time.sleep(0.6)
        except Exception as exc:
            logger.debug("GC Jobs detail fetch failed for %s: %s", url, exc)
    return postings


def fetch_municipal_gov_jobs(gov_cfg: GovPortalConfig) -> list[JobPosting]:
    """Fetch GTA municipal jobs (City of Toronto, City of Mississauga)."""
    if not gov_cfg.municipal_portals or not gov_cfg.municipal_keywords:
        return []

    from curl_cffi import requests as creq

    session = creq.Session(impersonate="chrome")
    candidate_links: list[tuple[str, str, str, str]] = []
    seen_urls: set[str] = set()

    for portal in gov_cfg.municipal_portals:
        for kw in gov_cfg.municipal_keywords:
            search_url = f"{portal.search_url.rstrip('/')}?q={quote_plus(kw)}"
            try:
                resp = session.get(search_url, timeout=15)
                if resp.status_code != 200:
                    continue
                for title, full_url in parse_successfactors_search_html(
                    resp.text, portal.search_url
                ):
                    if full_url not in seen_urls:
                        seen_urls.add(full_url)
                        candidate_links.append(
                            (title, full_url, portal.name, portal.default_location)
                        )
            except Exception as exc:
                logger.warning(
                    "Municipal portal '%s' query '%s' failed: %s",
                    portal.name,
                    kw,
                    exc,
                )

    postings: list[JobPosting] = []
    for title, full_url, org_name, default_loc in candidate_links:
        try:
            resp = session.get(full_url, timeout=15)
            desc = (
                parse_successfactors_detail_html(resp.text)
                if resp.status_code == 200
                else ""
            )
            low_desc = desc.lower()
            is_remote = bool(
                ("fully remote" in low_desc or "100% remote" in low_desc)
                and "hybrid" not in low_desc
            )
            postings.append(
                JobPosting(
                    source="gov_municipal_gta",
                    title=title,
                    company=org_name,
                    location=default_loc,
                    is_remote=is_remote,
                    job_url=full_url,
                    description=desc,
                    applicant_count=None,
                )
            )
            time.sleep(0.5)
        except Exception as exc:
            logger.debug("Municipal detail fetch failed for %s: %s", full_url, exc)
    return postings


class CanadianGovSource(JobSource):
    """Combined source for Canadian Federal (GC Jobs) and GTA Municipal portals."""

    def __init__(self, gov_config: GovPortalConfig | None = None) -> None:
        self.gov_config = gov_config or GovPortalConfig()

    def fetch_jobs(self, search_config: SearchConfig) -> list[JobPosting]:
        if not self.gov_config.enabled:
            return []

        collected: list[JobPosting] = []
        seen_hashes: set[str] = set()

        for fetcher in (fetch_gc_jobs, fetch_municipal_gov_jobs):
            try:
                batch = fetcher(self.gov_config)
            except Exception as exc:
                logger.warning("Government fetcher failed: %s", exc)
                batch = []
            for posting in batch:
                if posting.dedupe_hash not in seen_hashes:
                    seen_hashes.add(posting.dedupe_hash)
                    collected.append(posting)
        return collected


def get_canadian_gov_portal_links() -> list[dict[str, str]]:
    """Return official Canadian Federal, Ontario Provincial, and GTA Municipal portals."""
    return [
        {
            "name": "Government of Canada (GC Jobs)",
            "url": "https://emploisfp-psjobs.cfp-psc.gc.ca/psrs-srfp/applicant/page2440?tab=1",
            "mode": "Auto-scanned (Federal)",
        },
        {
            "name": "Ontario Public Service (GO Jobs)",
            "url": "https://www.gojobs.gov.on.ca/Search.aspx",
            "mode": "Manual browse (hCaptcha-protected) — paste matches below",
        },
        {
            "name": "Job Bank Canada",
            "url": "https://www.jobbank.gc.ca/jobsearch/",
            "mode": "Manual browse — paste matches below",
        },
        {
            "name": "City of Toronto Jobs",
            "url": "https://jobs.toronto.ca/jobsatcity/search/",
            "mode": "Auto-scanned (GTA Municipal)",
        },
        {
            "name": "City of Mississauga Jobs",
            "url": "https://jobs.mississauga.ca/search/",
            "mode": "Auto-scanned (GTA Municipal)",
        },
    ]
