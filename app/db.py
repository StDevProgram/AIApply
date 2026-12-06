"""SQLite persistence layer for AIApply using parameterized queries only."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.jobs.filters import normalize_company_name
from app.models import (
    JobEvaluation,
    JobPosting,
    LinkedInPostDraft,
    ProfileSEOReport,
    SecurityAuditResult,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    """Thread-safe SQLite wrapper using WAL mode and explicit parameterized SQL."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dedupe_hash TEXT NOT NULL UNIQUE,
                    source TEXT NOT NULL,
                    title TEXT NOT NULL,
                    company TEXT NOT NULL DEFAULT '',
                    location TEXT NOT NULL DEFAULT '',
                    is_remote INTEGER NOT NULL DEFAULT 0,
                    job_url TEXT NOT NULL,
                    sanitized_url TEXT,
                    description_sanitized TEXT NOT NULL DEFAULT '',
                    security_status TEXT NOT NULL,
                    security_risk_score INTEGER NOT NULL DEFAULT 0,
                    security_flags_json TEXT NOT NULL DEFAULT '[]',
                    overall_score REAL,
                    grade TEXT,
                    evaluation_json TEXT,
                    status TEXT NOT NULL DEFAULT 'pending_review',
                    resume_md_path TEXT,
                    resume_pdf_path TEXT,
                    cover_note TEXT,
                    applicant_count INTEGER,
                    emailed_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
                CREATE INDEX IF NOT EXISTS idx_jobs_score ON jobs(overall_score DESC);

                CREATE TABLE IF NOT EXISTS linkedin_drafts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    draft_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    hashtags TEXT NOT NULL DEFAULT '',
                    target_post_url TEXT,
                    target_post_snippet TEXT,
                    source_topic TEXT NOT NULL DEFAULT '',
                    approval_status TEXT NOT NULL DEFAULT 'draft',
                    linkedin_post_urn TEXT,
                    emailed_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS profile_seo_reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    report_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    entity_type TEXT NOT NULL DEFAULT '',
                    entity_id INTEGER,
                    details_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                """
            )
            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(jobs)").fetchall()
            }
            if "applicant_count" not in cols:
                conn.execute("ALTER TABLE jobs ADD COLUMN applicant_count INTEGER")

    def log_event(
        self,
        event_type: str,
        entity_type: str = "",
        entity_id: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> int:
        now = _utc_now()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO audit_log (event_type, entity_type, entity_id, details_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (event_type, entity_type, entity_id, json.dumps(details or {}), now),
            )
            return int(cur.lastrowid)

    def get_job_by_hash(self, dedupe_hash: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE dedupe_hash = ?", (dedupe_hash,)
            ).fetchone()
            return self._deserialize_job(row) if row else None

    def get_job(self, job_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return self._deserialize_job(row) if row else None

    def upsert_job(
        self,
        job: JobPosting,
        audit: SecurityAuditResult,
        description_sanitized: str,
        evaluation: JobEvaluation | None = None,
        status: str | None = None,
        resume_md_path: str | None = None,
        resume_pdf_path: str | None = None,
        cover_note: str | None = None,
    ) -> int:
        now = _utc_now()
        resolved_status = status or (
            "quarantined" if audit.status == "blocked" else "pending_review"
        )
        eval_json = evaluation.model_dump_json() if evaluation else None
        overall_score = evaluation.overall_score if evaluation else None
        grade = evaluation.grade if evaluation else None
        flags_json = json.dumps(audit.flags)

        existing = self.get_job_by_hash(job.dedupe_hash)
        with self._connect() as conn:
            if existing:
                conn.execute(
                    """
                    UPDATE jobs SET
                        source = ?,
                        title = ?,
                        company = ?,
                        location = ?,
                        is_remote = ?,
                        job_url = ?,
                        sanitized_url = ?,
                        description_sanitized = ?,
                        security_status = ?,
                        security_risk_score = ?,
                        security_flags_json = ?,
                        overall_score = COALESCE(?, overall_score),
                        grade = COALESCE(?, grade),
                        evaluation_json = COALESCE(?, evaluation_json),
                        status = ?,
                        resume_md_path = COALESCE(?, resume_md_path),
                        resume_pdf_path = COALESCE(?, resume_pdf_path),
                        cover_note = COALESCE(?, cover_note),
                        applicant_count = COALESCE(?, applicant_count),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        job.source,
                        job.title,
                        job.company,
                        job.location,
                        int(job.is_remote),
                        job.job_url,
                        audit.sanitized_url,
                        description_sanitized,
                        audit.status,
                        audit.risk_score,
                        flags_json,
                        overall_score,
                        grade,
                        eval_json,
                        resolved_status,
                        resume_md_path,
                        resume_pdf_path,
                        cover_note,
                        job.applicant_count,
                        now,
                        existing["id"],
                    ),
                )
                return int(existing["id"])

            cur = conn.execute(
                """
                INSERT INTO jobs (
                    dedupe_hash, source, title, company, location, is_remote,
                    job_url, sanitized_url, description_sanitized,
                    security_status, security_risk_score, security_flags_json,
                    overall_score, grade, evaluation_json, status,
                    resume_md_path, resume_pdf_path, cover_note, applicant_count,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job.dedupe_hash,
                    job.source,
                    job.title,
                    job.company,
                    job.location,
                    int(job.is_remote),
                    job.job_url,
                    audit.sanitized_url,
                    description_sanitized,
                    audit.status,
                    audit.risk_score,
                    flags_json,
                    overall_score,
                    grade,
                    eval_json,
                    resolved_status,
                    resume_md_path,
                    resume_pdf_path,
                    cover_note,
                    job.applicant_count,
                    now,
                    now,
                ),
            )
            return int(cur.lastrowid)

    def mark_job_emailed(self, job_id: int) -> None:
        now = _utc_now()
        with self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET emailed_at = ?, updated_at = ? WHERE id = ?",
                (now, now, job_id),
            )

    def update_job_status(self, job_id: int, status: str) -> bool:
        allowed = {
            "pending_review",
            "approved_to_apply",
            "applied",
            "interview",
            "rejected",
            "skipped",
            "quarantined",
        }
        if status not in allowed:
            raise ValueError(f"Unsupported job status: {status}")
        now = _utc_now()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE jobs SET status = ?, updated_at = ? WHERE id = ?",
                (status, now, job_id),
            )
            return cur.rowcount > 0

    def list_unscored_safe_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM jobs
                WHERE status NOT IN ('quarantined', 'skipped')
                  AND security_status != 'blocked'
                  AND overall_score IS NULL
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [self._deserialize_job(r) for r in rows]

    def update_job_evaluation(
        self, job_id: int, evaluation: JobEvaluation, status: str
    ) -> bool:
        now = _utc_now()
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE jobs SET
                    overall_score = ?,
                    grade = ?,
                    evaluation_json = ?,
                    status = ?,
                    updated_at = ?
                WHERE id = ?
                  AND status != 'quarantined'
                  AND security_status != 'blocked'
                """,
                (
                    evaluation.overall_score,
                    evaluation.grade,
                    evaluation.model_dump_json(),
                    status,
                    now,
                    job_id,
                ),
            )
            return cur.rowcount > 0

    def update_job_tailored_resume(
        self,
        job_id: int,
        resume_md_path: str | None,
        resume_pdf_path: str | None,
        cover_note: str,
    ) -> bool:
        now = _utc_now()
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE jobs SET
                    resume_md_path = COALESCE(?, resume_md_path),
                    resume_pdf_path = COALESCE(?, resume_pdf_path),
                    cover_note = ?,
                    updated_at = ?
                WHERE id = ?
                  AND status != 'quarantined'
                  AND security_status != 'blocked'
                """,
                (resume_md_path, resume_pdf_path, cover_note, now, job_id),
            )
            return cur.rowcount > 0

    def list_jobs(
        self,
        status: str | None = None,
        min_score: float | None = None,
        include_quarantined: bool = False,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status == "active":
            clauses.append("status NOT IN ('quarantined', 'skipped')")
        elif status and status != "all":
            clauses.append("status = ?")
            params.append(status)
        elif not include_quarantined:
            clauses.append("status != 'quarantined'")

        if min_score is not None:
            clauses.append("overall_score >= ?")
            params.append(min_score)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT * FROM jobs
            {where_sql}
            ORDER BY COALESCE(overall_score, 0) DESC, created_at DESC
            LIMIT ?
        """
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
            return [self._deserialize_job(r) for r in rows]

    def list_quarantined_or_warned_jobs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM jobs
                WHERE security_status IN ('blocked', 'warn') OR status = 'quarantined'
                ORDER BY security_risk_score DESC, created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [self._deserialize_job(r) for r in rows]

    def get_dashboard_stats(self) -> dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM jobs GROUP BY status"
            ).fetchall()
            counts = {row["status"]: int(row["cnt"]) for row in rows}
            total_safe = sum(
                cnt for st, cnt in counts.items() if st != "quarantined"
            )
            return {
                "total_matched": total_safe,
                "pending_review": counts.get("pending_review", 0)
                + counts.get("approved_to_apply", 0),
                "applied": counts.get("applied", 0) + counts.get("interview", 0),
                "quarantined": counts.get("quarantined", 0),
                "skipped": counts.get("skipped", 0),
            }

    def get_recently_tailored_companies(self, days: int = 14) -> dict[str, int]:
        """Count already-tailored/applied roles per normalized company within cooldown window."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(
            timespec="seconds"
        )
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT company FROM jobs
                WHERE (
                    resume_pdf_path IS NOT NULL
                    OR resume_md_path IS NOT NULL
                    OR status IN ('applied', 'interview')
                )
                  AND updated_at >= ?
                """,
                (cutoff,),
            ).fetchall()
        counts: dict[str, int] = {}
        for row in rows:
            norm = normalize_company_name(row["company"])
            if norm:
                counts[norm] = counts.get(norm, 0) + 1
        return counts

    def create_linkedin_draft(
        self,
        draft: LinkedInPostDraft,
        draft_type: str = "post",
        target_post_url: str | None = None,
        target_post_snippet: str | None = None,
    ) -> int:
        now = _utc_now()
        full_body = f"{draft.hook.strip()}\n\n{draft.body.strip()}".strip()
        hashtags_str = " ".join(
            tag if tag.startswith("#") else f"#{tag}" for tag in draft.hashtags
        )
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO linkedin_drafts (
                    draft_type, title, content, hashtags, target_post_url,
                    target_post_snippet, source_topic, approval_status,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?)
                """,
                (
                    draft_type,
                    draft.title,
                    full_body,
                    hashtags_str,
                    target_post_url,
                    target_post_snippet,
                    draft.source_topic,
                    now,
                    now,
                ),
            )
            return int(cur.lastrowid)

    def create_raw_linkedin_draft(
        self,
        draft_type: str,
        title: str,
        content: str,
        hashtags: str = "",
        target_post_url: str | None = None,
        target_post_snippet: str | None = None,
        source_topic: str = "",
    ) -> int:
        now = _utc_now()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO linkedin_drafts (
                    draft_type, title, content, hashtags, target_post_url,
                    target_post_snippet, source_topic, approval_status,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?)
                """,
                (
                    draft_type,
                    title,
                    content,
                    hashtags,
                    target_post_url,
                    target_post_snippet,
                    source_topic,
                    now,
                    now,
                ),
            )
            return int(cur.lastrowid)

    def get_linkedin_draft(self, draft_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM linkedin_drafts WHERE id = ?", (draft_id,)
            ).fetchone()
            return dict(row) if row else None

    def list_linkedin_drafts(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM linkedin_drafts ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def update_linkedin_draft(
        self,
        draft_id: int,
        content: str | None = None,
        hashtags: str | None = None,
        approval_status: str | None = None,
        linkedin_post_urn: str | None = None,
    ) -> bool:
        allowed = {"draft", "approved", "published", "copied", "discarded"}
        if approval_status and approval_status not in allowed:
            raise ValueError(f"Unsupported draft status: {approval_status}")
        now = _utc_now()
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE linkedin_drafts SET
                    content = COALESCE(?, content),
                    hashtags = COALESCE(?, hashtags),
                    approval_status = COALESCE(?, approval_status),
                    linkedin_post_urn = COALESCE(?, linkedin_post_urn),
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    content,
                    hashtags,
                    approval_status,
                    linkedin_post_urn,
                    now,
                    draft_id,
                ),
            )
            return cur.rowcount > 0

    def mark_linkedin_draft_emailed(self, draft_id: int) -> None:
        now = _utc_now()
        with self._connect() as conn:
            conn.execute(
                "UPDATE linkedin_drafts SET emailed_at = ?, updated_at = ? WHERE id = ?",
                (now, now, draft_id),
            )

    def save_profile_seo_report(self, report: ProfileSEOReport) -> int:
        now = _utc_now()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO profile_seo_reports (report_json, created_at) VALUES (?, ?)",
                (report.model_dump_json(), now),
            )
            return int(cur.lastrowid)

    def get_latest_profile_seo_report(self) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM profile_seo_reports ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
            if not row:
                return None
            return {
                "id": row["id"],
                "report": json.loads(row["report_json"]),
                "created_at": row["created_at"],
            }

    def list_audit_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_log ORDER BY created_at DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for row in rows:
                item = dict(row)
                try:
                    item["details"] = json.loads(item["details_json"])
                except json.JSONDecodeError:
                    item["details"] = {}
                out.append(item)
            return out

    @staticmethod
    def _deserialize_job(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["is_remote"] = bool(item["is_remote"])
        try:
            item["security_flags"] = json.loads(item.get("security_flags_json") or "[]")
        except json.JSONDecodeError:
            item["security_flags"] = []
        if item.get("evaluation_json"):
            try:
                item["evaluation"] = json.loads(item["evaluation_json"])
            except json.JSONDecodeError:
                item["evaluation"] = None
        else:
            item["evaluation"] = None
        return item
