"""OAuth 2.0 (3LO) authentication for Atlassian Cloud."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import requests

logger = logging.getLogger(__name__)

TOKEN_URL = "https://auth.atlassian.com/oauth/token"
AUTHORIZE_URL = "https://auth.atlassian.com/authorize"
CLOUD_ID_URL = "https://api.atlassian.com/oauth/token/accessible-resources"
DEFAULT_REDIRECT_URI = "http://localhost:8080/callback"
DEFAULT_SCOPES = "read:jira-work write:jira-work offline_access"
DEFAULT_LOCAL_CREDENTIALS_FILE = "config.local.json"
TOKEN_EXPIRY_MARGIN = 300
HTTP_TIMEOUT = (5, 20)
LOGIN_TIMEOUT_SECONDS = 300


class AuthError(Exception):
    """Raised when OAuth authentication fails."""


@dataclass
class OAuthSession:
    """Manages Atlassian OAuth credentials and tokens."""

    config_dir: Path
    client_id: str
    client_secret: str
    redirect_uri: str = DEFAULT_REDIRECT_URI
    scope: str = DEFAULT_SCOPES
    cloud_id: str | None = None
    site_url: str | None = None
    site_name: str | None = None
    refresh_token: str | None = None
    access_token: str | None = None
    expires_at: float | None = None

    @property
    def config_path(self) -> Path:
        return self.config_dir / "config.json"

    @property
    def tokens_path(self) -> Path:
        return self.config_dir / "tokens.json"

    @property
    def is_token_expired(self) -> bool:
        if not self.access_token or not self.expires_at:
            return True
        return time.time() + TOKEN_EXPIRY_MARGIN >= self.expires_at

    @classmethod
    def load(
        cls,
        config_dir: Path,
        *,
        credentials_file: Path | None = None,
        require_tokens: bool = False,
    ) -> OAuthSession:
        config_dir.mkdir(parents=True, exist_ok=True)
        file_config = load_client_config(config_dir=config_dir, credentials_file=credentials_file)

        client_id = file_config.get("client_id")
        client_secret = file_config.get("client_secret")
        if not client_id or not client_secret:
            local_example = Path.cwd() / DEFAULT_LOCAL_CREDENTIALS_FILE
            raise AuthError(
                "Missing OAuth credentials. Copy config.local.json.example to "
                f"config.local.json and fill in client_id/client_secret, set "
                "ATLASSIAN_CLIENT_ID and ATLASSIAN_CLIENT_SECRET, pass "
                "--client-id/--client-secret to login, or save credentials in "
                f"{config_dir / 'config.json'}. "
                f"Expected local file: {local_example}"
            )

        session = cls(
            config_dir=config_dir,
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=file_config.get("redirect_uri", DEFAULT_REDIRECT_URI),
            scope=file_config.get("scope", DEFAULT_SCOPES),
        )
        session._load_tokens()
        if require_tokens and not session.access_token:
            raise AuthError("Not logged in. Run: jira-link login")
        return session

    def save_client_config(
        self,
        *,
        client_id: str | None = None,
        client_secret: str | None = None,
        redirect_uri: str | None = None,
    ) -> None:
        payload = _read_json(self.config_path)
        if client_id:
            payload["client_id"] = client_id
            self.client_id = client_id
        if client_secret:
            payload["client_secret"] = client_secret
            self.client_secret = client_secret
        if redirect_uri:
            payload["redirect_uri"] = redirect_uri
            self.redirect_uri = redirect_uri
        _write_json(self.config_path, payload, mode=0o600)

    def get_authorization_url(self, state: str) -> str:
        params = {
            "audience": "api.atlassian.com",
            "client_id": self.client_id,
            "scope": self.scope,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "prompt": "consent",
            "state": state,
        }
        return f"{AUTHORIZE_URL}?{urllib.parse.urlencode(params)}"

    def login(self) -> None:
        state = os.urandom(16).hex()
        auth_url = self.get_authorization_url(state)
        code, error = _wait_for_authorization_code(
            redirect_uri=self.redirect_uri,
            expected_state=state,
            auth_url=auth_url,
        )
        if error:
            raise AuthError(f"Authorization failed: {error}")
        if not code:
            raise AuthError("Authorization timed out without receiving a callback.")

        if not self._exchange_code_for_tokens(code):
            raise AuthError("Failed to exchange authorization code for tokens.")

        self._get_cloud_id()
        self._save_tokens()
        logger.info("Login successful for site %s", self.site_url or self.cloud_id)

    def ensure_valid_token(self) -> None:
        if not self.access_token:
            raise AuthError("Not logged in. Run: jira-link login")
        if self.is_token_expired:
            if not self.refresh_token:
                raise AuthError("Access token expired and no refresh token available. Run: jira-link login")
            if not self._refresh_access_token():
                raise AuthError("Failed to refresh access token. Run: jira-link login")

    def status_dict(self) -> dict[str, Any]:
        expires_in: float | None = None
        if self.expires_at:
            expires_in = max(0.0, self.expires_at - time.time())
        return {
            "logged_in": bool(self.access_token),
            "site_name": self.site_name,
            "site_url": self.site_url,
            "cloud_id": self.cloud_id,
            "token_expired": self.is_token_expired,
            "expires_in_seconds": expires_in,
        }

    def _load_tokens(self) -> None:
        data = _read_json(self.tokens_path)
        self.refresh_token = data.get("refresh_token")
        self.access_token = data.get("access_token")
        self.expires_at = data.get("expires_at")
        self.cloud_id = data.get("cloud_id")
        self.site_url = data.get("site_url")
        self.site_name = data.get("site_name")

    def _save_tokens(self) -> None:
        payload = {
            "refresh_token": self.refresh_token,
            "access_token": self.access_token,
            "expires_at": self.expires_at,
            "cloud_id": self.cloud_id,
            "site_url": self.site_url,
            "site_name": self.site_name,
        }
        _write_json(self.tokens_path, payload, mode=0o600)

    def _exchange_code_for_tokens(self, code: str) -> bool:
        payload = {
            "grant_type": "authorization_code",
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "code": code,
            "redirect_uri": self.redirect_uri,
        }
        response = requests.post(TOKEN_URL, data=payload, timeout=HTTP_TIMEOUT)
        if not response.ok:
            logger.error("Token exchange failed: %s", response.text)
            return False

        token_data = response.json()
        if "access_token" not in token_data:
            logger.error("Token response missing access_token")
            return False
        if "refresh_token" not in token_data:
            logger.error("Token response missing refresh_token (need offline_access scope)")
            return False

        self.access_token = token_data["access_token"]
        self.refresh_token = token_data["refresh_token"]
        self.expires_at = time.time() + token_data["expires_in"]
        return True

    def _refresh_access_token(self) -> bool:
        if not self.refresh_token:
            return False

        payload = {
            "grant_type": "refresh_token",
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "refresh_token": self.refresh_token,
        }
        try:
            response = requests.post(TOKEN_URL, data=payload, timeout=HTTP_TIMEOUT)
            response.raise_for_status()
        except requests.RequestException as exc:
            logger.error("Token refresh failed: %s", exc)
            return False

        token_data = response.json()
        self.access_token = token_data["access_token"]
        if "refresh_token" in token_data:
            self.refresh_token = token_data["refresh_token"]
        self.expires_at = time.time() + token_data["expires_in"]
        self._save_tokens()
        return True

    def _get_cloud_id(self) -> None:
        if not self.access_token:
            return

        headers = {"Authorization": f"Bearer {self.access_token}", "Accept": "application/json"}
        response = requests.get(CLOUD_ID_URL, headers=headers, timeout=HTTP_TIMEOUT)
        response.raise_for_status()
        resources = response.json()
        if not resources:
            raise AuthError("No accessible Atlassian Cloud sites found for this account.")

        resource = resources[0]
        self.cloud_id = resource["id"]
        self.site_url = resource.get("url")
        self.site_name = resource.get("name")


def resolve_credentials_path(credentials_file: str | Path | None) -> Path | None:
    if credentials_file is not None:
        path = Path(credentials_file).expanduser()
        return path if path.exists() else path

    local_path = Path.cwd() / DEFAULT_LOCAL_CREDENTIALS_FILE
    return local_path if local_path.exists() else None


def load_client_config(
    *,
    config_dir: Path,
    credentials_file: Path | None = None,
) -> dict[str, Any]:
    """Merge client config from global config dir, local file, then env."""
    merged: dict[str, Any] = {}
    merged.update(_read_json(config_dir / "config.json"))

    local_path = credentials_file
    if local_path is None:
        default_local = Path.cwd() / DEFAULT_LOCAL_CREDENTIALS_FILE
        if default_local.exists():
            local_path = default_local

    if local_path is not None and local_path.exists():
        merged.update(_read_json(local_path))

    if client_id := os.getenv("ATLASSIAN_CLIENT_ID"):
        merged["client_id"] = client_id
    if client_secret := os.getenv("ATLASSIAN_CLIENT_SECRET"):
        merged["client_secret"] = client_secret

    return merged


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _write_json(path: Path, payload: dict[str, Any], *, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\n")
    path.chmod(mode)


def _wait_for_authorization_code(
    *,
    redirect_uri: str,
    expected_state: str,
    auth_url: str,
) -> tuple[str | None, str | None]:
    parsed_redirect = urlparse(redirect_uri)
    host = parsed_redirect.hostname or "localhost"
    port = parsed_redirect.port or (443 if parsed_redirect.scheme == "https" else 80)
    callback_path = parsed_redirect.path or "/callback"

    result: dict[str, str | None] = {"code": None, "error": None}
    event = threading.Event()

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path != callback_path:
                self.send_error(404)
                return

            params = parse_qs(parsed.query)
            if "error" in params:
                result["error"] = params["error"][0]
            elif "code" in params:
                state_values = params.get("state", [])
                if state_values and state_values[0] != expected_state:
                    result["error"] = "state mismatch"
                else:
                    result["code"] = params["code"][0]

            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            if result["error"]:
                body = "<h1>Authorization failed. Return to the terminal.</h1>"
            else:
                body = "<h1>Authorization complete. You can close this window.</h1>"
            self.wfile.write(body.encode("utf-8"))
            event.set()

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer((host, port), CallbackHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    print(f"Opening browser for Atlassian login (callback: {redirect_uri})")
    if not webbrowser.open(auth_url):
        print(f"If the browser did not open, visit:\n{auth_url}")

    if not event.wait(timeout=LOGIN_TIMEOUT_SECONDS):
        server.shutdown()
        return None, "timed out"

    server.shutdown()
    server_thread.join(timeout=5)
    return result["code"], result["error"]
