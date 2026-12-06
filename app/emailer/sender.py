"""Strictly send-only SMTP emailer locked exclusively to USER_EMAIL."""

from __future__ import annotations

import html
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

from app.config import Settings
from app.models import (
    JobEvaluation,
    JobPosting,
    LinkedInPostDraft,
    SecurityAuditResult,
    TailoredResumeData,
)


class SecurityError(RuntimeError):
    """Raised when an outbound email violates single-recipient lock or safety policy."""


def send_email(
    settings: Settings,
    recipient: str,
    subject: str,
    plain_body: str,
    html_body: str,
    attachments: list[Path] | None = None,
) -> None:
    """
    Send an email strictly to the configured USER_EMAIL via SMTP.

    AIApply never reads inbound email (no IMAP/POP3) and refuses to send to any
    recipient other than settings.user_email.
    """
    configured_user = (settings.user_email or "").strip().lower()
    target = (recipient or "").strip().lower()
    if not configured_user:
        raise SecurityError("USER_EMAIL is not configured in .env.")
    if target != configured_user:
        raise SecurityError(
            f"Blocked outbound email to unauthorized recipient '{recipient}'. "
            f"AIApply is locked strictly to USER_EMAIL ({settings.user_email})."
        )
    if not settings.smtp_username or not settings.smtp_password:
        raise RuntimeError(
            "SMTP_USERNAME and SMTP_PASSWORD must be configured in .env to send emails."
        )

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.smtp_username
    msg["To"] = settings.user_email
    msg.set_content(plain_body)
    msg.add_alternative(html_body, subtype="html")

    for path in attachments or []:
        p = Path(path)
        if not p.exists() or not p.is_file():
            continue
        data = p.read_bytes()
        if p.suffix.lower() == ".pdf":
            maintype, subtype = "application", "pdf"
        elif p.suffix.lower() in {".md", ".txt"}:
            maintype, subtype = "text", "plain"
        else:
            maintype, subtype = "application", "octet-stream"
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=p.name)

    context = ssl.create_default_context()
    if settings.smtp_port == 465:
        with smtplib.SMTP_SSL(
            settings.smtp_host, settings.smtp_port, context=context, timeout=30
        ) as server:
            server.login(settings.smtp_username, settings.smtp_password)
            server.send_message(msg)
    else:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30) as server:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
            server.login(settings.smtp_username, settings.smtp_password)
            server.send_message(msg)


def send_job_action_email(
    settings: Settings,
    job_id: int,
    job: JobPosting,
    audit: SecurityAuditResult,
    evaluation: JobEvaluation,
    tailored: TailoredResumeData,
    pdf_path: Path | None,
    md_path: Path | None,
) -> None:
    """Send a human-approval email with verified apply link and tailored resume attachment."""
    apply_url = audit.sanitized_url or job.job_url
    review_url = f"{settings.dashboard_url}/jobs/{job_id}"
    subject = (
        f"[AIApply {evaluation.overall_score:.1f}/5.0 | Grade {evaluation.grade}] "
        f"{job.title} at {job.company or 'Company'}"
    )

    matched_str = ", ".join(evaluation.matched_skills) or "None listed"
    missing_str = ", ".join(evaluation.missing_skills) or "None"
    flags_str = ", ".join(audit.flags) if audit.flags else "Passed all URL & anti-scam checks"

    plain_body = (
        "HUMAN ACTION REQUIRED — Nothing has been submitted automatically.\n\n"
        f"Role: {job.title}\n"
        f"Company: {job.company}\n"
        f"Location: {job.location} (Remote: {job.is_remote})\n"
        f"Match Score: {evaluation.overall_score:.1f}/5.0 (Grade {evaluation.grade})\n"
        f"Security Audit: {audit.status.upper()} (Risk {audit.risk_score}/100 — {flags_str})\n\n"
        f"Why it fits:\n{evaluation.summary_reason}\n\n"
        f"Matched Skills: {matched_str}\n"
        f"Honest Gaps: {missing_str}\n\n"
        f"Suggested Cover Note:\n{tailored.cover_note}\n\n"
        f"Verified Apply Link:\n{apply_url}\n\n"
        f"Review & Mark Status in Local Dashboard:\n{review_url}\n"
    )

    badge_color = "#16a34a" if audit.status == "safe" else "#d97706"
    esc = html.escape
    html_body = f"""<!DOCTYPE html>
<html>
<body style="font-family: Segoe UI, Arial, sans-serif; color: #1f2937; line-height: 1.5; max-width: 680px; margin: 0 auto; padding: 16px;">
  <div style="background: #eff6ff; border-left: 4px solid #2563eb; padding: 10px 14px; margin-bottom: 16px; border-radius: 4px;">
    <strong>Human Action Required:</strong> Nothing has been submitted automatically. Review the tailored resume attached and click the verified link below to apply.
  </div>
  <h2 style="margin: 0 0 4px 0; color: #0f172a;">{esc(job.title)}</h2>
  <p style="margin: 0 0 12px 0; color: #475569;"><strong>{esc(job.company or 'Company')}</strong> &middot; {esc(job.location or 'Location N/A')}</p>
  <p style="margin: 0 0 12px 0;">
    <span style="display:inline-block; background:#1e3a8a; color:#fff; padding:4px 10px; border-radius:999px; font-size:13px; font-weight:600;">
      Score: {evaluation.overall_score:.1f} / 5.0 (Grade {esc(evaluation.grade)})
    </span>
    <span style="display:inline-block; background:{badge_color}; color:#fff; padding:4px 10px; border-radius:999px; font-size:13px; font-weight:600; margin-left:6px;">
      Security: {esc(audit.status.upper())} ({audit.risk_score}/100)
    </span>
  </p>
  <p><strong>Why it fits:</strong> {esc(evaluation.summary_reason)}</p>
  <p><strong>Matched skills:</strong> {esc(matched_str)}</p>
  <p><strong>Honest gaps:</strong> {esc(missing_str)}</p>
  <p><strong>Security notes:</strong> {esc(flags_str)}</p>
  <div style="background:#f8fafc; border:1px solid #e2e8f0; padding:12px; border-radius:6px; margin:14px 0;">
    <strong>Suggested Cover Note:</strong><br/>
    {esc(tailored.cover_note)}
  </div>
  <p style="margin-top: 18px;">
    <a href="{esc(apply_url)}" style="background:#2563eb; color:#ffffff; text-decoration:none; padding:10px 18px; border-radius:6px; font-weight:600; display:inline-block;">
      Open Verified Job Link &amp; Apply
    </a>
    <a href="{esc(review_url)}" style="background:#334155; color:#ffffff; text-decoration:none; padding:10px 16px; border-radius:6px; font-weight:600; display:inline-block; margin-left:8px;">
      Review in Local Dashboard
    </a>
  </p>
</body>
</html>"""

    attachments: list[Path] = []
    if pdf_path and Path(pdf_path).exists():
        attachments.append(Path(pdf_path))
    elif md_path and Path(md_path).exists():
        attachments.append(Path(md_path))

    send_email(
        settings=settings,
        recipient=settings.user_email,
        subject=subject,
        plain_body=plain_body,
        html_body=html_body,
        attachments=attachments,
    )


def send_linkedin_digest_email(
    settings: Settings,
    drafts: list[tuple[int, LinkedInPostDraft]],
    search_links: list[dict[str, str]],
) -> None:
    """Email drafted LinkedIn posts & safe engagement search links for human approval."""
    linkedin_url = f"{settings.dashboard_url}/linkedin"
    subject = f"[AIApply LinkedIn] {len(drafts)} Recruiter-Visibility Post Drafts Ready for Review"

    plain_parts = [
        "HUMAN APPROVAL REQUIRED — Nothing has been posted to LinkedIn automatically.\n",
        f"Review, edit, copy, or publish via Official OAuth in Dashboard: {linkedin_url}\n",
    ]
    esc = html.escape
    draft_cards: list[str] = []

    for draft_id, draft in drafts:
        tags = " ".join(t if t.startswith("#") else f"#{t}" for t in draft.hashtags)
        full_text = f"{draft.hook}\n\n{draft.body}\n\n{tags}".strip()
        plain_parts.append(f"--- Draft #{draft_id}: {draft.title} ---\n{full_text}\n")
        draft_cards.append(
            f"""<div style="border:1px solid #cbd5e1; border-radius:8px; padding:14px; margin-bottom:14px; background:#ffffff;">
              <h3 style="margin:0 0 6px 0; color:#0f172a;">{esc(draft.title)}</h3>
              <p style="margin:0 0 8px 0; font-size:12px; color:#475569;">Recruiter Signal: {esc(draft.target_recruiter_signal or 'Visibility & expertise')}</p>
              <pre style="white-space:pre-wrap; font-family:inherit; background:#f8fafc; padding:10px; border-radius:6px; margin:0;">{esc(full_text)}</pre>
            </div>"""
        )

    links_html = "".join(
        f'<li><a href="{esc(item["url"])}">Find recent LinkedIn posts about: {esc(item["keyword"])}</a></li>'
        for item in search_links
    )
    plain_links = "\n".join(f"- {item['keyword']}: {item['url']}" for item in search_links)
    plain_parts.append(f"\nLive Discussion Links (manual comment engagement):\n{plain_links}\n")

    html_body = f"""<!DOCTYPE html>
<html>
<body style="font-family: Segoe UI, Arial, sans-serif; color:#1f2937; line-height:1.5; max-width:680px; margin:0 auto; padding:16px;">
  <div style="background:#eff6ff; border-left:4px solid #2563eb; padding:10px 14px; margin-bottom:16px; border-radius:4px;">
    <strong>Human Approval Required:</strong> Nothing has been posted automatically. Copy-paste any draft below or approve it in your local dashboard.
  </div>
  {''.join(draft_cards)}
  <h3 style="margin-top:18px;">Relevant LinkedIn Discussions (Open &amp; Reply Manually)</h3>
  <ul>{links_html}</ul>
  <p><a href="{esc(linkedin_url)}" style="background:#2563eb; color:#fff; text-decoration:none; padding:10px 16px; border-radius:6px; font-weight:600; display:inline-block;">Open LinkedIn Studio in Local Dashboard</a></p>
</body>
</html>"""

    send_email(
        settings=settings,
        recipient=settings.user_email,
        subject=subject,
        plain_body="\n".join(plain_parts),
        html_body=html_body,
    )


def send_test_email(settings: Settings) -> None:
    """Send a diagnostic test email strictly to USER_EMAIL."""
    send_email(
        settings=settings,
        recipient=settings.user_email,
        subject="[AIApply] Send-Only Email Configuration Verified",
        plain_body=(
            "Your AIApply send-only SMTP configuration is working.\n"
            f"Recipient lock: {settings.user_email}\n"
            f"Dashboard: {settings.dashboard_url}\n"
        ),
        html_body=(
            "<p>Your <strong>AIApply</strong> send-only SMTP configuration is working.</p>"
            f"<p>Recipient lock: <code>{html.escape(settings.user_email)}</code></p>"
            f"<p>Local Dashboard: <a href='{html.escape(settings.dashboard_url)}'>{html.escape(settings.dashboard_url)}</a></p>"
        ),
    )
