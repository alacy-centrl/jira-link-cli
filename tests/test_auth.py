"""Tests for jira_link_cli.auth."""

from __future__ import annotations

import json
import stat
import threading
import time
import urllib.parse
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

from jira_link_cli.auth import (
    TOKEN_EXPIRY_MARGIN,
    AuthError,
    OAuthSession,
    _wait_for_authorization_code,
    load_client_config,
    resolve_credentials_path,
)
from helpers import write_json


class TestResolveCredentialsPath:
    def test_explicit_existing_path(self, credentials_file: Path) -> None:
        assert resolve_credentials_path(credentials_file) == credentials_file

    def test_explicit_missing_path_still_returned(self, tmp_path: Path) -> None:
        missing = tmp_path / "missing.json"
        assert resolve_credentials_path(missing) == missing

    def test_default_local_file_when_present(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.chdir(tmp_path)
        local = tmp_path / "config.local.json"
        write_json(local, {"client_id": "x"})
        assert resolve_credentials_path(None) == local

    def test_default_local_file_when_absent(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.chdir(tmp_path)
        assert resolve_credentials_path(None) is None


class TestLoadClientConfig:
    def test_merge_order_config_dir_then_local_then_env(
        self,
        config_dir: Path,
        credentials_file: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        write_json(config_dir / "config.json", {"client_id": "from-config", "redirect_uri": "http://a"})
        write_json(credentials_file, {"client_id": "from-local", "client_secret": "from-local-secret"})
        monkeypatch.setenv("ATLASSIAN_CLIENT_ID", "from-env")
        monkeypatch.setenv("ATLASSIAN_CLIENT_SECRET", "from-env-secret")

        merged = load_client_config(config_dir=config_dir, credentials_file=credentials_file)

        assert merged["client_id"] == "from-env"
        assert merged["client_secret"] == "from-env-secret"
        assert merged["redirect_uri"] == "http://a"

    def test_local_file_used_when_no_env_override(
        self,
        config_dir: Path,
        credentials_file: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("ATLASSIAN_CLIENT_ID", raising=False)
        monkeypatch.delenv("ATLASSIAN_CLIENT_SECRET", raising=False)

        merged = load_client_config(config_dir=config_dir, credentials_file=credentials_file)

        assert merged["client_id"] == "test-client-id"
        assert merged["client_secret"] == "test-client-secret"


class TestOAuthSessionLoad:
    def test_raises_when_credentials_missing(self, config_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.chdir(tmp_path)
        with pytest.raises(AuthError, match="Missing OAuth credentials"):
            OAuthSession.load(config_dir)

    def test_loads_from_config_and_tokens(
        self,
        config_dir: Path,
        credentials_file: Path,
    ) -> None:
        write_json(
            config_dir / "tokens.json",
            {
                "access_token": "stored-access",
                "refresh_token": "stored-refresh",
                "expires_at": time.time() + 3600,
                "cloud_id": "cloud-abc",
                "site_url": "https://site.example.net",
                "site_name": "Site",
            },
        )

        session = OAuthSession.load(config_dir, credentials_file=credentials_file)

        assert session.client_id == "test-client-id"
        assert session.access_token == "stored-access"
        assert session.cloud_id == "cloud-abc"


class TestOAuthSessionProperties:
    def test_get_authorization_url_contains_expected_params(self, logged_in_session: OAuthSession) -> None:
        url = logged_in_session.get_authorization_url("test-state")
        parsed = urllib.parse.urlparse(url)
        params = urllib.parse.parse_qs(parsed.query)

        assert parsed.path.endswith("/authorize")
        assert params["client_id"] == ["test-client-id"]
        assert params["scope"] == [logged_in_session.scope]
        assert params["redirect_uri"] == ["http://localhost:8080/callback"]
        assert params["state"] == ["test-state"]
        assert params["response_type"] == ["code"]

    def test_is_token_expired_no_token(self, logged_in_session: OAuthSession) -> None:
        logged_in_session.access_token = None
        assert logged_in_session.is_token_expired is True

    def test_is_token_expired_within_margin(
        self,
        logged_in_session: OAuthSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr("jira_link_cli.auth.time.time", lambda: 1000.0)
        logged_in_session.expires_at = 1000.0 + TOKEN_EXPIRY_MARGIN
        assert logged_in_session.is_token_expired is True

    def test_is_token_expired_valid_token(
        self,
        logged_in_session: OAuthSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr("jira_link_cli.auth.time.time", lambda: 1000.0)
        logged_in_session.expires_at = 1000.0 + TOKEN_EXPIRY_MARGIN + 60
        assert logged_in_session.is_token_expired is False

    def test_status_dict_logged_in(
        self,
        logged_in_session: OAuthSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr("jira_link_cli.auth.time.time", lambda: 1000.0)
        logged_in_session.expires_at = 1600.0

        status = logged_in_session.status_dict()

        assert status["logged_in"] is True
        assert status["site_name"] == "Example Site"
        assert status["cloud_id"] == "cloud-123"
        assert status["token_expired"] is False
        assert status["expires_in_seconds"] == 600.0

    def test_status_dict_expired(
        self,
        expired_session: OAuthSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr("jira_link_cli.auth.time.time", lambda: 2000.0)
        expired_session.expires_at = 1000.0

        status = expired_session.status_dict()

        assert status["logged_in"] is True
        assert status["token_expired"] is True
        assert status["expires_in_seconds"] == 0.0


class TestEnsureValidToken:
    def test_not_logged_in_raises(self, logged_in_session: OAuthSession) -> None:
        logged_in_session.access_token = None
        with pytest.raises(AuthError, match="Not logged in"):
            logged_in_session.ensure_valid_token()

    def test_expired_without_refresh_raises(self, expired_session: OAuthSession) -> None:
        expired_session.refresh_token = None
        with pytest.raises(AuthError, match="no refresh token"):
            expired_session.ensure_valid_token()

    def test_expired_with_successful_refresh(
        self,
        expired_session: OAuthSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        response = MagicMock()
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "access_token": "new-access",
            "refresh_token": "new-refresh",
            "expires_in": 3600,
        }
        monkeypatch.setattr("jira_link_cli.auth.requests.post", lambda *a, **k: response)
        monkeypatch.setattr("jira_link_cli.auth.time.time", lambda: 5000.0)
        expired_session.expires_at = 4000.0

        expired_session.ensure_valid_token()

        assert expired_session.access_token == "new-access"
        assert expired_session.refresh_token == "new-refresh"
        assert expired_session.expires_at == 8600.0


class TestExchangeCodeForTokens:
    def test_success(self, logged_in_session: OAuthSession, monkeypatch: pytest.MonkeyPatch) -> None:
        response = MagicMock()
        response.ok = True
        response.json.return_value = {
            "access_token": "new-access",
            "refresh_token": "new-refresh",
            "expires_in": 1800,
        }
        monkeypatch.setattr("jira_link_cli.auth.requests.post", lambda *a, **k: response)
        monkeypatch.setattr("jira_link_cli.auth.time.time", lambda: 100.0)

        assert logged_in_session._exchange_code_for_tokens("auth-code") is True
        assert logged_in_session.access_token == "new-access"
        assert logged_in_session.refresh_token == "new-refresh"
        assert logged_in_session.expires_at == 1900.0

    def test_http_error_returns_false(self, logged_in_session: OAuthSession, monkeypatch: pytest.MonkeyPatch) -> None:
        response = MagicMock()
        response.ok = False
        response.text = "bad request"
        monkeypatch.setattr("jira_link_cli.auth.requests.post", lambda *a, **k: response)

        assert logged_in_session._exchange_code_for_tokens("auth-code") is False

    def test_missing_refresh_token_returns_false(
        self,
        logged_in_session: OAuthSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        response = MagicMock()
        response.ok = True
        response.json.return_value = {"access_token": "only-access", "expires_in": 1800}
        monkeypatch.setattr("jira_link_cli.auth.requests.post", lambda *a, **k: response)

        assert logged_in_session._exchange_code_for_tokens("auth-code") is False


class TestRefreshAccessToken:
    def test_success_updates_tokens_and_saves(
        self,
        expired_session: OAuthSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        response = MagicMock()
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "access_token": "refreshed-access",
            "refresh_token": "refreshed-refresh",
            "expires_in": 7200,
        }
        monkeypatch.setattr("jira_link_cli.auth.requests.post", lambda *a, **k: response)
        monkeypatch.setattr("jira_link_cli.auth.time.time", lambda: 200.0)
        save_mock = MagicMock()
        monkeypatch.setattr(expired_session, "_save_tokens", save_mock)

        assert expired_session._refresh_access_token() is True
        assert expired_session.access_token == "refreshed-access"
        assert expired_session.refresh_token == "refreshed-refresh"
        assert expired_session.expires_at == 7400.0
        save_mock.assert_called_once()

    def test_network_failure_returns_false(
        self,
        expired_session: OAuthSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def raise_error(*args, **kwargs):
            raise requests.RequestException("network down")

        monkeypatch.setattr("jira_link_cli.auth.requests.post", raise_error)

        assert expired_session._refresh_access_token() is False


class TestGetCloudId:
    def test_success(self, logged_in_session: OAuthSession, monkeypatch: pytest.MonkeyPatch) -> None:
        response = MagicMock()
        response.raise_for_status.return_value = None
        response.json.return_value = [
            {"id": "cloud-999", "url": "https://foo.atlassian.net", "name": "Foo"},
        ]
        monkeypatch.setattr("jira_link_cli.auth.requests.get", lambda *a, **k: response)

        logged_in_session._get_cloud_id()

        assert logged_in_session.cloud_id == "cloud-999"
        assert logged_in_session.site_url == "https://foo.atlassian.net"
        assert logged_in_session.site_name == "Foo"

    def test_empty_resources_raises(self, logged_in_session: OAuthSession, monkeypatch: pytest.MonkeyPatch) -> None:
        response = MagicMock()
        response.raise_for_status.return_value = None
        response.json.return_value = []
        monkeypatch.setattr("jira_link_cli.auth.requests.get", lambda *a, **k: response)

        with pytest.raises(AuthError, match="No accessible Atlassian Cloud sites"):
            logged_in_session._get_cloud_id()


class TestSaveClientConfig:
    def test_writes_config_with_restrictive_permissions(self, logged_in_session: OAuthSession) -> None:
        logged_in_session.save_client_config(
            client_id="saved-id",
            client_secret="saved-secret",
            redirect_uri="http://localhost:9090/callback",
        )

        config_path = logged_in_session.config_path
        assert config_path.exists()
        assert oct(config_path.stat().st_mode & 0o777) == oct(stat.S_IRUSR | stat.S_IWUSR)

        payload = json.loads(config_path.read_text(encoding="utf-8"))
        assert payload["client_id"] == "saved-id"
        assert payload["client_secret"] == "saved-secret"
        assert payload["redirect_uri"] == "http://localhost:9090/callback"


class TestWaitForAuthorizationCode:
    def test_receives_callback_code(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("jira_link_cli.auth.webbrowser.open", lambda url: True)
        state = "expected-state"

        def send_callback() -> None:
            import urllib.request

            urllib.request.urlopen(
                f"http://localhost:8080/callback?code=abc123&state={state}",
                timeout=5,
            )

        thread = threading.Thread(target=send_callback, daemon=True)
        thread.start()

        code, error = _wait_for_authorization_code(
            redirect_uri="http://localhost:8080/callback",
            expected_state=state,
            auth_url="http://example.com/auth",
        )

        thread.join(timeout=5)
        assert code == "abc123"
        assert error is None

    def test_state_mismatch_returns_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("jira_link_cli.auth.webbrowser.open", lambda url: True)

        def send_callback() -> None:
            import urllib.request

            urllib.request.urlopen(
                "http://localhost:8080/callback?code=abc123&state=wrong-state",
                timeout=5,
            )

        thread = threading.Thread(target=send_callback, daemon=True)
        thread.start()

        code, error = _wait_for_authorization_code(
            redirect_uri="http://localhost:8080/callback",
            expected_state="expected-state",
            auth_url="http://example.com/auth",
        )

        thread.join(timeout=5)
        assert code is None
        assert error == "state mismatch"
