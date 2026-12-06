"""FastAPI localhost dashboard security, CSRF, PDF download, and human-gate tests."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database
from app.models import (
    JobEvaluation,
    JobPosting,
    LinkedInPostDraft,
    SecurityAuditResult,
)
from app.web.server import create_app


def _setup_test_app(tmp_path: Path):
    resumes_dir = tmp_path / "output" / "resumes"
    resumes_dir.mkdir(parents=True, exist_ok=True)
    sample_pdf = resumes_dir / "acme-engineer.pdf"
    sample_pdf.write_bytes(b"%PDF-1.4\n%MockPDFContent\n")

    profile_dir = tmp_path / "profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    resume_md = profile_dir / "master_resume.md"
    resume_md.write_text("# Alex Rivera\nPython Engineer\n", encoding="utf-8")

    settings = Settings(
        base_dir=tmp_path,
        data_dir=tmp_path / "data",
        output_dir=tmp_path / "output",
        resumes_dir=resumes_dir,
        db_path=tmp_path / "data" / "aiapply.db",
        master_resume_path=resume_md,
        linkedin_access_token="tok_123",
        linkedin_person_urn="urn:li:person:abc",
    )
    db = Database(settings.db_path)

    job_id = db.upsert_job(
        job=JobPosting(
            title="Senior Python Engineer",
            company="Acme",
            location="Remote",
            is_remote=True,
            job_url="https://www.linkedin.com/jobs/view/12345",
            description="Python and FastAPI",
        ),
        audit=SecurityAuditResult(
            status="safe",
            risk_score=0,
            flags=[],
            sanitized_url="https://www.linkedin.com/jobs/view/12345",
            injection_detected=False,
        ),
        description_sanitized="Python and FastAPI",
        evaluation=JobEvaluation(
            overall_score=4.5,
            grade="A",
            role_match=4.6,
            skills_overlap=4.5,
            seniority_fit=4.4,
            domain_fit=4.5,
            matched_skills=["Python", "FastAPI"],
            missing_skills=[],
            red_flags=[],
            summary_reason="Strong match",
            recommended_action="apply",
        ),
        resume_pdf_path=str(sample_pdf),
    )

    draft_id = db.create_linkedin_draft(
        LinkedInPostDraft(
            title="Guardrails in LLM Agents",
            hook="Most LLM agent demos fail on untrusted inputs.",
            body="Here is how deterministic URL allowlists keep workflows safe.",
            hashtags=["AIEngineering", "Python"],
            source_topic="Security",
            target_recruiter_signal="Production AI engineering",
        )
    )

    app = create_app(settings=settings, db=db)
    return app, job_id, draft_id


def test_dashboard_security_headers_and_routes(tmp_path: Path) -> None:
    app, job_id, _ = _setup_test_app(tmp_path)
    client = TestClient(app)

    for path in ["/", f"/jobs/{job_id}", "/linkedin", "/security"]:
        resp = client.get(path)
        assert resp.status_code == 200
        assert resp.headers.get("X-Frame-Options") == "DENY"
        assert resp.headers.get("X-Content-Type-Options") == "nosniff"
        assert "default-src 'self'" in resp.headers.get("Content-Security-Policy", "")

    pdf_resp = client.get(f"/jobs/{job_id}/resume.pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.content.startswith(b"%PDF")


def test_dashboard_hides_skipped_by_default(tmp_path: Path) -> None:
    app, _, _ = _setup_test_app(tmp_path)
    db: Database = app.state.db
    db.upsert_job(
        job=JobPosting(
            title="Vancouver Outside-GTA QA",
            company="WestCoastCo",
            location="Vancouver, BC, Canada",
            is_remote=False,
            job_url="https://www.linkedin.com/jobs/view/9990001",
            description="Onsite in Vancouver",
        ),
        audit=SecurityAuditResult(
            status="safe",
            risk_score=0,
            flags=[],
            sanitized_url="https://www.linkedin.com/jobs/view/9990001",
            injection_detected=False,
        ),
        description_sanitized="Onsite in Vancouver",
        status="skipped",
    )

    client = TestClient(app)
    default_resp = client.get("/")
    assert default_resp.status_code == 200
    assert "Senior Python Engineer" in default_resp.text
    assert "Vancouver Outside-GTA QA" not in default_resp.text

    skipped_resp = client.get("/?status=skipped")
    assert skipped_resp.status_code == 200
    assert "Vancouver Outside-GTA QA" in skipped_resp.text


def test_csrf_and_human_publish_gate(tmp_path: Path) -> None:
    app, job_id, draft_id = _setup_test_app(tmp_path)
    client = TestClient(app)

    # First GET sets cookie and initializes app.state.csrf_token
    client.get("/linkedin")
    valid_csrf = app.state.csrf_token

    # POST without CSRF must be rejected with 403
    bad_csrf = client.post(
        f"/jobs/{job_id}/status",
        data={"status": "applied", "csrf_token": "wrong-token"},
    )
    assert bad_csrf.status_code == 403

    # POST with valid CSRF succeeds
    ok_status = client.post(
        f"/jobs/{job_id}/status",
        data={"status": "applied", "csrf_token": valid_csrf},
        follow_redirects=False,
    )
    assert ok_status.status_code == 303

    # LinkedIn publish WITHOUT confirm_human_publish=yes must fail (400)
    with patch(
        "app.web.server.publish_personal_post",
        return_value="urn:li:share:987654321",
    ) as mock_pub:
        no_confirm = client.post(
            f"/linkedin/drafts/{draft_id}/publish",
            data={"csrf_token": valid_csrf},
        )
        assert no_confirm.status_code == 400
        mock_pub.assert_not_called()

        # LinkedIn publish WITH valid CSRF + confirm_human_publish=yes calls official API
        with_confirm = client.post(
            f"/linkedin/drafts/{draft_id}/publish",
            data={"csrf_token": valid_csrf, "confirm_human_publish": "yes"},
            follow_redirects=False,
        )
        assert with_confirm.status_code == 303
        mock_pub.assert_called_once()


def test_manual_gov_job_intake_csrf_and_storage(tmp_path: Path) -> None:
    app, _, _ = _setup_test_app(tmp_path)
    client = TestClient(app)
    client.get("/")
    valid_csrf = app.state.csrf_token

    bad = client.post(
        "/jobs/ingest-manual",
        data={
            "title": "QA Specialist",
            "company": "Ontario Public Service",
            "location": "Toronto, ON",
            "job_url": "https://www.gojobs.gov.on.ca/Preview.aspx?JobID=123456",
            "description": "Java Selenium testing",
            "csrf_token": "bad",
        },
    )
    assert bad.status_code == 403

    good = client.post(
        "/jobs/ingest-manual",
        data={
            "title": "QA Automation Specialist",
            "company": "Ontario Public Service",
            "location": "Toronto, ON",
            "job_url": "https://www.gojobs.gov.on.ca/Preview.aspx?JobID=123456",
            "description": "Java, Selenium WebDriver, REST API, SQL testing in Toronto.",
            "csrf_token": valid_csrf,
        },
        follow_redirects=False,
    )
    assert good.status_code == 303
    assert "queued" in good.headers.get("location", "")

    db: Database = app.state.db
    active = db.list_jobs(status="active")
    assert any(j["company"] == "Ontario Public Service" for j in active)
