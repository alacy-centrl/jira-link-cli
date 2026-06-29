"""Tests for jira_link_cli.jira_client."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
import requests

from jira_link_cli.auth import OAuthSession
from jira_link_cli.jira_client import (
    _add_remote_link_direct,
    add_remote_link,
    get_client,
    list_remote_links,
)


class TestGetClient:
    def test_raises_when_cloud_id_missing(self, logged_in_session: OAuthSession) -> None:
        logged_in_session.cloud_id = None
        with pytest.raises(ValueError, match="Missing cloud_id"):
            get_client(logged_in_session)

    @patch("jira_link_cli.jira_client.Jira")
    def test_builds_jira_client_with_cloud_url(
        self,
        jira_cls: MagicMock,
        logged_in_session: OAuthSession,
    ) -> None:
        get_client(logged_in_session)

        jira_cls.assert_called_once_with(
            url="https://api.atlassian.com/ex/jira/cloud-123",
            oauth2={
                "client_id": "test-client-id",
                "token": {
                    "access_token": "access-token",
                    "token_type": "Bearer",
                },
            },
            cloud=True,
        )


class TestAddRemoteLink:
    @patch("jira_link_cli.jira_client.get_client")
    def test_uses_sdk_on_success(
        self,
        get_client_mock: MagicMock,
        logged_in_session: OAuthSession,
    ) -> None:
        client = MagicMock()
        client.create_or_update_issue_remote_links.return_value = {"id": "link-1"}
        get_client_mock.return_value = client

        result = add_remote_link(
            logged_in_session,
            issue_key="OTT-1",
            url="https://example.com/pr/1",
            title="PR #1",
        )

        assert result == {"id": "link-1"}
        client.create_or_update_issue_remote_links.assert_called_once_with(
            issue_key="OTT-1",
            link_url="https://example.com/pr/1",
            title="PR #1",
            global_id=None,
            relationship=None,
            icon_url=None,
        )

    @patch("jira_link_cli.jira_client._add_remote_link_direct")
    @patch("jira_link_cli.jira_client.get_client")
    def test_falls_back_on_sdk_failure(
        self,
        get_client_mock: MagicMock,
        direct_mock: MagicMock,
        logged_in_session: OAuthSession,
    ) -> None:
        client = MagicMock()
        client.create_or_update_issue_remote_links.side_effect = RuntimeError("sdk failed")
        get_client_mock.return_value = client
        direct_mock.return_value = {"id": "fallback-1"}

        result = add_remote_link(
            logged_in_session,
            issue_key="OTT-2",
            url="https://example.com/pr/2",
            title="PR #2",
            global_id="gid-1",
            relationship="Web Link",
            icon_url="https://example.com/icon.png",
        )

        assert result == {"id": "fallback-1"}
        direct_mock.assert_called_once_with(
            logged_in_session,
            issue_key="OTT-2",
            url="https://example.com/pr/2",
            title="PR #2",
            global_id="gid-1",
            relationship="Web Link",
            icon_url="https://example.com/icon.png",
        )


class TestListRemoteLinks:
    @patch("jira_link_cli.jira_client.get_client")
    def test_returns_list_from_sdk(
        self,
        get_client_mock: MagicMock,
        logged_in_session: OAuthSession,
    ) -> None:
        client = MagicMock()
        client.get_issue_remote_links.return_value = [{"id": "1"}, {"id": "2"}]
        get_client_mock.return_value = client

        links = list_remote_links(logged_in_session, "OTT-3")

        assert links == [{"id": "1"}, {"id": "2"}]

    @patch("jira_link_cli.jira_client.get_client")
    def test_non_list_response_returns_empty(
        self,
        get_client_mock: MagicMock,
        logged_in_session: OAuthSession,
    ) -> None:
        client = MagicMock()
        client.get_issue_remote_links.return_value = {"unexpected": True}
        get_client_mock.return_value = client

        assert list_remote_links(logged_in_session, "OTT-4") == []


class TestAddRemoteLinkDirect:
    def test_posts_expected_payload(self, logged_in_session: OAuthSession, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict = {}

        def fake_post(url, **kwargs):
            captured["url"] = url
            captured["kwargs"] = kwargs
            response = MagicMock()
            response.raise_for_status.return_value = None
            response.json.return_value = {"id": "direct-1"}
            return response

        monkeypatch.setattr("jira_link_cli.jira_client.requests.post", fake_post)

        result = _add_remote_link_direct(
            logged_in_session,
            issue_key="OTT-5",
            url="https://example.com/doc",
            title="Doc",
            global_id="global-5",
            relationship="Reference",
            icon_url="https://example.com/icon.png",
        )

        assert result == {"id": "direct-1"}
        assert captured["url"] == (
            "https://api.atlassian.com/ex/jira/cloud-123/rest/api/3/issue/OTT-5/remotelink"
        )
        headers = captured["kwargs"]["headers"]
        assert headers["Authorization"] == "Bearer access-token"
        payload = captured["kwargs"]["json"]
        assert payload["globalId"] == "global-5"
        assert payload["relationship"] == "Reference"
        assert payload["object"]["url"] == "https://example.com/doc"
        assert payload["object"]["title"] == "Doc"
        assert payload["object"]["icon"] == {"url16x16": "https://example.com/icon.png"}

    def test_raises_on_http_error(self, logged_in_session: OAuthSession, monkeypatch: pytest.MonkeyPatch) -> None:
        def fake_post(*args, **kwargs):
            response = MagicMock()
            response.raise_for_status.side_effect = requests.HTTPError("403")
            return response

        monkeypatch.setattr("jira_link_cli.jira_client.requests.post", fake_post)

        with pytest.raises(requests.HTTPError):
            _add_remote_link_direct(
                logged_in_session,
                issue_key="OTT-6",
                url="https://example.com",
                title="Title",
                global_id=None,
                relationship=None,
                icon_url=None,
            )
