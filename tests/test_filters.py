"""Tests for GTA location, US visa/W2 exclusion, applicant caps, and company normalization."""

from __future__ import annotations

import pytest

from app.config import FiltersConfig
from app.jobs.filters import (
    evaluate_job_filters,
    normalize_company_name,
    parse_applicant_count,
)
from app.models import JobPosting


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Over 200 applicants", 201),
        ("200+ applicants", 201),
        ("Be among the first 25 applicants", 25),
        ("101 applicants", 101),
        ("45 people clicked apply", 45),
        ("No count mentioned here", None),
    ],
)
def test_parse_applicant_count(text: str, expected: int | None) -> None:
    assert parse_applicant_count(text) == expected


def test_applicant_count_over_100_filtered() -> None:
    cfg = FiltersConfig(max_applicants=100)

    over = JobPosting(
        title="QA Automation Engineer",
        company="Acme",
        location="Toronto, ON",
        job_url="https://www.linkedin.com/jobs/view/1",
        applicant_count=101,
    )
    ok_over, reasons_over = evaluate_job_filters(over, cfg)
    assert ok_over is False
    assert any("too_many_applicants" in r for r in reasons_over)

    under = JobPosting(
        title="QA Automation Engineer",
        company="Acme",
        location="Toronto, ON",
        job_url="https://www.linkedin.com/jobs/view/2",
        applicant_count=85,
    )
    ok_under, _ = evaluate_job_filters(under, cfg)
    assert ok_under is True

    unknown = JobPosting(
        title="QA Automation Engineer",
        company="Acme",
        location="Toronto, ON",
        job_url="https://www.linkedin.com/jobs/view/3",
        applicant_count=None,
    )
    ok_unknown, _ = evaluate_job_filters(unknown, cfg)
    assert ok_unknown is True


def test_gta_location_filter_onsite_vs_remote() -> None:
    cfg = FiltersConfig()

    for city in ["Toronto, Ontario, Canada", "Mississauga, ON"]:
        gta_job = JobPosting(
            title="QA Engineer",
            company="LocalCo",
            location=city,
            is_remote=False,
            job_url="https://www.linkedin.com/jobs/view/10",
            description="Hybrid 3 days in office.",
        )
        ok, _ = evaluate_job_filters(gta_job, cfg)
        assert ok is True

    for non_gta in ["Vancouver, BC, Canada", "Montreal, QC, Canada"]:
        outside_job = JobPosting(
            title="QA Engineer",
            company="WestCo",
            location=non_gta,
            is_remote=False,
            job_url="https://www.linkedin.com/jobs/view/11",
            description="Onsite role.",
        )
        ok, reasons = evaluate_job_filters(outside_job, cfg)
        assert ok is False
        assert any("outside_gta_onsite_hybrid" in r for r in reasons)

    remote_any = JobPosting(
        title="Remote QA Engineer",
        company="NorthCo",
        location="Vancouver, BC, Canada",
        is_remote=True,
        job_url="https://www.linkedin.com/jobs/view/12",
        description="100% remote across Canada.",
    )
    ok_remote, _ = evaluate_job_filters(remote_any, cfg)
    assert ok_remote is True


@pytest.mark.parametrize(
    ("location", "description"),
    [
        ("Remote", "Contract role on W2 only. Must be authorized to work in the US."),
        ("Remote", "H1B sponsorship unavailable; US Citizen or Green Card required."),
        ("Remote", "Remote position; candidate must reside in the United States."),
        ("Austin, TX, United States", "Fully remote QA engineer."),
    ],
)
def test_us_visa_w2_blocker(location: str, description: str) -> None:
    cfg = FiltersConfig()
    job = JobPosting(
        title="SDET",
        company="USCo",
        location=location,
        is_remote=True,
        job_url="https://www.linkedin.com/jobs/view/20",
        description=description,
    )
    ok, reasons = evaluate_job_filters(job, cfg)
    assert ok is False
    assert any("us_visa_or_w2" in r or "us_location" in r for r in reasons)


def test_remote_canada_allowed() -> None:
    cfg = FiltersConfig()
    job = JobPosting(
        title="Senior QA Automation Engineer",
        company="MapleTech",
        location="Canada",
        is_remote=True,
        job_url="https://www.linkedin.com/jobs/view/21",
        description="Fully remote within Canada. Java and Selenium.",
    )
    ok, reasons = evaluate_job_filters(job, cfg)
    assert ok is True
    assert reasons == []


def test_normalize_company_name() -> None:
    assert normalize_company_name("Questrade Financial Group") == "questrade"
    assert normalize_company_name("Questrade Inc.") == "questrade"
    assert normalize_company_name("Questrade") == "questrade"
    assert normalize_company_name("OpenText Corporation") == "opentext"
