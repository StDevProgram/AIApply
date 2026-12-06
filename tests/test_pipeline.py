"""End-to-end integration test for job scan, scam quarantine, PDF rendering, and emailer."""

from __future__ import annotations

from pathlib import Path

from app.config import AppYamlConfig, SearchConfig, Settings
from app.db import Database
from app.jobs.base import JobSource
from app.llm.base import LLMProvider
from app.models import (
    ExperienceItem,
    JobEvaluation,
    JobPosting,
    ProjectItem,
    TailoredResumeData,
)
from app.pipeline import run_job_scan_pipeline


class _MockJobSource(JobSource):
    def fetch_jobs(self, search_config: SearchConfig) -> list[JobPosting]:
        return [
            JobPosting(
                external_id="legit-1",
                source="linkedin",
                title="Senior Software Engineer, AI Systems",
                company="Acme Cloud",
                location="Toronto, ON, Canada",
                is_remote=True,
                job_url="https://www.linkedin.com/jobs/view/4099887766",
                description=(
                    "We are looking for a Senior Software Engineer skilled in Python, "
                    "FastAPI, PostgreSQL, and production LLM evaluation pipelines."
                ),
            ),
            JobPosting(
                external_id="scam-1",
                source="linkedin",
                title="Instant Remote AI Reviewer",
                company="QuickPay",
                location="Remote",
                is_remote=True,
                job_url="https://bit.ly/instant-ai-scam",
                description=(
                    "Message us on Telegram @quickpay_hr or email hiring@gmail.com. "
                    "Pay a small registration fee for training."
                ),
            ),
        ]


class _MockLLM(LLMProvider):
    provider_name = "mock"

    def __init__(self) -> None:
        self.scored_titles: list[str] = []
        self.tailored_count = 0

    def generate_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        json_mode: bool = False,
    ) -> str:
        raise NotImplementedError

    def generate_structured(self, system_prompt, user_prompt, schema, temperature=0.15):
        if schema is JobEvaluation:
            self.scored_titles.append("scored")
            return JobEvaluation(
                overall_score=4.6,
                grade="A",
                role_match=4.8,
                skills_overlap=4.6,
                seniority_fit=4.5,
                domain_fit=4.5,
                matched_skills=["Python", "FastAPI", "PostgreSQL", "LLM Evaluation"],
                missing_skills=["Kubernetes"],
                red_flags=[],
                summary_reason="Strong overlap on Python/FastAPI and LLM evaluation guardrails.",
                recommended_action="apply",
            )
        if schema is TailoredResumeData:
            self.tailored_count += 1
            return TailoredResumeData(
                contact_name="Alex Rivera",
                contact_line="alex@example.com | Austin, TX | linkedin.com/in/alex",
                headline="Senior Software Engineer | Python, FastAPI & Production AI",
                summary="Senior Software Engineer with 6+ years building scalable FastAPI services and guarded LLM pipelines.",
                skills_grouped={
                    "Languages": ["Python", "TypeScript", "SQL"],
                    "AI & Backend": ["FastAPI", "Gemini API", "Pydantic", "PostgreSQL"],
                },
                experience=[
                    ExperienceItem(
                        title="Senior Software Engineer",
                        company="CloudPulse Systems",
                        location="Austin, TX",
                        dates="2023 - Present",
                        bullets=[
                            "Architected Python/FastAPI microservices handling 2M+ daily requests with 99.95% uptime.",
                            "Built structured LLM extraction and pytest evaluation suites cutting manual triage by 65%.",
                        ],
                    )
                ],
                projects=[
                    ProjectItem(
                        name="OpenEval Harness",
                        description="Evaluation harness for LLM schema adherence.",
                        highlights=["Compared Gemini, OpenAI, and Ollama models."],
                    )
                ],
                education=["B.S. in Computer Science, UT Austin, 2019"],
                certifications=["AWS Certified Developer - Associate"],
                ats_keywords_used=["Python", "FastAPI", "PostgreSQL", "LLM evaluation"],
                ats_keywords_missing=["Kubernetes"],
                cover_note="Excited to bring 6+ years of Python/FastAPI and guarded LLM pipeline experience to Acme Cloud.",
            )
        raise AssertionError(f"Unexpected schema {schema}")


def test_end_to_end_pipeline_quarantines_scam_and_renders_pdf(tmp_path: Path) -> None:
    profile_dir = tmp_path / "profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    resume_path = profile_dir / "master_resume.md"
    resume_path.write_text("# Alex Rivera\nSenior Python Engineer\n", encoding="utf-8")

    settings = Settings(
        base_dir=tmp_path,
        data_dir=tmp_path / "data",
        output_dir=tmp_path / "output",
        resumes_dir=tmp_path / "output" / "resumes",
        db_path=tmp_path / "data" / "aiapply.db",
        master_resume_path=resume_path,
        user_email="alex@example.com",
        yaml_config=AppYamlConfig(),
    )
    settings.ensure_directories()
    db = Database(settings.db_path)
    llm = _MockLLM()
    emailed_calls: list[dict] = []

    def _fake_email_sender(**kwargs) -> None:
        emailed_calls.append(kwargs)

    summary = run_job_scan_pipeline(
        settings=settings,
        db=db,
        job_source=_MockJobSource(),
        llm=llm,
        dry_run=False,
        send_emails=True,
        email_sender=_fake_email_sender,
    )

    assert summary.fetched == 2
    assert summary.quarantined == 1
    assert summary.scored == 1
    assert summary.tailored == 1
    assert summary.emailed == 1
    assert summary.errors == []

    # Verify scam job was quarantined and never scored/tailored/emailed
    quarantined = db.list_quarantined_or_warned_jobs()
    assert len(quarantined) == 1
    assert quarantined[0]["status"] == "quarantined"
    assert llm.tailored_count == 1

    # Verify legit job has real PDF > 5 KB starting with %PDF
    safe_jobs = db.list_jobs()
    assert len(safe_jobs) == 1
    legit = safe_jobs[0]
    assert legit["overall_score"] == 4.6
    assert legit["resume_pdf_path"] is not None
    pdf_file = Path(legit["resume_pdf_path"])
    assert pdf_file.exists()
    pdf_bytes = pdf_file.read_bytes()
    assert len(pdf_bytes) > 5000
    assert pdf_bytes.startswith(b"%PDF")

    # Verify emailer received the verified job and PDF attachment
    assert len(emailed_calls) == 1
    assert emailed_calls[0]["pdf_path"] == pdf_file
