"""AIApply Command-Line Interface."""

from __future__ import annotations

import importlib.util
import sys

from pathlib import Path

import click
import uvicorn

from app.agent_bridge import (
    fetch_and_audit_gov_jobs,
    fetch_and_audit_jobs,
    fetch_rss_for_agent,
    ingest_agent_evaluations,
    ingest_agent_linkedin_drafts,
    ingest_agent_seo_report,
    ingest_agent_tailored_resumes,
    ingest_recruiter_posts,
    refilter_existing_jobs,
)
from app.config import load_settings
from app.db import Database
from app.emailer.sender import send_test_email
from app.pipeline import (
    run_job_scan_pipeline,
    run_linkedin_draft_pipeline,
    run_profile_seo_pipeline,
)
from app.web.server import create_app


@click.group()
def cli() -> None:
    """AIApply: Local-first, human-in-the-loop Job & LinkedIn Assistant."""


@cli.command()
def doctor() -> None:
    """Check Python dependencies, profile files, LLM, SMTP, and LinkedIn OAuth setup."""
    cfg = load_settings()
    click.echo("=== AIApply Diagnostics ===")
    click.echo(f"Python: {sys.version.split()[0]}")
    click.echo(f"Workspace: {cfg.base_dir}")

    required_mods = [
        "jobspy",
        "google.genai",
        "httpx",
        "pydantic",
        "jinja2",
        "playwright",
        "fastapi",
        "uvicorn",
        "yaml",
        "bs4",
    ]
    all_mods_ok = True
    for mod in required_mods:
        present = importlib.util.find_spec(mod) is not None
        status = "OK" if present else "MISSING"
        if not present:
            all_mods_ok = False
        click.echo(f"  Package {mod:<14}: {status}")

    click.echo(
        f"  Master Resume      : {'OK' if cfg.master_resume_path.exists() else 'MISSING'} ({cfg.master_resume_path})"
    )
    click.echo(
        f"  LinkedIn Voice     : {'OK' if cfg.linkedin_voice_path.exists() else 'MISSING'} ({cfg.linkedin_voice_path})"
    )
    click.echo(f"  LLM Provider       : {cfg.llm_provider}")

    if cfg.llm_provider == "antigravity":
        click.echo(
            "  Antigravity Mode   : READY (Zero API key — run via Antigravity Chat)"
        )
    elif cfg.llm_provider == "gemini":
        click.echo(
            f"  Gemini API Key     : {'SET' if cfg.gemini_api_key else 'NOT SET (set GEMINI_API_KEY in .env)'} ({cfg.gemini_model})"
        )
    elif cfg.llm_provider == "openai":
        click.echo(
            f"  OpenAI API Key     : {'SET' if cfg.openai_api_key else 'NOT SET'} ({cfg.openai_model})"
        )
    elif cfg.llm_provider == "anthropic":
        click.echo(
            f"  Anthropic API Key  : {'SET' if cfg.anthropic_api_key else 'NOT SET'} ({cfg.anthropic_model})"
        )
    elif cfg.llm_provider == "ollama":
        click.echo(f"  Ollama Endpoint    : {cfg.ollama_base_url} ({cfg.ollama_model})")

    smtp_ok = bool(cfg.user_email and cfg.smtp_username and cfg.smtp_password)
    click.echo(
        f"  Send-Only Email    : {'READY' if smtp_ok else 'INCOMPLETE'} (USER_EMAIL={cfg.user_email or 'unset'})"
    )
    oauth_ok = bool(cfg.linkedin_access_token and cfg.linkedin_person_urn)
    click.echo(
        f"  LinkedIn API       : {'CONNECTED' if oauth_ok else 'Manual copy-paste mode (OAuth optional)'}"
    )

    # Ensure DB schema initializes cleanly
    Database(cfg.db_path)
    click.echo(f"  SQLite DB          : OK ({cfg.db_path})")

    if not all_mods_ok:
        raise click.ClickException("One or more required Python packages are missing.")


@cli.command()
@click.option("--dry-run", is_flag=True, help="Score and tailor without sending emails.")
@click.option("--no-email", is_flag=True, help="Skip outbound approval emails.")
def scan(dry_run: bool, no_email: bool) -> None:
    """Search LinkedIn jobs, audit security, score, tailor PDF resumes, and email alerts."""
    cfg = load_settings()
    summary = run_job_scan_pipeline(
        settings=cfg,
        dry_run=dry_run,
        send_emails=not no_email,
    )
    click.echo(
        f"Scan complete | fetched={summary.fetched} "
        f"dupes={summary.skipped_duplicates} quarantined={summary.quarantined} "
        f"scored={summary.scored} tailored={summary.tailored} emailed={summary.emailed}"
    )
    if summary.errors:
        click.echo("Errors:")
        for err in summary.errors:
            click.echo(f"  - {err}")


@cli.command("linkedin-draft")
@click.option("--no-email", is_flag=True, help="Save drafts without emailing digest.")
def linkedin_draft(no_email: bool) -> None:
    """Draft recruiter-visibility LinkedIn posts and email them for human approval."""
    cfg = load_settings()
    ids = run_linkedin_draft_pipeline(settings=cfg, send_emails=not no_email)
    click.echo(f"Created {len(ids)} LinkedIn post draft(s): {ids}")


@cli.command("seo-report")
def seo_report() -> None:
    """Generate a LinkedIn Recruiter Search SEO report from high-scoring jobs."""
    cfg = load_settings()
    report = run_profile_seo_pipeline(settings=cfg)
    click.echo("=== LinkedIn Recruiter SEO Recommendations ===")
    click.echo("Headline Options:")
    for h in report.headline_options:
        click.echo(f"  - {h}")
    click.echo(f"Top Keywords: {', '.join(report.top_missing_keywords)}")
    click.echo(f"Skills to Pin: {', '.join(report.skills_to_pin)}")


@cli.command("test-email")
def test_email() -> None:
    """Send a test email strictly to USER_EMAIL to verify SMTP credentials."""
    cfg = load_settings()
    send_test_email(cfg)
    click.echo(f"Test email sent successfully to {cfg.user_email}.")


@cli.command()
def dashboard() -> None:
    """Launch the localhost FastAPI human-review dashboard."""
    cfg = load_settings()
    app = create_app(settings=cfg)
    click.echo(f"Starting AIApply Review Dashboard at {cfg.dashboard_url}")
    uvicorn.run(app, host=cfg.dashboard_host, port=cfg.dashboard_port)


@cli.command("agent-fetch")
@click.option("--no-gov", is_flag=True, help="Skip Canadian government job portals.")
def agent_fetch(no_gov: bool) -> None:
    """Fetch LinkedIn & Canadian gov jobs, audit security, apply filters, and queue."""
    cfg = load_settings()
    res = fetch_and_audit_jobs(settings=cfg, include_gov=not no_gov)
    click.echo(
        f"Fetched={res['fetched']} dupes={res['skipped_duplicates']} "
        f"quarantined={res['quarantined']} filtered_out={res['filtered_out']} "
        f"queued={res['queued_for_scoring']}"
    )
    click.echo(f"Queue file: {res['queue_path']}")


@cli.command("agent-fetch-gov")
def agent_fetch_gov() -> None:
    """Fetch ONLY Canadian Federal (GC Jobs) and GTA Municipal government portals."""
    cfg = load_settings()
    res = fetch_and_audit_gov_jobs(settings=cfg)
    click.echo(
        f"GovFetched={res['fetched']} dupes={res['skipped_duplicates']} "
        f"quarantined={res['quarantined']} filtered_out={res['filtered_out']} "
        f"queued={res['queued_for_scoring']}"
    )
    click.echo(f"Queue file: {res['queue_path']}")


@cli.command("agent-ingest-recruiter-posts")
@click.argument("json_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def agent_ingest_recruiter_posts(json_path: Path) -> None:
    """Ingest public LinkedIn individual recruiter hiring posts and refresh pending_jobs.json."""
    cfg = load_settings()
    res = ingest_recruiter_posts(settings=cfg, input_path=json_path)
    click.echo(
        f"Ingested={res['ingested']} dupes={res['skipped_duplicates']} "
        f"quarantined={res['quarantined']} filtered_out={res['filtered_out']} "
        f"queued={res['queued_for_scoring']}"
    )
    click.echo(f"Queue file: {res['queue_path']}")


@cli.command("agent-apply-evals")
@click.argument("json_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def agent_apply_evals(json_path: Path) -> None:
    """Ingest Antigravity job evaluations JSON and write to_tailor.json."""
    cfg = load_settings()
    res = ingest_agent_evaluations(settings=cfg, input_path=json_path)
    click.echo(
        f"Saved={res['saved']} skipped_invalid={res['skipped_invalid']} "
        f"skipped_same_company={res['skipped_same_company']} "
        f"ready_to_tailor={res['ready_to_tailor']}"
    )
    click.echo(f"Tailor queue: {res['to_tailor_path']}")


@cli.command("agent-apply-resumes")
@click.argument("json_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--no-email", is_flag=True, help="Skip outbound approval emails.")
def agent_apply_resumes(json_path: Path, no_email: bool) -> None:
    """Render Playwright ATS PDFs from Antigravity resumes JSON and email alerts."""
    cfg = load_settings()
    res = ingest_agent_tailored_resumes(
        settings=cfg, input_path=json_path, send_emails=not no_email
    )
    click.echo(
        f"PDFs={res['rendered_pdf']} MD_only={res['rendered_md_only']} "
        f"emailed={res['emailed']} skipped_blocked={res['skipped_blocked']}"
    )
    if res["errors"]:
        click.echo("Errors:")
        for err in res["errors"]:
            click.echo(f"  - {err}")


@cli.command("agent-fetch-topics")
def agent_fetch_topics() -> None:
    """Fetch allowlisted RSS topics and write rss_topics.json for Antigravity."""
    cfg = load_settings()
    out_path = fetch_rss_for_agent(settings=cfg)
    click.echo(f"Topics file: {out_path}")


@cli.command("agent-save-linkedin")
@click.argument("json_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--no-email", is_flag=True, help="Save drafts without emailing digest.")
def agent_save_linkedin(json_path: Path, no_email: bool) -> None:
    """Save Antigravity LinkedIn post drafts to SQLite and email digest."""
    cfg = load_settings()
    ids = ingest_agent_linkedin_drafts(
        settings=cfg, input_path=json_path, send_emails=not no_email
    )
    click.echo(f"Saved {len(ids)} LinkedIn draft(s): {ids}")


@cli.command("agent-save-seo")
@click.argument("json_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def agent_save_seo(json_path: Path) -> None:
    """Save an Antigravity LinkedIn Recruiter SEO report JSON to SQLite."""
    cfg = load_settings()
    report_id = ingest_agent_seo_report(settings=cfg, input_path=json_path)
    click.echo(f"Saved Profile SEO report #{report_id}")


@cli.command("refilter")
def refilter() -> None:
    """Retroactively apply current location/W2/applicant filters to pending jobs in SQLite."""
    cfg = load_settings()
    res = refilter_existing_jobs(settings=cfg)
    click.echo(
        f"Checked={res['checked']} moved_to_skipped={res['filtered_out']} "
        f"remaining_pending_queue={res['queued_for_scoring']}"
    )


if __name__ == "__main__":
    cli()
