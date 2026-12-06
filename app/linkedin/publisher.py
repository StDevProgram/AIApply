"""Official LinkedIn OAuth 2.0 + Posts API publisher (w_member_social only)."""

from __future__ import annotations

from urllib.parse import urlencode

import httpx

from app.config import Settings


class LinkedInPublishError(RuntimeError):
    """Raised when official LinkedIn OAuth or post publishing fails."""


def build_oauth_authorize_url(settings: Settings, state: str) -> str:
    """Build the official LinkedIn OAuth 2.0 authorization URL."""
    if not settings.linkedin_client_id:
        raise LinkedInPublishError("LINKEDIN_CLIENT_ID is not configured in .env.")
    params = {
        "response_type": "code",
        "client_id": settings.linkedin_client_id,
        "redirect_uri": settings.linkedin_redirect_uri,
        "state": state,
        "scope": "openid profile email w_member_social",
    }
    return f"https://www.linkedin.com/oauth/v2/authorization?{urlencode(params)}"


def exchange_code_for_token(settings: Settings, code: str) -> str:
    """Exchange OAuth authorization code for a LinkedIn access token."""
    if not settings.linkedin_client_id or not settings.linkedin_client_secret:
        raise LinkedInPublishError(
            "LINKEDIN_CLIENT_ID and LINKEDIN_CLIENT_SECRET are required."
        )
    payload = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": settings.linkedin_redirect_uri,
        "client_id": settings.linkedin_client_id,
        "client_secret": settings.linkedin_client_secret,
    }
    with httpx.Client(timeout=20.0) as client:
        resp = client.post(
            "https://www.linkedin.com/oauth/v2/accessToken",
            data=payload,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        if resp.status_code >= 400:
            raise LinkedInPublishError(
                f"LinkedIn token exchange failed ({resp.status_code}): {resp.text[:300]}"
            )
        token = (resp.json() or {}).get("access_token", "")
        if not token:
            raise LinkedInPublishError("LinkedIn response did not include access_token.")
        return token


def fetch_person_urn(access_token: str) -> str:
    """Retrieve the authenticated user's Person URN via OpenID Connect userinfo."""
    with httpx.Client(timeout=20.0) as client:
        resp = client.get(
            "https://api.linkedin.com/v2/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if resp.status_code >= 400:
            raise LinkedInPublishError(
                f"LinkedIn userinfo failed ({resp.status_code}): {resp.text[:300]}"
            )
        sub = (resp.json() or {}).get("sub", "")
        if not sub:
            raise LinkedInPublishError("LinkedIn userinfo did not return 'sub'.")
        return f"urn:li:person:{sub}"


def publish_personal_post(
    access_token: str,
    person_urn: str,
    commentary: str,
    linkedin_version: str = "202607",
) -> str:
    """
    Publish an original post to the user's personal profile via the official
    LinkedIn Posts API (/rest/posts). Only invoked after explicit human approval.
    """
    if not access_token or not person_urn:
        raise LinkedInPublishError(
            "LINKEDIN_ACCESS_TOKEN and LINKEDIN_PERSON_URN must be configured to publish."
        )
    text = (commentary or "").strip()
    if not text:
        raise LinkedInPublishError("Post content cannot be empty.")

    headers = {
        "Authorization": f"Bearer {access_token}",
        "X-Restli-Protocol-Version": "2.0.0",
        "Linkedin-Version": linkedin_version,
        "Content-Type": "application/json",
    }
    payload = {
        "author": person_urn,
        "commentary": text,
        "visibility": "PUBLIC",
        "distribution": {
            "feedDistribution": "MAIN_FEED",
            "targetEntities": [],
            "thirdPartyDistributionChannels": [],
        },
        "lifecycleState": "PUBLISHED",
    }
    with httpx.Client(timeout=25.0) as client:
        resp = client.post(
            "https://api.linkedin.com/rest/posts",
            headers=headers,
            json=payload,
        )
        if resp.status_code not in (200, 201):
            raise LinkedInPublishError(
                f"LinkedIn publish failed ({resp.status_code}): {resp.text[:350]}"
            )
        return resp.headers.get("x-restli-id", "published")
