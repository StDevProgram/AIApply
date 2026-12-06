"""Helpers for discovering and ingesting individual LinkedIn recruiter hiring posts."""

from __future__ import annotations

from urllib.parse import quote_plus

from app.models import JobPosting, RecruiterPostInput


def build_recruiter_hiring_search_links(keywords: list[str]) -> list[dict[str, str]]:
    """
    Build safe public LinkedIn Content Search URLs targeting individual recruiter
    hiring posts (past week, sorted by date posted) for GTA & Remote Canada.
    """
    links: list[dict[str, str]] = []
    for kw in keywords:
        term = (kw or "").strip()
        if not term:
            continue
        query = f'"hiring" "{term}" (Toronto OR GTA OR "Remote Canada")'
        encoded = quote_plus(query)
        url = (
            f"https://www.linkedin.com/search/results/content/"
            f'?keywords={encoded}&datePosted=%22past-week%22&sortBy=%22date_posted%22'
        )
        links.append({"keyword": term, "url": url})
    return links


def recruiter_post_to_job_posting(item: RecruiterPostInput) -> JobPosting:
    """Convert an ingested individual recruiter post into a normalized JobPosting."""
    author = (item.author_name or "").strip()
    company = (item.company or "").strip() or (
        f"Recruiter: {author}" if author else "LinkedIn Recruiter Post"
    )
    prefix = f"[Recruiter Post by {author}] " if author else "[Recruiter Post] "
    description = f"{prefix}{item.post_text.strip()}".strip()
    return JobPosting(
        source="linkedin_recruiter_post",
        title=item.title.strip(),
        company=company,
        location=item.location.strip(),
        is_remote=bool(item.is_remote),
        job_url=item.post_url.strip(),
        description=description,
        applicant_count=None,
    )
