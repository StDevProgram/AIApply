"""Pluggable job source interface."""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.config import SearchConfig
from app.models import JobPosting


class JobSource(ABC):
    """Abstract base class for job portal fetchers."""

    @abstractmethod
    def fetch_jobs(self, search_config: SearchConfig) -> list[JobPosting]:
        """Fetch raw job postings according to search configuration."""
