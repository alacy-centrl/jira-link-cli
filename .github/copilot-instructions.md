# jira-link-cli

CLI to add web links (remote issue links) to Jira Cloud issues via OAuth 2.0 (3LO).

## Project layout

- `src/jira_link_cli/auth.py` — OAuth config loading, token lifecycle, callback server
- `src/jira_link_cli/jira_client.py` — Jira SDK wrapper and REST fallback for remote links
- `src/jira_link_cli/cli.py` — argparse entry point and command handlers
- `tests/` — offline unit tests with mocked HTTP

## Tooling

This project uses [uv](https://docs.astral.sh/uv/) for dependency management.

```bash
uv sync --group dev
uv run pytest -v
uv run jira-link --help
```

## Secrets and credentials

- Never commit `config.local.json` — it is gitignored and holds OAuth client credentials
- OAuth tokens are stored locally in `~/.config/jira-link-cli/tokens.json` after login
- Do not add secrets, tokens, or real credentials to the repository or CI workflows

## Testing

- All tests run offline with mocked network calls
- Mock `requests` at `jira_link_cli.auth.requests` and `jira_link_cli.jira_client.requests`
- Mock `atlassian.Jira` at `jira_link_cli.jira_client.Jira`
- Do not add live integration tests that require Atlassian credentials in CI

## Conventions

- Use feature branches and open PRs to `main` — do not push directly to `main`
- Keep changes focused; match existing code style in surrounding files
- Run `uv run pytest -v` before opening or updating a PR
