"""Safe RSS/Atom industry news fetcher for authentic LinkedIn post inspiration."""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

from app.security.sanitizer import sanitize_untrusted_text

logger = logging.getLogger(__name__)


@dataclass
class NewsItem:
    title: str
    link: str
    summary: str
    source: str


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _parse_feed_xml(xml_text: str, source_host: str, limit: int = 5) -> list[NewsItem]:
    items: list[NewsItem] = []
    root = ET.fromstring(xml_text)

    # Support RSS <item> and Atom <entry>
    entries = [el for el in root.iter() if _local_name(el.tag) in {"item", "entry"}]
    for entry in entries[:limit]:
        title = ""
        link = ""
        summary = ""
        for child in entry:
            name = _local_name(child.tag)
            if name == "title" and child.text:
                title = child.text.strip()
            elif name == "link":
                href = child.attrib.get("href", "").strip()
                link = href or (child.text.strip() if child.text else "")
            elif name in {"description", "summary", "content"} and child.text and not summary:
                summary = child.text.strip()

        clean_title, title_flags = sanitize_untrusted_text(title, max_chars=240)
        clean_summary, summary_flags = sanitize_untrusted_text(summary, max_chars=500)
        if title_flags or summary_flags:
            continue
        if clean_title:
            items.append(
                NewsItem(
                    title=clean_title,
                    link=link if link.startswith("https://") else "",
                    summary=clean_summary,
                    source=source_host,
                )
            )
    return items


def fetch_rss_topics(
    feed_urls: list[str],
    per_feed_limit: int = 4,
    timeout: float = 12.0,
) -> list[NewsItem]:
    """Fetch and sanitize recent industry topics from allowlisted HTTPS RSS/Atom feeds."""
    collected: list[NewsItem] = []
    headers = {"User-Agent": "AIApply-ResearchBot/0.1 (local-first)"}

    for url in feed_urls:
        parsed = urlparse((url or "").strip())
        if parsed.scheme != "https" or not parsed.hostname:
            continue
        try:
            with httpx.Client(timeout=timeout, follow_redirects=True) as client:
                resp = client.get(url, headers=headers)
                resp.raise_for_status()
            collected.extend(
                _parse_feed_xml(resp.text, parsed.hostname, limit=per_feed_limit)
            )
        except Exception as exc:
            logger.warning("RSS feed fetch failed for %s: %s", url, exc)
            continue

    return collected
