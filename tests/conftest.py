"""Shared pytest fixtures for jira-link-cli."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from jira_link_cli.auth import OAuthSession
from helpers import write_json


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    return tmp_path / "config"


@pytest.fixture
def credentials_file(tmp_path: Path) -> Path:
    path = tmp_path / "config.local.json"
    write_json(
        path,
        {
            "client_id": "test-client-id",
            "client_secret": "test-client-secret",
            "redirect_uri": "http://localhost:8080/callback",
        },
    )
    return path


@pytest.fixture
def logged_in_session(config_dir: Path) -> OAuthSession:
    write_json(
        config_dir / "config.json",
        {
            "client_id": "test-client-id",
            "client_secret": "test-client-secret",
        },
    )
    session = OAuthSession(
        config_dir=config_dir,
        client_id="test-client-id",
        client_secret="test-client-secret",
    )
    session.access_token = "access-token"
    session.refresh_token = "refresh-token"
    session.expires_at = time.time() + 3600
    session.cloud_id = "cloud-123"
    session.site_url = "https://example.atlassian.net"
    session.site_name = "Example Site"
    return session


@pytest.fixture
def expired_session(logged_in_session: OAuthSession) -> OAuthSession:
    logged_in_session.expires_at = time.time() - 10
    return logged_in_session
