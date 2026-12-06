"""Localhost FastAPI review dashboard with CSRF protection & strict security headers."""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.agent_bridge import ingest_manual_job
from app.config import Settings, load_settings
from app.db import Database
from app.jobs.canadian_gov import get_canadian_gov_portal_links
from app.jobs.recruiter_posts import build_recruiter_hiring_search_links
from app.linkedin.content_agent import (
    build_safe_engagement_search_links,
    draft_replies_for_post,
)
from app.linkedin.publisher import (
    LinkedInPublishError,
    build_oauth_authorize_url,
    exchange_code_for_token,
    fetch_person_urn,
    publish_personal_post,
)
from app.llm.base import LLMProvider
from app.llm.factory import get_llm_provider
from app.pipeline import run_profile_seo_pipeline

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


def create_app(
    settings: Settings | None = None,
    db: Database | None = None,
    llm_override: LLMProvider | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    database = db or Database(cfg.db_path)

    app = FastAPI(title="AIApply Localhost Review Dashboard", docs_url=None, redoc_url=None)
    app.state.settings = cfg
    app.state.db = database
    app.state.llm_override = llm_override
    app.state.csrf_token = secrets.token_urlsafe(32)
    app.state.oauth_state = None
    app.state.templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "style-src 'self' 'unsafe-inline'; "
            "script-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; "
            "frame-ancestors 'none'; "
            "form-action 'self';"
        )
        return response

    def _verify_csrf(request: Request, form_token: str) -> None:
        cookie_token = request.cookies.get("aiapply_csrf", "")
        expected = app.state.csrf_token
        if (
            not form_token
            or not secrets.compare_digest(form_token, expected)
            or (cookie_token and not secrets.compare_digest(cookie_token, expected))
        ):
            raise HTTPException(status_code=403, detail="Invalid CSRF token")

    def _render(
        request: Request,
        template_name: str,
        context: dict[str, Any],
        status_code: int = 200,
    ) -> HTMLResponse:
        full_ctx = {
            "request": request,
            "csrf_token": app.state.csrf_token,
            "flash": request.query_params.get("flash", ""),
            "flash_error": request.query_params.get("err", "") == "1",
            **context,
        }
        response = app.state.templates.TemplateResponse(
            request=request,
            name=template_name,
            context=full_ctx,
            status_code=status_code,
        )
        response.set_cookie(
            key="aiapply_csrf",
            value=app.state.csrf_token,
            httponly=True,
            samesite="strict",
        )
        return response

    @app.get("/", response_class=HTMLResponse)
    async def dashboard(request: Request, status: str = "active"):
        stats = database.get_dashboard_stats()
        jobs = database.list_jobs(status=status, include_quarantined=False, limit=150)
        recruiter_links = build_recruiter_hiring_search_links(
            cfg.yaml_config.search.recruiter_post_keywords
        )
        gov_portals = get_canadian_gov_portal_links()
        return _render(
            request,
            "dashboard.html",
            {
                "active_tab": "jobs",
                "stats": stats,
                "jobs": jobs,
                "status_filter": status,
                "recruiter_links": recruiter_links,
                "gov_portals": gov_portals,
            },
        )

    @app.post("/jobs/ingest-manual")
    async def ingest_manual_job_route(
        request: Request,
        title: str = Form(...),
        company: str = Form(""),
        location: str = Form(""),
        job_url: str = Form(...),
        description: str = Form(""),
        is_remote: str = Form(""),
        csrf_token: str = Form(""),
    ):
        _verify_csrf(request, csrf_token)
        res = ingest_manual_job(
            settings=cfg,
            title=title,
            company=company,
            location=location,
            job_url=job_url,
            description=description,
            is_remote=(is_remote == "yes"),
            source="gov_manual",
            db=database,
        )
        outcome = res["outcome"]
        if outcome == "queued":
            return RedirectResponse(
                url="/?flash=Government+job+added+and+queued+for+scoring",
                status_code=303,
            )
        if outcome == "duplicate":
            return RedirectResponse(
                url="/?flash=Job+already+exists+in+database",
                status_code=303,
            )
        return RedirectResponse(
            url=f"/?flash=Job+blocked+or+filtered+({outcome})&err=1",
            status_code=303,
        )

    @app.get("/jobs/{job_id}", response_class=HTMLResponse)
    async def job_detail(request: Request, job_id: int):
        job = database.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")

        resume_md_content = ""
        if job.get("resume_md_path"):
            md_path = Path(job["resume_md_path"]).resolve()
            resumes_root = cfg.resumes_dir.resolve()
            if md_path.is_relative_to(resumes_root) and md_path.exists():
                resume_md_content = md_path.read_text(encoding="utf-8")

        return _render(
            request,
            "job_detail.html",
            {
                "active_tab": "jobs",
                "job": job,
                "resume_md_content": resume_md_content,
            },
        )

    @app.get("/jobs/{job_id}/resume.pdf")
    async def download_resume_pdf(job_id: int):
        job = database.get_job(job_id)
        if not job or not job.get("resume_pdf_path"):
            raise HTTPException(status_code=404, detail="Tailored PDF not found")

        pdf_path = Path(job["resume_pdf_path"]).resolve()
        resumes_root = cfg.resumes_dir.resolve()
        if not pdf_path.is_relative_to(resumes_root) or not pdf_path.exists():
            raise HTTPException(status_code=404, detail="PDF file unavailable")

        return FileResponse(
            path=str(pdf_path),
            media_type="application/pdf",
            filename=pdf_path.name,
        )

    @app.post("/jobs/{job_id}/status")
    async def update_job_status_route(
        request: Request,
        job_id: int,
        status: str = Form(...),
        csrf_token: str = Form(""),
    ):
        _verify_csrf(request, csrf_token)
        try:
            updated = database.update_job_status(job_id, status)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not updated:
            raise HTTPException(status_code=404, detail="Job not found")
        database.log_event(
            event_type="job_status_updated",
            entity_type="job",
            entity_id=job_id,
            details={"status": status},
        )
        return RedirectResponse(url=f"/jobs/{job_id}?flash=Status+updated", status_code=303)

    @app.get("/linkedin", response_class=HTMLResponse)
    async def linkedin_studio(request: Request):
        drafts = database.list_linkedin_drafts()
        seo_report = database.get_latest_profile_seo_report()
        search_links = build_safe_engagement_search_links(
            cfg.yaml_config.linkedin_content.target_keywords
        )
        return _render(
            request,
            "linkedin.html",
            {
                "active_tab": "linkedin",
                "drafts": drafts,
                "seo_report": seo_report,
                "search_links": search_links,
                "crafted_replies": [],
                "oauth_ready": bool(
                    cfg.linkedin_access_token and cfg.linkedin_person_urn
                ),
                "oauth_client_ready": bool(
                    cfg.linkedin_client_id and cfg.linkedin_client_secret
                ),
                "person_urn": cfg.linkedin_person_urn,
            },
        )

    @app.post("/linkedin/drafts/{draft_id}/update")
    async def update_linkedin_draft_route(
        request: Request,
        draft_id: int,
        content: str = Form(...),
        hashtags: str = Form(""),
        action: str = Form("save"),
        csrf_token: str = Form(""),
    ):
        _verify_csrf(request, csrf_token)
        status = "approved" if action == "approve" else None
        ok = database.update_linkedin_draft(
            draft_id=draft_id,
            content=content,
            hashtags=hashtags,
            approval_status=status,
        )
        if not ok:
            raise HTTPException(status_code=404, detail="Draft not found")
        database.log_event(
            event_type="linkedin_draft_updated",
            entity_type="linkedin_draft",
            entity_id=draft_id,
            details={"action": action},
        )
        return RedirectResponse(url="/linkedin?flash=Draft+saved", status_code=303)

    @app.post("/linkedin/drafts/{draft_id}/publish")
    async def publish_linkedin_draft_route(
        request: Request,
        draft_id: int,
        confirm_human_publish: str = Form(""),
        csrf_token: str = Form(""),
    ):
        _verify_csrf(request, csrf_token)
        if confirm_human_publish != "yes":
            raise HTTPException(
                status_code=400,
                detail="Explicit human approval checkbox (confirm_human_publish=yes) is required.",
            )
        draft = database.get_linkedin_draft(draft_id)
        if not draft:
            raise HTTPException(status_code=404, detail="Draft not found")

        combined_text = f"{draft['content'].strip()}\n\n{draft['hashtags'].strip()}".strip()
        try:
            urn = publish_personal_post(
                access_token=cfg.linkedin_access_token,
                person_urn=cfg.linkedin_person_urn,
                commentary=combined_text,
            )
        except LinkedInPublishError as exc:
            return RedirectResponse(
                url=f"/linkedin?flash={str(exc).replace(' ', '+')}&err=1",
                status_code=303,
            )

        database.update_linkedin_draft(
            draft_id=draft_id,
            approval_status="published",
            linkedin_post_urn=urn,
        )
        database.log_event(
            event_type="linkedin_post_published_official_api",
            entity_type="linkedin_draft",
            entity_id=draft_id,
            details={"urn": urn},
        )
        return RedirectResponse(
            url=f"/linkedin?flash=Published+via+official+API+({urn})",
            status_code=303,
        )

    @app.post("/linkedin/craft-replies", response_class=HTMLResponse)
    async def craft_replies_route(
        request: Request,
        post_text: str = Form(...),
        post_url: str = Form(""),
        csrf_token: str = Form(""),
    ):
        _verify_csrf(request, csrf_token)
        llm_client = app.state.llm_override or get_llm_provider(cfg)
        replies = draft_replies_for_post(
            llm=llm_client,
            master_resume_md=cfg.load_master_resume(),
            voice_md=cfg.load_linkedin_voice(),
            post_text=post_text,
            post_url=post_url or None,
        )
        drafts = database.list_linkedin_drafts()
        seo_report = database.get_latest_profile_seo_report()
        search_links = build_safe_engagement_search_links(
            cfg.yaml_config.linkedin_content.target_keywords
        )
        return _render(
            request,
            "linkedin.html",
            {
                "active_tab": "linkedin",
                "drafts": drafts,
                "seo_report": seo_report,
                "search_links": search_links,
                "crafted_replies": replies,
                "oauth_ready": bool(
                    cfg.linkedin_access_token and cfg.linkedin_person_urn
                ),
                "oauth_client_ready": bool(
                    cfg.linkedin_client_id and cfg.linkedin_client_secret
                ),
                "person_urn": cfg.linkedin_person_urn,
            },
        )

    @app.post("/linkedin/seo-refresh")
    async def refresh_seo_route(
        request: Request,
        csrf_token: str = Form(""),
    ):
        _verify_csrf(request, csrf_token)
        llm_client = app.state.llm_override or get_llm_provider(cfg)
        run_profile_seo_pipeline(settings=cfg, db=database, llm=llm_client)
        return RedirectResponse(
            url="/linkedin?flash=Recruiter+SEO+report+refreshed", status_code=303
        )

    @app.get("/linkedin/oauth/start")
    async def linkedin_oauth_start():
        state = secrets.token_urlsafe(24)
        app.state.oauth_state = state
        try:
            url = build_oauth_authorize_url(cfg, state=state)
        except LinkedInPublishError as exc:
            return RedirectResponse(
                url=f"/linkedin?flash={str(exc).replace(' ', '+')}&err=1",
                status_code=303,
            )
        return RedirectResponse(url=url, status_code=302)

    @app.get("/linkedin/oauth/callback", response_class=HTMLResponse)
    async def linkedin_oauth_callback(
        request: Request, code: str = "", state: str = ""
    ):
        if not code or not app.state.oauth_state or not secrets.compare_digest(
            state, app.state.oauth_state
        ):
            raise HTTPException(status_code=400, detail="Invalid OAuth state or code")
        token = exchange_code_for_token(cfg, code=code)
        urn = fetch_person_urn(token)
        cfg.linkedin_access_token = token
        cfg.linkedin_person_urn = urn
        database.log_event(
            event_type="linkedin_oauth_connected",
            entity_type="oauth",
            details={"person_urn": urn},
        )
        return RedirectResponse(
            url="/linkedin?flash=Connected+to+Official+LinkedIn+API+for+this+session",
            status_code=303,
        )

    @app.get("/security", response_class=HTMLResponse)
    async def security_audit_view(request: Request):
        flagged_jobs = database.list_quarantined_or_warned_jobs()
        logs = database.list_audit_logs()
        return _render(
            request,
            "security.html",
            {
                "active_tab": "security",
                "flagged_jobs": flagged_jobs,
                "logs": logs,
            },
        )

    return app
