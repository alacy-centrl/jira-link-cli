"""Jira client helpers for remote issue links."""

from __future__ import annotations

from typing import Any

import requests
from atlassian import Jira

from jira_link_cli.auth import OAuthSession

REMOTE_LINK_FALLBACK_API_VERSION = "3"


def get_client(auth: OAuthSession) -> Jira:
    auth.ensure_valid_token()
    if not auth.cloud_id:
        raise ValueError("Missing cloud_id. Run: jira-link login")

    return Jira(
        url=f"https://api.atlassian.com/ex/jira/{auth.cloud_id}",
        oauth2={
            "client_id": auth.client_id,
            "token": {
                "access_token": auth.access_token,
                "token_type": "Bearer",
            },
        },
        cloud=True,
    )


def add_remote_link(
    auth: OAuthSession,
    *,
    issue_key: str,
    url: str,
    title: str,
    global_id: str | None = None,
    relationship: str | None = None,
    icon_url: str | None = None,
) -> dict[str, Any]:
    client = get_client(auth)
    try:
        return client.create_or_update_issue_remote_links(
            issue_key=issue_key,
            link_url=url,
            title=title,
            global_id=global_id,
            relationship=relationship,
            icon_url=icon_url,
        )
    except Exception:
        return _add_remote_link_direct(
            auth,
            issue_key=issue_key,
            url=url,
            title=title,
            global_id=global_id,
            relationship=relationship,
            icon_url=icon_url,
        )


def list_remote_links(auth: OAuthSession, issue_key: str) -> list[dict[str, Any]]:
    client = get_client(auth)
    links = client.get_issue_remote_links(issue_key)
    if isinstance(links, list):
        return links
    return []


def _add_remote_link_direct(
    auth: OAuthSession,
    *,
    issue_key: str,
    url: str,
    title: str,
    global_id: str | None,
    relationship: str | None,
    icon_url: str | None,
) -> dict[str, Any]:
    auth.ensure_valid_token()
    api_url = (
        f"https://api.atlassian.com/ex/jira/{auth.cloud_id}/rest/api/"
        f"{REMOTE_LINK_FALLBACK_API_VERSION}/issue/{issue_key}/remotelink"
    )
    payload: dict[str, Any] = {
        "object": {
            "url": url,
            "title": title,
            "status": {"resolved": False},
        }
    }
    if global_id:
        payload["globalId"] = global_id
    if relationship:
        payload["relationship"] = relationship
    if icon_url:
        payload["object"]["icon"] = {"url16x16": icon_url}

    response = requests.post(
        api_url,
        headers={
            "Authorization": f"Bearer {auth.access_token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=(5, 20),
    )
    response.raise_for_status()
    return response.json()
