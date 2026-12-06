"""Strictly send-only emailer for human-in-the-loop approvals."""

from app.emailer.sender import (
    SecurityError,
    send_email,
    send_job_action_email,
    send_linkedin_digest_email,
    send_test_email,
)

__all__ = [
    "SecurityError",
    "send_email",
    "send_job_action_email",
    "send_linkedin_digest_email",
    "send_test_email",
]
