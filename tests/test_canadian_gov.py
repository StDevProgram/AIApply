"""Tests for Canadian Federal, Ontario Provincial, and GTA Municipal government portals."""

from __future__ import annotations

import json
from pathlib import Path

from app.agent_bridge import fetch_and_audit_gov_jobs
from app.config import AppYamlConfig, SearchConfig, SecurityConfig, Settings
from app.db import Database
from app.jobs.base import JobSource
from app.jobs.canadian_gov import (
    parse_gc_job_detail_html,
    parse_successfactors_detail_html,
    parse_successfactors_search_html,
)
from app.models import JobPosting
from app.security.url_validator import validate_job_url


def test_gov_domains_pass_url_validator() -> None:
    allowlist = SecurityConfig().allowlisted_domains
    gov_urls = [
        "https://emploisfp-psjobs.cfp-psc.gc.ca/psrs-srfp/applicant/page1800?poster=2477917",
        "https://www.gojobs.gov.on.ca/Preview.aspx?JobID=123456",
        "https://www.jobbank.gc.ca/jobsearch/jobposting/40998877",
        "https://jobs.toronto.ca/jobsatcity/job/Toronto-QA-Analyst/607362417/",
        "https://jobs.mississauga.ca/job/Mississauga-QA-Specialist/607362418/",
    ]
    for url in gov_urls:
        ok, sanitized, flags = validate_job_url(url, allowlist)
        assert ok is True, f"Expected {url} to pass allowlist, got flags={flags}"
        assert sanitized is not None


def test_parse_gc_job_detail_html() -> None:
    html = """
    <main>
      <h1>IT-02 Quality Assurance &amp; Test Automation Specialist</h1>
      <p>Shared Services Canada</p>
      <div>Closing date: December 20, 2026</div>
      <div>Location</div>
      <div>Toronto (Ontario), Various locations (Telework)</div>
      <div>Salary</div>
      <div>$85,854 to $105,080</div>
      <div>Level</div>
      <div>IT-02</div>
      <div>Duties: Lead Java, Selenium, and REST API test automation.</div>
    </main>
    """
    posting = parse_gc_job_detail_html(
        html,
        "https://emploisfp-psjobs.cfp-psc.gc.ca/psrs-srfp/applicant/page1800?poster=999",
    )
    assert posting is not None
    assert posting.source == "gov_canada_federal"
    assert posting.title == "IT-02 Quality Assurance & Test Automation Specialist"
    assert posting.company == "Shared Services Canada"
    assert "Toronto (Ontario)" in posting.location
    assert posting.salary_text == "$85,854 to $105,080"
    assert posting.is_remote is True


def test_parse_successfactors_html() -> None:
    search_html = """
    <table>
      <tr><td><a class="jobTitle-link" href="/jobsatcity/job/Toronto-QA-Analyst/123/">QA Analyst</a></td></tr>
      <tr><td><a class="jobTitle-link" href="/jobsatcity/job/Toronto-QA-Analyst/123/">QA Analyst</a></td></tr>
      <tr><td><a class="jobTitle-link" href="/jobsatcity/job/Toronto-SDET/456/">Senior SDET</a></td></tr>
    </table>
    """
    links = parse_successfactors_search_html(
        search_html, "https://jobs.toronto.ca/jobsatcity/search/"
    )
    assert len(links) == 2
    assert links[0] == (
        "QA Analyst",
        "https://jobs.toronto.ca/jobsatcity/job/Toronto-QA-Analyst/123/",
    )

    detail_html = '<div class="jobdescription"><p>Automate tests using Java and Selenium.</p></div>'
    desc = parse_successfactors_detail_html(detail_html)
    assert "Java and Selenium" in desc


def test_fetch_and_audit_gov_jobs_filters_outside_gta(tmp_path: Path) -> None:
    settings = Settings(
        base_dir=tmp_path,
        data_dir=tmp_path / "data",
        agent_queue_dir=tmp_path / "data" / "agent_queue",
        output_dir=tmp_path / "output",
        resumes_dir=tmp_path / "output" / "resumes",
        db_path=tmp_path / "data" / "aiapply.db",
        yaml_config=AppYamlConfig(),
    )
    settings.ensure_directories()
    db = Database(settings.db_path)

    class _MockGovSource(JobSource):
        def fetch_jobs(self, search_config: SearchConfig) -> list[JobPosting]:
            return [
                JobPosting(
                    source="gov_canada_federal",
                    title="IT-02 QA Automation Engineer",
                    company="Canada Revenue Agency",
                    location="Toronto, Ontario, Canada",
                    is_remote=False,
                    job_url="https://emploisfp-psjobs.cfp-psc.gc.ca/psrs-srfp/applicant/page1800?poster=100",
                    description="Java, Selenium, and SQL validation.",
                ),
                JobPosting(
                    source="gov_canada_federal",
                    title="IT-02 Systems Analyst",
                    company="RCMP",
                    location="Calgary (Alberta)",
                    is_remote=False,
                    job_url="https://emploisfp-psjobs.cfp-psc.gc.ca/psrs-srfp/applicant/page1800?poster=200",
                    description="Onsite in Calgary, Alberta.",
                ),
                JobPosting(
                    source="gov_municipal_gta",
                    title="QA Automation Specialist",
                    company="City of Mississauga",
                    location="Mississauga, Ontario, Canada",
                    is_remote=False,
                    job_url="https://jobs.mississauga.ca/job/Mississauga-QA/300/",
                    description="Hybrid 3 days onsite in Mississauga.",
                ),
            ]

    res = fetch_and_audit_gov_jobs(settings=settings, db=db, gov_source=_MockGovSource())
    assert res["fetched"] == 3
    assert res["filtered_out"] == 1
    assert res["queued_for_scoring"] == 2

    queued = json.loads(Path(res["queue_path"]).read_text(encoding="utf-8"))
    companies = {item["company"] for item in queued}
    assert companies == {"Canada Revenue Agency", "City of Mississauga"}
