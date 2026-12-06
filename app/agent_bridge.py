"""JSON queue bridge for Antigravity Chat Mode (zero external API keys)."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from app.config import Settings
from app.db import Database
from app.emailer.sender import send_job_action_email, send_linkedin_digest_email
from app.jobs.base import JobSource
from app.jobs.canadian_gov import CanadianGovSource
from app.jobs.filters import evaluate_job_filters, normalize_company_name
from app.jobs.linkedin_jobspy import JobSpySource
from app.jobs.recruiter_posts import recruiter_post_to_job_posting
from app.linkedin.content_agent import build_safe_engagement_search_links
from app.linkedin.news_fetcher import fetch_rss_topics
from app.models import (
    JobEvaluation,
    JobPosting,
    LinkedInPostDraftBatch,
    ProfileSEOReport,
    RecruiterPostInput,
    SecurityAuditResult,
    TailoredResumeData,
)
from app.resume.pdf_renderer import render_resume_pdf
from app.resume.tailor import format_resume_markdown
from app.security.scam_detector import audit_job_posting

logger = logging.getLogger(__name__)


def _slugify(text: str, max_len: int = 50) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return (slug[:max_len] or "job").strip("-")


def _is_real_email_configured(user_email: str) -> bool:
    cleaned = (user_email or "").strip().lower()
    return bool(cleaned) and cleaned != "you@example.com"


class AgentEvaluationItem(BaseModel):
    job_id: int
    evaluation: JobEvaluation


class AgentResumeItem(BaseModel):
    job_id: int
    resume: TailoredResumeData


def _write_pending_jobs_queue(settings: Settings, database: Database) -> tuple[int, Path]:
    unscored = database.list_unscored_safe_jobs(limit=100)
    queue_payload = [
        {
            "job_id": row["id"],
            "title": row["title"],
            "company": row["company"],
            "location": row["location"],
            "is_remote": row["is_remote"],
            "source": row["source"],
            "applicant_count": row.get("applicant_count"),
            "security_status": row["security_status"],
            "security_flags": row["security_flags"],
            "description_sanitized": row["description_sanitized"],
        }
        for row in unscored
    ]
    queue_path = settings.agent_queue_dir / "pending_jobs.json"
    queue_path.write_text(json.dumps(queue_payload, indent=2), encoding="utf-8")
    return len(queue_payload), queue_path


def _store_audited_postings(
    settings: Settings,
    database: Database,
    postings: list[JobPosting],
) -> dict[str, int]:
    sec_cfg = settings.yaml_config.security
    filters_cfg = settings.yaml_config.filters
    skipped_duplicates = 0
    quarantined = 0
    filtered_out = 0

    for job in postings:
        if database.get_job_by_hash(job.dedupe_hash):
            skipped_duplicates += 1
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
            quarantined += 1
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
            filtered_out += 1
            continue

        database.upsert_job(
            job=job,
            audit=audit,
            description_sanitized=sanitized_desc,
            status="pending_review",
        )

    return {
        "skipped_duplicates": skipped_duplicates,
        "quarantined": quarantined,
        "filtered_out": filtered_out,
    }


def fetch_and_audit_jobs(
    settings: Settings,
    db: Database | None = None,
    job_source: JobSource | None = None,
    include_gov: bool = True,
) -> dict[str, Any]:
    """
    Fetch jobs (LinkedIn + optional Canadian Gov portals), deduplicate, audit
    security/scams, apply location/W2/applicant filters, and export pending_jobs.json.
    """
    settings.ensure_directories()
    database = db or Database(settings.db_path)
    source = job_source or JobSpySource()

    if isinstance(source, JobSpySource):
        postings = source.fetch_jobs(
            settings.yaml_config.search,
            filters_cfg=settings.yaml_config.filters,
        )
    else:
        postings = source.fetch_jobs(settings.yaml_config.search)

    if (
        job_source is None
        and include_gov
        and settings.yaml_config.government.enabled
    ):
        gov_source = CanadianGovSource(settings.yaml_config.government)
        gov_postings = gov_source.fetch_jobs(settings.yaml_config.search)
        seen_hashes = {p.dedupe_hash for p in postings}
        for gp in gov_postings:
            if gp.dedupe_hash not in seen_hashes:
                seen_hashes.add(gp.dedupe_hash)
                postings.append(gp)

    counts = _store_audited_postings(settings, database, postings)
    queued_count, queue_path = _write_pending_jobs_queue(settings, database)

    return {
        "fetched": len(postings),
        "skipped_duplicates": counts["skipped_duplicates"],
        "quarantined": counts["quarantined"],
        "filtered_out": counts["filtered_out"],
        "queued_for_scoring": queued_count,
        "queue_path": str(queue_path),
    }


def fetch_and_audit_gov_jobs(
    settings: Settings,
    db: Database | None = None,
    gov_source: JobSource | None = None,
) -> dict[str, Any]:
    """Fetch and audit ONLY Canadian Federal & GTA Municipal government postings."""
    settings.ensure_directories()
    database = db or Database(settings.db_path)
    source = gov_source or CanadianGovSource(settings.yaml_config.government)
    postings = source.fetch_jobs(settings.yaml_config.search)
    counts = _store_audited_postings(settings, database, postings)
    queued_count, queue_path = _write_pending_jobs_queue(settings, database)
    return {
        "fetched": len(postings),
        "skipped_duplicates": counts["skipped_duplicates"],
        "quarantined": counts["quarantined"],
        "filtered_out": counts["filtered_out"],
        "queued_for_scoring": queued_count,
        "queue_path": str(queue_path),
    }


def ingest_manual_job(
    settings: Settings,
    title: str,
    company: str,
    location: str,
    job_url: str,
    description: str,
    is_remote: bool = False,
    source: str = "gov_manual",
    db: Database | None = None,
) -> dict[str, Any]:
    """Audit, filter, and store a manually pasted government/external job posting."""
    settings.ensure_directories()
    database = db or Database(settings.db_path)
    posting = JobPosting(
        source=source.strip() or "gov_manual",
        title=title.strip(),
        company=company.strip(),
        location=location.strip(),
        is_remote=is_remote,
        job_url=job_url.strip(),
        description=description.strip(),
    )
    counts = _store_audited_postings(settings, database, [posting])
    _write_pending_jobs_queue(settings, database)
    stored = database.get_job_by_hash(posting.dedupe_hash)
    if counts["skipped_duplicates"]:
        outcome = "duplicate"
    elif counts["quarantined"]:
        outcome = "quarantined"
    elif counts["filtered_out"]:
        outcome = "filtered_out"
    else:
        outcome = "queued"
    return {
        "outcome": outcome,
        "job_id": stored["id"] if stored else None,
    }


def ingest_recruiter_posts(
    settings: Settings,
    input_path: Path,
    db: Database | None = None,
) -> dict[str, Any]:
    """
    Validate public LinkedIn individual recruiter hiring posts, audit security &
    filters, store in SQLite, and refresh pending_jobs.json.
    """
    settings.ensure_directories()
    database = db or Database(settings.db_path)
    raw_data = json.loads(Path(input_path).read_text(encoding="utf-8"))
    items_raw = (
        raw_data.get("posts", [])
        if isinstance(raw_data, dict)
        else raw_data
    )
    postings = [
        recruiter_post_to_job_posting(RecruiterPostInput.model_validate(entry))
        for entry in items_raw
    ]
    counts = _store_audited_postings(settings, database, postings)
    queued_count, queue_path = _write_pending_jobs_queue(settings, database)
    return {
        "ingested": len(postings),
        "skipped_duplicates": counts["skipped_duplicates"],
        "quarantined": counts["quarantined"],
        "filtered_out": counts["filtered_out"],
        "queued_for_scoring": queued_count,
        "queue_path": str(queue_path),
    }


def ingest_agent_evaluations(
    settings: Settings,
    input_path: Path,
    db: Database | None = None,
) -> dict[str, Any]:
    """
    Validate Antigravity-produced evaluations JSON, save to SQLite, enforce
    max_per_company cap, and export qualifying jobs to to_tailor.json.
    """
    settings.ensure_directories()
    database = db or Database(settings.db_path)
    raw_data = json.loads(Path(input_path).read_text(encoding="utf-8"))
    items_raw = (
        raw_data.get("evaluations", [])
        if isinstance(raw_data, dict)
        else raw_data
    )

    saved = 0
    skipped_invalid = 0
    candidates: list[tuple[float, dict[str, Any], JobEvaluation]] = []
    scoring_cfg = settings.yaml_config.scoring
    filters_cfg = settings.yaml_config.filters

    for entry in items_raw:
        item = AgentEvaluationItem.model_validate(entry)
        job_row = database.get_job(item.job_id)
        if (
            not job_row
            or job_row["status"] == "quarantined"
            or job_row["security_status"] == "blocked"
        ):
            skipped_invalid += 1
            continue

        new_status = (
            "pending_review" if item.evaluation.overall_score >= 3.0 else "skipped"
        )
        ok = database.update_job_evaluation(
            job_id=item.job_id,
            evaluation=item.evaluation,
            status=new_status,
        )
        if not ok:
            skipped_invalid += 1
            continue

        saved += 1
        if item.evaluation.overall_score >= scoring_cfg.min_apply_score:
            candidates.append((item.evaluation.overall_score, job_row, item.evaluation))

    candidates.sort(key=lambda tup: tup[0], reverse=True)
    company_counts = database.get_recently_tailored_companies(
        days=filters_cfg.company_cooldown_days
    )
    selected: list[tuple[float, dict[str, Any], JobEvaluation]] = []
    skipped_same_company = 0

    for cand in candidates:
        if len(selected) >= scoring_cfg.max_tailor_per_run:
            break
        _, row, _ = cand
        norm_co = normalize_company_name(row.get("company", ""))
        if norm_co and company_counts.get(norm_co, 0) >= scoring_cfg.max_per_company:
            skipped_same_company += 1
            continue
        selected.append(cand)
        if norm_co:
            company_counts[norm_co] = company_counts.get(norm_co, 0) + 1

    to_tailor_payload = [
        {
            "job_id": row["id"],
            "title": row["title"],
            "company": row["company"],
            "location": row["location"],
            "is_remote": row["is_remote"],
            "source": row["source"],
            "evaluation": evaluation.model_dump(),
            "description_sanitized": row["description_sanitized"],
        }
        for _, row, evaluation in selected
    ]

    to_tailor_path = settings.agent_queue_dir / "to_tailor.json"
    to_tailor_path.write_text(json.dumps(to_tailor_payload, indent=2), encoding="utf-8")

    return {
        "saved": saved,
        "skipped_invalid": skipped_invalid,
        "skipped_same_company": skipped_same_company,
        "ready_to_tailor": len(to_tailor_payload),
        "to_tailor_path": str(to_tailor_path),
    }


def ingest_agent_tailored_resumes(
    settings: Settings,
    input_path: Path,
    db: Database | None = None,
    send_emails: bool = True,
    email_sender=send_job_action_email,
) -> dict[str, Any]:
    """
    Validate Antigravity-tailored resumes, render Markdown/HTML/PDF via Playwright,
    save paths to SQLite, and email human-approval alerts.
    """
    settings.ensure_directories()
    database = db or Database(settings.db_path)
    raw_data = json.loads(Path(input_path).read_text(encoding="utf-8"))
    items_raw = (
        raw_data.get("resumes", [])
        if isinstance(raw_data, dict)
        else raw_data
    )

    rendered_pdf = 0
    rendered_md_only = 0
    emailed = 0
    skipped_blocked = 0
    errors: list[str] = []

    for entry in items_raw:
        item = AgentResumeItem.model_validate(entry)
        job_row = database.get_job(item.job_id)
        if (
            not job_row
            or job_row["status"] == "quarantined"
            or job_row["security_status"] == "blocked"
        ):
            skipped_blocked += 1
            continue

        base_name = (
            f"{_slugify(job_row['company'])}-"
            f"{_slugify(job_row['title'])}-"
            f"{job_row['dedupe_hash'][:8]}"
        )
        md_path = settings.resumes_dir / f"{base_name}.md"
        html_path = settings.resumes_dir / f"{base_name}.html"
        pdf_target = settings.resumes_dir / f"{base_name}.pdf"

        md_path.write_text(format_resume_markdown(item.resume), encoding="utf-8")
        pdf_path = render_resume_pdf(
            item.resume, pdf_path=pdf_target, html_path=html_path
        )
        if pdf_path is not None:
            rendered_pdf += 1
        else:
            rendered_md_only += 1

        database.update_job_tailored_resume(
            job_id=item.job_id,
            resume_md_path=str(md_path),
            resume_pdf_path=str(pdf_path) if pdf_path else None,
            cover_note=item.resume.cover_note,
        )

        if send_emails and _is_real_email_configured(settings.user_email):
            try:
                job_obj = JobPosting(
                    dedupe_hash=job_row["dedupe_hash"],
                    source=job_row["source"],
                    title=job_row["title"],
                    company=job_row["company"],
                    location=job_row["location"],
                    is_remote=bool(job_row["is_remote"]),
                    job_url=job_row["job_url"],
                    description=job_row["description_sanitized"],
                )
                audit_obj = SecurityAuditResult(
                    status=job_row["security_status"],
                    risk_score=int(job_row["security_risk_score"]),
                    flags=job_row["security_flags"],
                    sanitized_url=job_row.get("sanitized_url"),
                    injection_detected=any(
                        "prompt_injection" in f for f in job_row["security_flags"]
                    ),
                )
                if job_row.get("evaluation"):
                    eval_obj = JobEvaluation.model_validate(job_row["evaluation"])
                else:
                    eval_obj = JobEvaluation(
                        overall_score=4.0,
                        grade="B",
                        role_match=4.0,
                        skills_overlap=4.0,
                        seniority_fit=4.0,
                        domain_fit=4.0,
                        matched_skills=item.resume.ats_keywords_used,
                        missing_skills=item.resume.ats_keywords_missing,
                        red_flags=[],
                        summary_reason="Tailored in Antigravity Chat Mode.",
                        recommended_action="apply",
                    )

                email_sender(
                    settings=settings,
                    job_id=item.job_id,
                    job=job_obj,
                    audit=audit_obj,
                    evaluation=eval_obj,
                    tailored=item.resume,
                    pdf_path=pdf_path,
                    md_path=md_path,
                )
                database.mark_job_emailed(item.job_id)
                database.log_event(
                    event_type="job_action_email_sent",
                    entity_type="job",
                    entity_id=item.job_id,
                    details={"title": job_row["title"], "mode": "antigravity"},
                )
                emailed += 1
            except Exception as exc:
                logger.exception("Email send failed for job_id=%s: %s", item.job_id, exc)
                errors.append(f"Email error for {job_row['title']}: {exc}")

    return {
        "rendered_pdf": rendered_pdf,
        "rendered_md_only": rendered_md_only,
        "emailed": emailed,
        "skipped_blocked": skipped_blocked,
        "errors": errors,
    }


def fetch_rss_for_agent(settings: Settings) -> Path:
    """Fetch allowlisted RSS items and export to data/agent_queue/rss_topics.json."""
    settings.ensure_directories()
    li_cfg = settings.yaml_config.linkedin_content
    items = fetch_rss_topics(li_cfg.rss_feeds)
    payload = {
        "posts_per_run": li_cfg.posts_per_run,
        "target_keywords": li_cfg.target_keywords,
        "items": [asdict(it) for it in items],
    }
    out_path = settings.agent_queue_dir / "rss_topics.json"
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return out_path


def ingest_agent_linkedin_drafts(
    settings: Settings,
    input_path: Path,
    db: Database | None = None,
    send_emails: bool = True,
    email_sender=send_linkedin_digest_email,
) -> list[int]:
    """Validate Antigravity-drafted LinkedIn posts, save as draft, and optionally email digest."""
    settings.ensure_directories()
    database = db or Database(settings.db_path)
    raw_data = json.loads(Path(input_path).read_text(encoding="utf-8"))
    if isinstance(raw_data, list):
        raw_data = {"posts": raw_data}
    batch = LinkedInPostDraftBatch.model_validate(raw_data)

    saved_pairs: list[tuple[int, Any]] = []
    draft_ids: list[int] = []
    for draft in batch.posts:
        draft_id = database.create_linkedin_draft(draft=draft, draft_type="post")
        draft_ids.append(draft_id)
        saved_pairs.append((draft_id, draft))
        database.log_event(
            event_type="linkedin_draft_created",
            entity_type="linkedin_draft",
            entity_id=draft_id,
            details={"title": draft.title, "mode": "antigravity"},
        )

    search_links = build_safe_engagement_search_links(
        settings.yaml_config.linkedin_content.target_keywords
    )
    if saved_pairs and send_emails and _is_real_email_configured(settings.user_email):
        email_sender(settings=settings, drafts=saved_pairs, search_links=search_links)
        for did in draft_ids:
            database.mark_linkedin_draft_emailed(did)
        database.log_event(
            event_type="linkedin_digest_emailed",
            entity_type="linkedin_draft",
            details={"count": len(draft_ids), "mode": "antigravity"},
        )

    return draft_ids


def ingest_agent_seo_report(
    settings: Settings,
    input_path: Path,
    db: Database | None = None,
) -> int:
    """Validate and store an Antigravity-generated LinkedIn Recruiter SEO report."""
    settings.ensure_directories()
    database = db or Database(settings.db_path)
    raw_data = json.loads(Path(input_path).read_text(encoding="utf-8"))
    report = ProfileSEOReport.model_validate(raw_data)
    report_id = database.save_profile_seo_report(report)
    database.log_event(
        event_type="profile_seo_generated",
        entity_type="profile_seo_report",
        entity_id=report_id,
        details={"mode": "antigravity"},
    )
    return report_id


def refilter_existing_jobs(
    settings: Settings,
    db: Database | None = None,
) -> dict[str, int]:
    """
    Retroactively apply current filters (GTA onsite/hybrid, US visa/W2,
    applicant cap) to existing pending_review jobs in SQLite.
    """
    settings.ensure_directories()
    database = db or Database(settings.db_path)
    filters_cfg = settings.yaml_config.filters
    pending_rows = database.list_jobs(status="pending_review", limit=500)

    checked = len(pending_rows)
    filtered_out = 0
    for row in pending_rows:
        job_obj = JobPosting(
            dedupe_hash=row["dedupe_hash"],
            source=row["source"],
            title=row["title"],
            company=row["company"],
            location=row["location"],
            is_remote=bool(row["is_remote"]),
            job_url=row["job_url"],
            description=row["description_sanitized"],
            applicant_count=row.get("applicant_count"),
        )
        passed, reasons = evaluate_job_filters(
            job=job_obj,
            filters_cfg=filters_cfg,
            description=row["description_sanitized"],
        )
        if not passed:
            database.update_job_status(row["id"], "skipped")
            database.log_event(
                event_type="job_filtered_out",
                entity_type="job",
                entity_id=row["id"],
                details={
                    "title": row["title"],
                    "company": row["company"],
                    "reasons": reasons,
                    "retroactive": True,
                },
            )
            filtered_out += 1

    queued_count, _ = _write_pending_jobs_queue(settings, database)
    return {
        "checked": checked,
        "filtered_out": filtered_out,
        "queued_for_scoring": queued_count,
    }
