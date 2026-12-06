"""Tests for the Antigravity Chat Mode JSON queue bridge."""

from __future__ import annotations

import json
from pathlib import Path

from app.agent_bridge import (
    fetch_and_audit_jobs,
    ingest_agent_evaluations,
    ingest_agent_linkedin_drafts,
    ingest_agent_seo_report,
    ingest_agent_tailored_resumes,
    ingest_recruiter_posts,
)
from app.config import AppYamlConfig, SearchConfig, Settings
from app.db import Database
from app.jobs.base import JobSource
from app.models import JobPosting


class _MockSource(JobSource):
    def fetch_jobs(self, search_config: SearchConfig) -> list[JobPosting]:
        return [
            JobPosting(
                title="Staff Python AI Engineer",
                company="SafeTech Labs",
                location="Remote",
                is_remote=True,
                job_url="https://www.linkedin.com/jobs/view/5551234",
                description="Looking for Python, FastAPI, Pydantic, and LLM Guardrails.",
            ),
            JobPosting(
                title="Data Entry WhatsApp Trap",
                company="SketchyCo",
                location="Remote",
                is_remote=True,
                job_url="https://bit.ly/sketchy-job",
                description="Message us on WhatsApp wa.me/12345 or email hr@gmail.com.",
            ),
        ]


def _make_settings(tmp_path: Path) -> Settings:
    settings = Settings(
        base_dir=tmp_path,
        data_dir=tmp_path / "data",
        agent_queue_dir=tmp_path / "data" / "agent_queue",
        output_dir=tmp_path / "output",
        resumes_dir=tmp_path / "output" / "resumes",
        db_path=tmp_path / "data" / "aiapply.db",
        user_email="alex@example.com",
        yaml_config=AppYamlConfig(),
    )
    settings.ensure_directories()
    return settings


def test_agent_bridge_job_workflow_end_to_end(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    db = Database(settings.db_path)

    # 1. Fetch & audit
    fetch_res = fetch_and_audit_jobs(settings=settings, db=db, job_source=_MockSource())
    assert fetch_res["fetched"] == 2
    assert fetch_res["quarantined"] == 1
    assert fetch_res["queued_for_scoring"] == 1

    pending_path = Path(fetch_res["queue_path"])
    pending = json.loads(pending_path.read_text(encoding="utf-8"))
    assert len(pending) == 1
    safe_job_id = pending[0]["job_id"]
    assert pending[0]["company"] == "SafeTech Labs"

    quarantined_rows = db.list_quarantined_or_warned_jobs()
    assert len(quarantined_rows) == 1
    quarantined_id = quarantined_rows[0]["id"]

    # 2. Ingest evaluations (including an attempt on quarantined_id which must be ignored)
    eval_path = settings.agent_queue_dir / "evaluations.json"
    eval_path.write_text(
        json.dumps(
            {
                "evaluations": [
                    {
                        "job_id": safe_job_id,
                        "evaluation": {
                            "overall_score": 4.7,
                            "grade": "A",
                            "role_match": 4.8,
                            "skills_overlap": 4.7,
                            "seniority_fit": 4.6,
                            "domain_fit": 4.7,
                            "matched_skills": ["Python", "FastAPI", "Pydantic"],
                            "missing_skills": [],
                            "red_flags": [],
                            "summary_reason": "Strong Python/AI fit.",
                            "recommended_action": "apply",
                        },
                    },
                    {
                        "job_id": quarantined_id,
                        "evaluation": {
                            "overall_score": 4.9,
                            "grade": "A",
                            "role_match": 5.0,
                            "skills_overlap": 5.0,
                            "seniority_fit": 5.0,
                            "domain_fit": 5.0,
                            "matched_skills": [],
                            "missing_skills": [],
                            "red_flags": [],
                            "summary_reason": "Should be ignored because quarantined.",
                            "recommended_action": "apply",
                        },
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    eval_res = ingest_agent_evaluations(settings=settings, input_path=eval_path, db=db)
    assert eval_res["saved"] == 1
    assert eval_res["skipped_invalid"] == 1
    assert eval_res["ready_to_tailor"] == 1

    to_tailor = json.loads(Path(eval_res["to_tailor_path"]).read_text(encoding="utf-8"))
    assert len(to_tailor) == 1
    assert to_tailor[0]["job_id"] == safe_job_id

    # 3. Ingest tailored resumes (refuses quarantined_id, renders PDF & emails safe_job_id)
    resume_payload = {
        "resumes": [
            {
                "job_id": quarantined_id,
                "resume": {
                    "contact_name": "Alex Rivera",
                    "contact_line": "alex@example.com",
                    "headline": "Engineer",
                    "summary": "Should be blocked",
                    "cover_note": "Blocked",
                },
            },
            {
                "job_id": safe_job_id,
                "resume": {
                    "contact_name": "Alex Rivera",
                    "contact_line": "alex@example.com | Austin, TX",
                    "headline": "Staff Python & AI Engineer",
                    "summary": "6+ years building guarded FastAPI and LLM systems.",
                    "skills_grouped": {"Core": ["Python", "FastAPI", "Pydantic"]},
                    "experience": [
                        {
                            "title": "Senior Software Engineer",
                            "company": "CloudPulse Systems",
                            "location": "Austin, TX",
                            "dates": "2023 - Present",
                            "bullets": ["Built FastAPI services handling 2M+ daily requests."],
                        }
                    ],
                    "projects": [],
                    "education": ["B.S. Computer Science, UT Austin"],
                    "certifications": [],
                    "ats_keywords_used": ["Python", "FastAPI", "Pydantic"],
                    "ats_keywords_missing": [],
                    "cover_note": "Excited to contribute FastAPI and guardrail expertise to SafeTech Labs.",
                },
            },
        ]
    }
    resumes_path = settings.agent_queue_dir / "tailored_resumes.json"
    resumes_path.write_text(json.dumps(resume_payload), encoding="utf-8")

    emailed_calls: list[dict] = []

    def _fake_email(**kwargs) -> None:
        emailed_calls.append(kwargs)

    resume_res = ingest_agent_tailored_resumes(
        settings=settings,
        input_path=resumes_path,
        db=db,
        send_emails=True,
        email_sender=_fake_email,
    )
    assert resume_res["skipped_blocked"] == 1
    assert resume_res["rendered_pdf"] == 1
    assert resume_res["emailed"] == 1
    assert resume_res["errors"] == []

    job_row = db.get_job(safe_job_id)
    assert job_row is not None
    pdf_file = Path(job_row["resume_pdf_path"])
    assert pdf_file.exists()
    pdf_bytes = pdf_file.read_bytes()
    assert len(pdf_bytes) > 5000
    assert pdf_bytes.startswith(b"%PDF")
    assert len(emailed_calls) == 1


def test_agent_bridge_linkedin_and_seo(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    db = Database(settings.db_path)

    li_path = settings.agent_queue_dir / "linkedin_drafts.json"
    li_path.write_text(
        json.dumps(
            {
                "posts": [
                    {
                        "title": "Why URL Allowlists Matter",
                        "hook": "Most AI job agents blindly trust scraped links.",
                        "body": "Here is how deterministic allowlists prevent phishing. How do you guard yours?",
                        "hashtags": ["AIEngineering", "Python"],
                        "best_time_hint": "Tue 9 AM",
                        "source_topic": "Security",
                        "target_recruiter_signal": "Security-minded AI engineer",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    emailed_digests: list[dict] = []
    draft_ids = ingest_agent_linkedin_drafts(
        settings=settings,
        input_path=li_path,
        db=db,
        send_emails=True,
        email_sender=lambda **kw: emailed_digests.append(kw),
    )
    assert len(draft_ids) == 1
    assert len(emailed_digests) == 1
    drafts = db.list_linkedin_drafts()
    assert drafts[0]["approval_status"] == "draft"

    seo_path = settings.agent_queue_dir / "seo_report.json"
    seo_path.write_text(
        json.dumps(
            {
                "top_missing_keywords": ["Kubernetes", "LangGraph"],
                "headline_options": ["Senior Python & AI Systems Engineer | FastAPI & LLM Guardrails"],
                "about_improvements": ["Lead with 2M+ daily requests metric."],
                "skills_to_pin": ["Python", "FastAPI", "LLM Evaluation"],
                "search_visibility_tips": ["Add Open to Work quietly for recruiters."],
            }
        ),
        encoding="utf-8",
    )
    report_id = ingest_agent_seo_report(settings=settings, input_path=seo_path, db=db)
    assert report_id >= 1
    latest = db.get_latest_profile_seo_report()
    assert latest is not None
    assert "Python" in latest["report"]["skills_to_pin"]


def test_max_per_company_and_recruiter_posts(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    db = Database(settings.db_path)

    class _DupCompanySource(JobSource):
        def fetch_jobs(self, search_config: SearchConfig) -> list[JobPosting]:
            return [
                JobPosting(
                    title="Senior QA Engineer",
                    company="Questrade Financial Group",
                    location="Toronto, ON",
                    is_remote=False,
                    job_url="https://www.linkedin.com/jobs/view/1001",
                    description="Java Selenium API SQL.",
                ),
                JobPosting(
                    title="QA Automation Engineer",
                    company="Questrade Inc.",
                    location="Toronto, ON",
                    is_remote=False,
                    job_url="https://www.linkedin.com/jobs/view/1002",
                    description="Java Selenium Postman.",
                ),
            ]

    fetch_res = fetch_and_audit_jobs(settings=settings, db=db, job_source=_DupCompanySource())
    assert fetch_res["queued_for_scoring"] == 2
    pending = json.loads(Path(fetch_res["queue_path"]).read_text(encoding="utf-8"))
    id1, id2 = pending[0]["job_id"], pending[1]["job_id"]

    eval_path = settings.agent_queue_dir / "evals_same_co.json"
    eval_path.write_text(
        json.dumps(
            {
                "evaluations": [
                    {
                        "job_id": id1,
                        "evaluation": {
                            "overall_score": 4.4,
                            "grade": "B",
                            "role_match": 4.5,
                            "skills_overlap": 4.4,
                            "seniority_fit": 4.4,
                            "domain_fit": 4.3,
                            "matched_skills": ["Java"],
                            "missing_skills": [],
                            "red_flags": [],
                            "summary_reason": "Strong fit",
                            "recommended_action": "apply",
                        },
                    },
                    {
                        "job_id": id2,
                        "evaluation": {
                            "overall_score": 4.1,
                            "grade": "B",
                            "role_match": 4.2,
                            "skills_overlap": 4.0,
                            "seniority_fit": 4.1,
                            "domain_fit": 4.0,
                            "matched_skills": ["Java"],
                            "missing_skills": [],
                            "red_flags": [],
                            "summary_reason": "Good fit",
                            "recommended_action": "apply",
                        },
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    eval_res = ingest_agent_evaluations(settings=settings, input_path=eval_path, db=db)
    assert eval_res["saved"] == 2
    assert eval_res["skipped_same_company"] == 1
    assert eval_res["ready_to_tailor"] == 1
    to_tailor = json.loads(Path(eval_res["to_tailor_path"]).read_text(encoding="utf-8"))
    assert to_tailor[0]["job_id"] == id1

    # Recruiter posts ingestion: 1 valid GTA/Remote Canada, 1 US W2 filtered, 1 scam quarantined
    rec_path = settings.agent_queue_dir / "recruiter_posts.json"
    rec_path.write_text(
        json.dumps(
            {
                "posts": [
                    {
                        "author_name": "Jane Doe",
                        "title": "Senior QA Automation Lead",
                        "company": "FinServe Toronto",
                        "location": "Toronto, ON",
                        "is_remote": False,
                        "post_url": "https://www.linkedin.com/posts/janedoe_qa-activity-123",
                        "post_text": "Hiring a Senior QA Automation Lead in Toronto (Java, Selenium, REST Assured).",
                    },
                    {
                        "author_name": "US Recruiter",
                        "title": "SDET",
                        "company": "USStaffing",
                        "location": "Remote",
                        "is_remote": True,
                        "post_url": "https://www.linkedin.com/posts/usrec_sdet-activity-456",
                        "post_text": "Remote SDET on W2 only, US Citizen required.",
                    },
                    {
                        "author_name": "Scam Account",
                        "title": "QA Tester",
                        "company": "QuickCo",
                        "location": "Remote",
                        "is_remote": True,
                        "post_url": "https://www.linkedin.com/posts/scam_qa-activity-789",
                        "post_text": "DM me on WhatsApp or email hr@gmail.com.",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    rec_res = ingest_recruiter_posts(settings=settings, input_path=rec_path, db=db)
    assert rec_res["ingested"] == 3
    assert rec_res["quarantined"] == 1
    assert rec_res["filtered_out"] == 1

    pending_safe = db.list_jobs(status="pending_review")
    recruiter_jobs = [j for j in pending_safe if j["source"] == "linkedin_recruiter_post"]
    assert len(recruiter_jobs) == 1
    assert recruiter_jobs[0]["company"] == "FinServe Toronto"

    skipped_jobs = db.list_jobs(status="skipped")
    assert any(j["company"] == "USStaffing" for j in skipped_jobs)

    pending_queue = json.loads(Path(rec_res["queue_path"]).read_text(encoding="utf-8"))
    queued_companies = {item["company"] for item in pending_queue}
    assert "FinServe Toronto" in queued_companies
    assert "USStaffing" not in queued_companies

