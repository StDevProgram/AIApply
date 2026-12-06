"""HTML + Playwright Chromium ATS PDF renderer."""

from __future__ import annotations

import logging
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.models import TailoredResumeData

logger = logging.getLogger(__name__)

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


def render_resume_html(resume: TailoredResumeData) -> str:
    """Render TailoredResumeData into self-contained ATS-friendly HTML."""
    env = Environment(
        loader=FileSystemLoader(str(_TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
    )
    template = env.get_template("ats_resume.html")
    return template.render(resume=resume)


def render_resume_pdf(
    resume: TailoredResumeData,
    pdf_path: Path,
    html_path: Path | None = None,
) -> Path | None:
    """
    Render the tailored resume to a selectable-text PDF using headless Chromium.

    Always writes html_path if provided; returns pdf_path on success or None if
    Playwright Chromium fails so callers can gracefully fall back to Markdown/HTML.
    """
    html = render_resume_html(resume)
    pdf_path = Path(pdf_path)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)

    if html_path is not None:
        html_path = Path(html_path)
        html_path.parent.mkdir(parents=True, exist_ok=True)
        html_path.write_text(html, encoding="utf-8")

    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.set_content(html, wait_until="load")
                page.pdf(
                    path=str(pdf_path),
                    format="Letter",
                    print_background=True,
                    margin={
                        "top": "0.45in",
                        "right": "0.5in",
                        "bottom": "0.45in",
                        "left": "0.5in",
                    },
                )
            finally:
                browser.close()
        return pdf_path
    except Exception as exc:
        logger.warning("Playwright PDF rendering failed (%s); keeping HTML/MD fallback.", exc)
        return None
