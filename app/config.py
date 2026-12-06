"""Application configuration loaded from .env and config.yaml."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator


BASE_DIR = Path(__file__).resolve().parent.parent


class SearchQueryConfig(BaseModel):
    search_term: str
    location: str = "United States"
    is_remote: bool = True
    hours_old: int = 72
    results_wanted: int = 15


class SearchConfig(BaseModel):
    sites: list[str] = Field(default_factory=lambda: ["linkedin"])
    country: str = "USA"
    linkedin_fetch_description: bool = True
    queries: list[SearchQueryConfig] = Field(default_factory=list)
    recruiter_post_keywords: list[str] = Field(
        default_factory=lambda: ["QA Automation", "SDET", "Selenium Java"]
    )


class ScoringConfig(BaseModel):
    min_apply_score: float = Field(default=3.8, ge=1.0, le=5.0)
    max_tailor_per_run: int = Field(default=5, ge=1, le=50)
    max_per_company: int = Field(default=1, ge=1, le=10)


class FiltersConfig(BaseModel):
    require_gta_for_onsite_hybrid: bool = True
    gta_locations: list[str] = Field(
        default_factory=lambda: [
            "toronto",
            "mississauga",
            "brampton",
            "markham",
            "vaughan",
            "oakville",
            "burlington",
            "richmond hill",
            "scarborough",
            "north york",
            "etobicoke",
            "pickering",
            "ajax",
            "whitby",
            "oshawa",
            "milton",
            "newmarket",
            "aurora",
            "halton",
            "peel",
            "york region",
            "durham",
            "greater toronto",
            "gta",
        ]
    )
    block_us_visa_w2: bool = True
    max_applicants: int = Field(default=100, ge=1, le=5000)
    company_cooldown_days: int = Field(default=14, ge=0, le=365)


class SecurityConfig(BaseModel):
    allowlisted_domains: list[str] = Field(
        default_factory=lambda: [
            "linkedin.com",
            "greenhouse.io",
            "lever.co",
            "ashbyhq.com",
            "myworkdayjobs.com",
            "smartrecruiters.com",
            "icims.com",
            "bamboohr.com",
            "jobvite.com",
            "taleo.net",
            "workable.com",
            "recruitee.com",
            "wellfound.com",
            "indeed.com",
            "glassdoor.com",
            "gc.ca",
            "gov.on.ca",
            "ontario.ca",
            "toronto.ca",
            "mississauga.ca",
        ]
    )
    block_personal_email_contacts: bool = True
    max_jd_chars: int = Field(default=12000, ge=500, le=50000)


class MunicipalPortalConfig(BaseModel):
    name: str
    search_url: str
    default_location: str


class GovPortalConfig(BaseModel):
    enabled: bool = True
    gc_jobs_enabled: bool = True
    gc_jobs_queries: list[str] = Field(
        default_factory=lambda: [
            "Quality Assurance",
            "Test Automation",
            "Software Tester",
            "IT-02",
            "IT-03",
        ]
    )
    gc_jobs_max_per_query: int = Field(default=10, ge=1, le=30)
    municipal_portals: list[MunicipalPortalConfig] = Field(
        default_factory=lambda: [
            MunicipalPortalConfig(
                name="City of Toronto",
                search_url="https://jobs.toronto.ca/jobsatcity/search/",
                default_location="Toronto, Ontario, Canada",
            ),
            MunicipalPortalConfig(
                name="City of Mississauga",
                search_url="https://jobs.mississauga.ca/search/",
                default_location="Mississauga, Ontario, Canada",
            ),
        ]
    )
    municipal_keywords: list[str] = Field(
        default_factory=lambda: [
            "QA",
            "Quality Assurance",
            "Automation",
            "Software",
            "Testing",
        ]
    )


class LinkedInContentConfig(BaseModel):
    rss_feeds: list[str] = Field(
        default_factory=lambda: [
            "https://huggingface.co/blog/feed.xml",
            "https://github.blog/feed/",
            "https://hnrss.org/frontpage?points=150",
        ]
    )
    posts_per_run: int = Field(default=2, ge=1, le=10)
    target_keywords: list[str] = Field(
        default_factory=lambda: ["AI Engineering", "LLM Agents", "Python Backend"]
    )


class AppYamlConfig(BaseModel):
    search: SearchConfig = Field(default_factory=SearchConfig)
    scoring: ScoringConfig = Field(default_factory=ScoringConfig)
    filters: FiltersConfig = Field(default_factory=FiltersConfig)
    security: SecurityConfig = Field(default_factory=SecurityConfig)
    government: GovPortalConfig = Field(default_factory=GovPortalConfig)
    linkedin_content: LinkedInContentConfig = Field(default_factory=LinkedInContentConfig)


class Settings(BaseModel):
    base_dir: Path = BASE_DIR
    data_dir: Path = BASE_DIR / "data"
    agent_queue_dir: Path = BASE_DIR / "data" / "agent_queue"
    output_dir: Path = BASE_DIR / "output"
    resumes_dir: Path = BASE_DIR / "output" / "resumes"
    db_path: Path = BASE_DIR / "data" / "aiapply.db"
    master_resume_path: Path = BASE_DIR / "profile" / "master_resume.md"
    linkedin_voice_path: Path = BASE_DIR / "profile" / "linkedin_voice.md"
    config_path: Path = BASE_DIR / "config.yaml"

    # LLM settings
    llm_provider: Literal["antigravity", "gemini", "openai", "anthropic", "ollama"] = "antigravity"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str = "https://api.openai.com/v1"

    anthropic_api_key: str = ""
    anthropic_model: str = "claude-3-5-sonnet-latest"

    ollama_base_url: str = "http://localhost:11434/v1"
    ollama_model: str = "llama3.1"

    # Strictly send-only SMTP settings
    user_email: str = ""
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""

    # Dashboard settings (localhost only by default)
    dashboard_host: str = "127.0.0.1"
    dashboard_port: int = 8000

    # Optional official LinkedIn OAuth
    linkedin_client_id: str = ""
    linkedin_client_secret: str = ""
    linkedin_redirect_uri: str = "http://127.0.0.1:8000/linkedin/oauth/callback"
    linkedin_access_token: str = ""
    linkedin_person_urn: str = ""

    yaml_config: AppYamlConfig = Field(default_factory=AppYamlConfig)

    @field_validator("llm_provider", mode="before")
    @classmethod
    def _normalize_provider(cls, value: str) -> str:
        return (value or "antigravity").strip().lower()

    @property
    def dashboard_url(self) -> str:
        return f"http://{self.dashboard_host}:{self.dashboard_port}"

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.agent_queue_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.resumes_dir.mkdir(parents=True, exist_ok=True)

    def load_master_resume(self) -> str:
        if not self.master_resume_path.exists():
            raise FileNotFoundError(
                f"Master resume not found at {self.master_resume_path}. "
                "Create or populate profile/master_resume.md first."
            )
        return self.master_resume_path.read_text(encoding="utf-8")

    def load_linkedin_voice(self) -> str:
        if not self.linkedin_voice_path.exists():
            return ""
        return self.linkedin_voice_path.read_text(encoding="utf-8")


def load_settings(
    env_path: Path | None = None,
    config_path: Path | None = None,
    base_dir: Path | None = None,
) -> Settings:
    """Load Settings from .env and config.yaml."""
    root = base_dir or BASE_DIR
    resolved_env = env_path or (root / ".env")
    if resolved_env.exists():
        load_dotenv(dotenv_path=resolved_env, override=False)

    resolved_config = config_path or (root / "config.yaml")
    yaml_data: dict = {}
    if resolved_config.exists():
        with resolved_config.open("r", encoding="utf-8") as fh:
            yaml_data = yaml.safe_load(fh) or {}

    yaml_cfg = AppYamlConfig.model_validate(yaml_data)

    def _int_env(name: str, default: int) -> int:
        raw = os.getenv(name, "").strip()
        return int(raw) if raw else default

    settings = Settings(
        base_dir=root,
        data_dir=root / "data",
        agent_queue_dir=root / "data" / "agent_queue",
        output_dir=root / "output",
        resumes_dir=root / "output" / "resumes",
        db_path=root / "data" / "aiapply.db",
        master_resume_path=root / "profile" / "master_resume.md",
        linkedin_voice_path=root / "profile" / "linkedin_voice.md",
        config_path=resolved_config,
        llm_provider=os.getenv("LLM_PROVIDER", "antigravity"),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash",
        openai_api_key=os.getenv("OPENAI_API_KEY", "").strip(),
        openai_model=os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini",
        openai_base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").strip()
        or "https://api.openai.com/v1",
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", "").strip(),
        anthropic_model=os.getenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-latest").strip()
        or "claude-3-5-sonnet-latest",
        ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1").strip()
        or "http://localhost:11434/v1",
        ollama_model=os.getenv("OLLAMA_MODEL", "llama3.1").strip() or "llama3.1",
        user_email=os.getenv("USER_EMAIL", "").strip(),
        smtp_host=os.getenv("SMTP_HOST", "smtp.gmail.com").strip() or "smtp.gmail.com",
        smtp_port=_int_env("SMTP_PORT", 587),
        smtp_username=os.getenv("SMTP_USERNAME", "").strip(),
        smtp_password=os.getenv("SMTP_PASSWORD", "").strip(),
        dashboard_host=os.getenv("DASHBOARD_HOST", "127.0.0.1").strip() or "127.0.0.1",
        dashboard_port=_int_env("DASHBOARD_PORT", 8000),
        linkedin_client_id=os.getenv("LINKEDIN_CLIENT_ID", "").strip(),
        linkedin_client_secret=os.getenv("LINKEDIN_CLIENT_SECRET", "").strip(),
        linkedin_redirect_uri=os.getenv(
            "LINKEDIN_REDIRECT_URI", "http://127.0.0.1:8000/linkedin/oauth/callback"
        ).strip()
        or "http://127.0.0.1:8000/linkedin/oauth/callback",
        linkedin_access_token=os.getenv("LINKEDIN_ACCESS_TOKEN", "").strip(),
        linkedin_person_urn=os.getenv("LINKEDIN_PERSON_URN", "").strip(),
        yaml_config=yaml_cfg,
    )
    settings.ensure_directories()
    return settings
