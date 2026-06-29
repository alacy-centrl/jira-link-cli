"""Command-line interface for jira-link."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

from jira_link_cli.auth import DEFAULT_REDIRECT_URI, AuthError, OAuthSession, resolve_credentials_path
from jira_link_cli.jira_client import add_remote_link, list_remote_links

DEFAULT_CONFIG_DIR = Path.home() / ".config" / "jira-link-cli"


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(args.verbose)

    if args.command is None:
        parser.print_help()
        sys.exit(1)

    config_dir = Path(args.config_dir).expanduser()
    credentials_file = resolve_credentials_path(args.credentials_file)
    handlers = {
        "login": cmd_login,
        "add": cmd_add,
        "list": cmd_list,
        "status": cmd_status,
    }
    try:
        handlers[args.command](args, config_dir, credentials_file)
    except AuthError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        logging.exception("Unexpected error")
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jira-link",
        description="Add web links to Jira Cloud issues using OAuth 2.0",
    )
    parser.add_argument(
        "--config-dir",
        default=str(DEFAULT_CONFIG_DIR),
        help=f"Directory for OAuth tokens (default: {DEFAULT_CONFIG_DIR})",
    )
    parser.add_argument(
        "--credentials-file",
        default=None,
        help="OAuth client credentials JSON (default: ./config.local.json if present)",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable debug logging")

    subparsers = parser.add_subparsers(dest="command")

    login_parser = subparsers.add_parser("login", help="Authenticate with Atlassian via OAuth 2.0")
    login_parser.add_argument("--client-id", help="OAuth client ID (or use ATLASSIAN_CLIENT_ID)")
    login_parser.add_argument("--client-secret", help="OAuth client secret (or use ATLASSIAN_CLIENT_SECRET)")
    login_parser.add_argument(
        "--redirect-uri",
        help="OAuth redirect URI (default: http://localhost:8080/callback)",
    )

    add_parser = subparsers.add_parser("add", help="Add or update a web link on an issue")
    add_parser.add_argument("issue_key", help="Issue key, e.g. OTT-123")
    add_parser.add_argument("--url", required=True, help="Web link URL")
    add_parser.add_argument("--title", required=True, help="Link title shown in Jira")
    add_parser.add_argument("--global-id", help="Global ID for idempotent create/update")
    add_parser.add_argument("--relationship", help="Relationship label (default: Web Link)")
    add_parser.add_argument("--icon-url", help="Optional 16x16 icon URL")

    list_parser = subparsers.add_parser("list", help="List remote links on an issue")
    list_parser.add_argument("issue_key", help="Issue key, e.g. OTT-123")

    subparsers.add_parser("status", help="Show authentication status")
    return parser


def configure_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.WARNING
    logging.basicConfig(level=level, format="%(levelname)s: %(message)s")


def cmd_login(args: argparse.Namespace, config_dir: Path, credentials_file: Path | None) -> None:
    config_dir.mkdir(parents=True, exist_ok=True)

    if args.client_id and args.client_secret:
        session = OAuthSession(
            config_dir=config_dir,
            client_id=args.client_id,
            client_secret=args.client_secret,
            redirect_uri=args.redirect_uri or DEFAULT_REDIRECT_URI,
        )
        session.save_client_config(
            client_id=args.client_id,
            client_secret=args.client_secret,
            redirect_uri=args.redirect_uri,
        )

    session = OAuthSession.load(config_dir, credentials_file=credentials_file)
    if args.redirect_uri:
        session.redirect_uri = args.redirect_uri

    session.login()
    status = session.status_dict()
    print("Login successful.")
    print(f"  Site: {status['site_name']} ({status['site_url']})")
    print(f"  Cloud ID: {status['cloud_id']}")
    print(f"  Tokens saved to: {session.tokens_path}")


def cmd_add(args: argparse.Namespace, config_dir: Path, credentials_file: Path | None) -> None:
    session = OAuthSession.load(config_dir, credentials_file=credentials_file)
    result = add_remote_link(
        session,
        issue_key=args.issue_key,
        url=args.url,
        title=args.title,
        global_id=args.global_id,
        relationship=args.relationship,
        icon_url=args.icon_url,
    )
    link_id = result.get("id") if isinstance(result, dict) else None
    if link_id:
        print(f"Added web link to {args.issue_key} (link id: {link_id})")
    else:
        print(f"Added web link to {args.issue_key}")


def cmd_list(args: argparse.Namespace, config_dir: Path, credentials_file: Path | None) -> None:
    session = OAuthSession.load(config_dir, credentials_file=credentials_file)
    links = list_remote_links(session, args.issue_key)
    if not links:
        print(f"No remote links on {args.issue_key}")
        return

    for link in links:
        link_id = link.get("id", "?")
        obj = link.get("object", {})
        title = obj.get("title", "(no title)")
        url = obj.get("url", "(no url)")
        print(f"[{link_id}] {title} -> {url}")


def cmd_status(args: argparse.Namespace, config_dir: Path, credentials_file: Path | None) -> None:
    try:
        session = OAuthSession.load(config_dir, credentials_file=credentials_file)
    except AuthError as exc:
        print(f"Not configured: {exc}")
        sys.exit(1)

    status = session.status_dict()
    if not status["logged_in"]:
        print("Not logged in. Run: jira-link login")
        sys.exit(1)

    print(f"Site: {status['site_name']} ({status['site_url']})")
    print(f"Cloud ID: {status['cloud_id']}")
    print(f"Token dir: {config_dir}")
    if credentials_file is not None:
        print(f"Credentials: {credentials_file}")
    elif (Path.cwd() / "config.local.json").exists():
        print(f"Credentials: {Path.cwd() / 'config.local.json'}")
    print(f"Tokens: {session.tokens_path}")

    expires_in = status["expires_in_seconds"]
    if expires_in is None:
        print("Token expiry: unknown")
    elif status["token_expired"]:
        print("Token expiry: expired (will refresh on next command)")
    else:
        expiry = datetime.fromtimestamp(session.expires_at or 0, tz=timezone.utc)
        print(f"Token expiry: {expiry.isoformat()} ({int(expires_in)}s remaining)")

    if args.verbose:
        print(json.dumps(status, indent=2))
