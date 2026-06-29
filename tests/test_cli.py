"""Tests for jira_link_cli.cli."""

from __future__ import annotations

import argparse
from unittest.mock import MagicMock, patch

import pytest

from jira_link_cli.auth import AuthError, OAuthSession
from jira_link_cli.cli import build_parser, cmd_add, cmd_list, cmd_status, main


class TestBuildParser:
    def test_parses_subcommands(self) -> None:
        parser = build_parser()

        login_args = parser.parse_args(["login"])
        add_args = parser.parse_args(["add", "OTT-1", "--url", "https://x.com", "--title", "X"])
        list_args = parser.parse_args(["list", "OTT-2"])
        status_args = parser.parse_args(["status"])

        assert login_args.command == "login"
        assert add_args.command == "add"
        assert add_args.issue_key == "OTT-1"
        assert add_args.url == "https://x.com"
        assert add_args.title == "X"
        assert list_args.command == "list"
        assert list_args.issue_key == "OTT-2"
        assert status_args.command == "status"

    def test_add_requires_url_and_title(self) -> None:
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["add", "OTT-1", "--url", "https://x.com"])
        with pytest.raises(SystemExit):
            parser.parse_args(["add", "OTT-1", "--title", "X"])


class TestMain:
    def test_no_subcommand_exits_with_code_1(self) -> None:
        with pytest.raises(SystemExit) as exc_info:
            main([])
        assert exc_info.value.code == 1

    def test_auth_error_prints_and_exits(self, capsys: pytest.CaptureFixture[str]) -> None:
        with patch("jira_link_cli.cli.cmd_status", side_effect=AuthError("bad auth")):
            with pytest.raises(SystemExit) as exc_info:
                main(["status"])
        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "Error: bad auth" in captured.err


class TestCmdAdd:
    @patch("jira_link_cli.cli.add_remote_link")
    @patch("jira_link_cli.cli.OAuthSession.load")
    def test_prints_link_id_when_present(
        self,
        load_mock: MagicMock,
        add_mock: MagicMock,
        logged_in_session: OAuthSession,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        load_mock.return_value = logged_in_session
        add_mock.return_value = {"id": "link-42"}
        args = argparse.Namespace(
            issue_key="OTT-99",
            url="https://github.com/org/repo/pull/99",
            title="PR #99",
            global_id=None,
            relationship=None,
            icon_url=None,
        )

        cmd_add(args, logged_in_session.config_dir, None)

        captured = capsys.readouterr()
        assert "Added web link to OTT-99 (link id: link-42)" in captured.out


class TestCmdList:
    @patch("jira_link_cli.cli.list_remote_links")
    @patch("jira_link_cli.cli.OAuthSession.load")
    def test_empty_links_message(
        self,
        load_mock: MagicMock,
        list_mock: MagicMock,
        logged_in_session: OAuthSession,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        load_mock.return_value = logged_in_session
        list_mock.return_value = []
        args = argparse.Namespace(issue_key="OTT-100")

        cmd_list(args, logged_in_session.config_dir, None)

        captured = capsys.readouterr()
        assert "No remote links on OTT-100" in captured.out

    @patch("jira_link_cli.cli.list_remote_links")
    @patch("jira_link_cli.cli.OAuthSession.load")
    def test_prints_link_lines(
        self,
        load_mock: MagicMock,
        list_mock: MagicMock,
        logged_in_session: OAuthSession,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        load_mock.return_value = logged_in_session
        list_mock.return_value = [
            {"id": "1", "object": {"title": "PR #1", "url": "https://example.com/1"}},
            {"id": "2", "object": {"title": "PR #2", "url": "https://example.com/2"}},
        ]
        args = argparse.Namespace(issue_key="OTT-101")

        cmd_list(args, logged_in_session.config_dir, None)

        captured = capsys.readouterr()
        assert "[1] PR #1 -> https://example.com/1" in captured.out
        assert "[2] PR #2 -> https://example.com/2" in captured.out


class TestCmdStatus:
    @patch("jira_link_cli.cli.OAuthSession.load")
    def test_not_logged_in_exits(
        self,
        load_mock: MagicMock,
        logged_in_session: OAuthSession,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        logged_in_session.access_token = None
        load_mock.return_value = logged_in_session
        args = argparse.Namespace(verbose=False)

        with pytest.raises(SystemExit) as exc_info:
            cmd_status(args, logged_in_session.config_dir, None)

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "Not logged in" in captured.out

    @patch("jira_link_cli.cli.OAuthSession.load")
    def test_logged_in_prints_site_info(
        self,
        load_mock: MagicMock,
        logged_in_session: OAuthSession,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        load_mock.return_value = logged_in_session
        args = argparse.Namespace(verbose=False)

        cmd_status(args, logged_in_session.config_dir, None)

        captured = capsys.readouterr()
        assert "Site: Example Site (https://example.atlassian.net)" in captured.out
        assert "Cloud ID: cloud-123" in captured.out
        assert f"Tokens: {logged_in_session.tokens_path}" in captured.out

    @patch("jira_link_cli.cli.OAuthSession.load")
    def test_not_configured_exits_on_load_error(
        self,
        load_mock: MagicMock,
        logged_in_session: OAuthSession,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        load_mock.side_effect = AuthError("Missing OAuth credentials")
        args = argparse.Namespace(verbose=False)

        with pytest.raises(SystemExit) as exc_info:
            cmd_status(args, logged_in_session.config_dir, None)

        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "Not configured: Missing OAuth credentials" in captured.out
