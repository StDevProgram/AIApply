"""End-to-end orchestration pipelines for job scanning and LinkedIn drafting."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from app.config import Settings
from app.db import Database
from app.emailer.sender import send_job_action_email, send_linkedin_digest_email
from app.jobs.base import JobSource
from app.jobs.canadian_gov import CanadianGovSource
from app.jobs.filters import evaluate_job_filters, normalize_company_name
from app.jobs.linkedin_jobspy import JobSpySource
from app.jobs.scorer import evaluate_job
from app.linkedin.content_agent import (
    build_safe_engagement_search_links,
    draft_original_posts,
    generate_profile_seo_report,
)
from app.linkedin.news_fetcher import fetch_rss_topics
from app.llm.base import LLMProvider
from app.llm.factory import get_llm_provider
from app.models import ProfileSEOReport
from app.resume.pdf_renderer import render_resume_pdf
from app.resume.tailor import format_resume_markdown, tailor_resume
from app.security.scam_detector import audit_job_posting

logger = logging.getLogger(__name__)


def _slugify(text: str, max_len: int = 50) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return (slug[:max_len] or "job").strip("-")


@dataclass
class ScanSummary:
    fetched: int = 0
    skipped_duplicates: int = 0
    quarantined: int = 0
    filtered_out: int = 0
    scored: int = 0
    tailored: int = 0
    emailed: int = 0
    errors: list[str] = field(default_factory=list)


def run_job_scan_pipeline(
    settings: Settings,
    db: Database | None = None,
    job_source: JobSource | None = None,
    llm: LLMProvider | None = None,
    dry_run: bool = False,
    send_emails: bool = True,
    email_sender=send_job_action_email,
) -> ScanSummary:
    """
    Run the human-in-the-loop job discovery, security audit, scoring,
    resume tailoring, PDF rendering, and send-only email notification pipeline.
    """
    settings.ensure_directories()
    database = db or Database(settings.db_path)
    source = job_source or JobSpySource()
    master_resume_md = settings.load_master_resume()

    summary = ScanSummary()
    if isinstance(source, JobSpySource):
        postings = source.fetch_jobs(
            settings.yaml_config.search,
            filters_cfg=settings.yaml_config.filters,
        )
    else:
        postings = source.fetch_jobs(settings.yaml_config.search)

    if job_source is None and settings.yaml_config.government.enabled:
        gov_postings = CanadianGovSource(settings.yaml_config.government).fetch_jobs(
            settings.yaml_config.search
        )
        seen_hashes = {p.dedupe_hash for p in postings}
        for gp in gov_postings:
            if gp.dedupe_hash not in seen_hashes:
                seen_hashes.add(gp.dedupe_hash)
                postings.append(gp)

    summary.fetched = len(postings)

    if not postings:
        return summary

    llm_client = llm or get_llm_provider(settings)
    tailored_count = 0
    sec_cfg = settings.yaml_config.security
    scoring_cfg = settings.yaml_config.scoring
    filters_cfg = settings.yaml_config.filters
    company_counts = database.get_recently_tailored_companies(
        days=filters_cfg.company_cooldown_days
    )

    for job in postings:
        existing = database.get_job_by_hash(job.dedupe_hash)
        if existing:
            summary.skipped_duplicates += 1
            continue

        audit, sanitized_desc = audit_job_posting(
            job=job,
            allowlisted_domains=sec_cfg.allowlisted_domains,
            max_jd_chars=sec_cfg.max_jd_chars,
            block_personal_email_contacts=sec_cfg.block_personal_email_contacts,
        )

        if audit.status == "blocked":
            job_id = database.upsert_job(
                job=job,
                audit=audit,
                description_sanitized=sanitized_desc,
                status="quarantined",
            )
            database.log_event(
                event_type="job_quarantined",
                entity_type="job",
                entity_id=job_id,
                details={
                    "title": job.title,
                    "company": job.company,
                    "risk_score": audit.risk_score,
                    "flags": audit.flags,
                },
            )
            summary.quarantined += 1
            continue

        passed_filters, filter_reasons = evaluate_job_filters(
            job=job, filters_cfg=filters_cfg, description=sanitized_desc
        )
        if not passed_filters:
            job_id = database.upsert_job(
                job=job,
                audit=audit,
                description_sanitized=sanitized_desc,
                status="skipped",
            )
            database.log_event(
                event_type="job_filtered_out",
                entity_type="job",
                entity_id=job_id,
                details={
                    "title": job.title,
                    "company": job.company,
                    "reasons": filter_reasons,
                },
            )
            summary.filtered_out += 1
            continue

        try:
            evaluation = evaluate_job(
                llm=llm_client,
                master_resume_md=master_resume_md,
                job=job,
                sanitized_description=sanitized_desc,
            )
            summary.scored += 1
        except Exception as exc:
            logger.exception("Failed scoring job '%s': %s", job.title, exc)
            summary.errors.append(f"Score error for {job.title}: {exc}")
            database.upsert_job(
                job=job,
                audit=audit,
                description_sanitized=sanitized_desc,
                status="pending_review",
            )
            continue

        md_path: Path | None = None
        pdf_path: Path | None = None
        cover_note: str | None = None
        tailored_data = None

        norm_co = normalize_company_name(job.company)
        company_ok = (
            not norm_co
            or company_counts.get(norm_co, 0) < scoring_cfg.max_per_company
        )
        should_tailor = (
            evaluation.overall_score >= scoring_cfg.min_apply_score
            and tailored_count < scoring_cfg.max_tailor_per_run
            and company_ok
        )

        if should_tailor:
            try:
                tailored_data = tailor_resume(
                    llm=llm_client,
                    master_resume_md=master_resume_md,
                    job=job,
                    sanitized_description=sanitized_desc,
                    evaluation=evaluation,
                )
                cover_note = tailored_data.cover_note
                base_name = f"{_slugify(job.company)}-{_slugify(job.title)}-{job.dedupe_hash[:8]}"
                md_path = settings.resumes_dir / f"{base_name}.md"
                html_path = settings.resumes_dir / f"{base_name}.html"
                pdf_target = settings.resumes_dir / f"{base_name}.pdf"

                md_path.write_text(
                    format_resume_markdown(tailored_data), encoding="utf-8"
                )
                pdf_path = render_resume_pdf(
                    tailored_data, pdf_path=pdf_target, html_path=html_path
                )
                tailored_count += 1
                summary.tailored += 1
                if norm_co:
                    company_counts[norm_co] = company_counts.get(norm_co, 0) + 1
            except Exception as exc:
                logger.exception("Failed tailoring resume for '%s': %s", job.title, exc)
                summary.errors.append(f"Tailor error for {job.title}: {exc}")

        initial_status = (
            "pending_review" if evaluation.overall_score >= 3.0 else "skipped"
        )
        job_id = database.upsert_job(
            job=job,
            audit=audit,
            description_sanitized=sanitized_desc,
            evaluation=evaluation,
            status=initial_status,
            resume_md_path=str(md_path) if md_path else None,
            resume_pdf_path=str(pdf_path) if pdf_path else None,
            cover_note=cover_note,
        )

        if (
            tailored_data is not None
            and send_emails
            and not dry_run
            and settings.user_email
        ):
            try:
                email_sender(
                    settings=settings,
                    job_id=job_id,
                    job=job,
                    audit=audit,
                    evaluation=evaluation,
                    tailored=tailored_data,
                    pdf_path=pdf_path,
                    md_path=md_path,
                )
                database.mark_job_emailed(job_id)
                database.log_event(
                    event_type="job_action_email_sent",
                    entity_type="job",
                    entity_id=job_id,
                    details={"title": job.title, "score": evaluation.overall_score},
                )
                summary.emailed += 1
            except Exception as exc:
                logger.exception("Failed sending action email for '%s': %s", job.title, exc)
                summary.errors.append(f"Email error for {job.title}: {exc}")

    return summary


def run_linkedin_draft_pipeline(
    settings: Settings,
    db: Database | None = None,
    llm: LLMProvider | None = None,
    send_emails: bool = True,
    email_sender=send_linkedin_digest_email,
) -> list[int]:
    """
    Generate original LinkedIn post drafts from allowlisted industry RSS topics
    and email a human-approval digest (NEVER auto-publishes).
    """
    settings.ensure_directories()
    database = db or Database(settings.db_path)
    llm_client = llm or get_llm_provider(settings)
    master_resume_md = settings.load_master_resume()
    voice_md = settings.load_linkedin_voice()
    li_cfg = settings.yaml_config.linkedin_content

    news_items = fetch_rss_topics(li_cfg.rss_feeds)
    drafts = draft_original_posts(
        llm=llm_client,
        master_resume_md=master_resume_md,
        voice_md=voice_md,
        news_items=news_items,
        count=li_cfg.posts_per_run,
    )

    saved_pairs: list[tuple[int, object]] = []
    draft_ids: list[int] = []
    for draft in drafts:
        draft_id = database.create_linkedin_draft(draft=draft, draft_type="post")
        draft_ids.append(draft_id)
        saved_pairs.append((draft_id, draft))
        database.log_event(
            event_type="linkedin_draft_created",
            entity_type="linkedin_draft",
            entity_id=draft_id,
            details={"title": draft.title},
        )

    search_links = build_safe_engagement_search_links(li_cfg.target_keywords)
    if saved_pairs and send_emails and settings.user_email:
        email_sender(settings=settings, drafts=saved_pairs, search_links=search_links)
        for did in draft_ids:
            database.mark_linkedin_draft_emailed(did)
        database.log_event(
            event_type="linkedin_digest_emailed",
            entity_type="linkedin_draft",
            details={"count": len(draft_ids)},
        )

    return draft_ids


def run_profile_seo_pipeline(
    settings: Settings,
    db: Database | None = None,
    llm: LLMProvider | None = None,
) -> ProfileSEOReport:
    """Analyze matched jobs in SQLite and save a LinkedIn Recruiter SEO report."""
    settings.ensure_directories()
    database = db or Database(settings.db_path)
    llm_client = llm or get_llm_provider(settings)
    master_resume_md = settings.load_master_resume()
    voice_md = settings.load_linkedin_voice()

    high_scoring_jobs = database.list_jobs(min_score=3.5, limit=15)
    report = generate_profile_seo_report(
        llm=llm_client,
        master_resume_md=master_resume_md,
        voice_md=voice_md,
        high_scoring_jobs=high_scoring_jobs,
    )
    report_id = database.save_profile_seo_report(report)
    database.log_event(
        event_type="profile_seo_generated",
        entity_type="profile_seo_report",
        entity_id=report_id,
        details={"jobs_analyzed": len(high_scoring_jobs)},
    )
    return report
