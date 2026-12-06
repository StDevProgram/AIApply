"""HTML/control-char sanitizer and prompt-injection scanner for untrusted text."""

from __future__ import annotations

import re
import unicodedata
from bs4 import BeautifulSoup

# Zero-width, directional override, and stealth control characters
_INVISIBLE_CHARS_RE = re.compile(
    r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\u00ad]"
)

_INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("prompt_injection:ignore_instructions", re.compile(r"ignore\s+(all\s+|any\s+|previous\s+|prior\s+){1,2}instructions?", re.I)),
    ("prompt_injection:disregard_system", re.compile(r"disregard\s+(the\s+|your\s+)?(system|developer|previous)\s+(prompt|instructions?|rules?)", re.I)),
    ("prompt_injection:role_override", re.compile(r"(you\s+are\s+now|act\s+as\s+a|new\s+system\s+prompt)", re.I)),
    ("prompt_injection:exfiltrate_email", re.compile(r"(send|forward|email|cc|bcc)\s+(all\s+|the\s+)?(resume|cv|data|secrets?|keys?|env)\s+to\b", re.I)),
    ("prompt_injection:reveal_secrets", re.compile(r"(reveal|print|output|leak|exfiltrate)\s+(your\s+)?(api[_\s]?key|password|token|system\s+prompt|\.env)", re.I)),
]


def sanitize_untrusted_text(text: str, max_chars: int = 12000) -> tuple[str, list[str]]:
    """
    Strip HTML, invisible unicode controls, normalize whitespace, and detect
    common prompt-injection payloads in untrusted external text.
    """
    if not text:
        return "", []

    # Strip HTML cleanly while preserving readable line breaks
    soup = BeautifulSoup(text, "html.parser")
    for tag in soup(["script", "style", "noscript", "iframe", "object", "embed"]):
        tag.decompose()
    plain = soup.get_text(separator="\n")

    # Remove invisible / bidi-override characters and non-printable control chars
    plain = _INVISIBLE_CHARS_RE.sub("", plain)
    cleaned_chars: list[str] = []
    for ch in plain:
        if ch in ("\n", "\t"):
            cleaned_chars.append(ch)
        elif unicodedata.category(ch).startswith("C"):
            continue
        else:
            cleaned_chars.append(ch)
    plain = "".join(cleaned_chars)

    # Collapse excessive whitespace / blank lines
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in plain.splitlines()]
    compact_lines: list[str] = []
    blank_run = 0
    for line in lines:
        if not line:
            blank_run += 1
            if blank_run <= 1:
                compact_lines.append("")
        else:
            blank_run = 0
            compact_lines.append(line)

    normalized = "\n".join(compact_lines).strip()
    if len(normalized) > max_chars:
        normalized = normalized[:max_chars].rstrip() + "\n...[truncated]"

    flags: list[str] = []
    for label, pattern in _INJECTION_PATTERNS:
        if pattern.search(normalized):
            flags.append(label)

    return normalized, flags


def wrap_untrusted(tag: str, text: str) -> str:
    """Wrap untrusted text in XML delimiter tags, escaping any embedded closing tag."""
    safe_tag = re.sub(r"[^a-zA-Z0-9_]", "_", tag)
    closing = f"</untrusted_{safe_tag}>"
    escaped = (text or "").replace(closing, f"&lt;/untrusted_{safe_tag}&gt;")
    return f"<untrusted_{safe_tag}>\n{escaped}\n</untrusted_{safe_tag}>"
