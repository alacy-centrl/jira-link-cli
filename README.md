# jira-link-cli

Add **web links** (remote issue links) to Jira Cloud tickets from the command line.

The Atlassian MCP server can read remote links but cannot create them. This CLI fills that gap using OAuth 2.0 (3LO), the same auth model Atlassian recommends for apps.

## Prerequisites

- [uv](https://docs.astral.sh/uv/) installed
- Jira Cloud access
- An OAuth 2.0 (3LO) app in the [Atlassian Developer Console](https://developer.atlassian.com/console/myapps/)

## Create an OAuth app

1. Open [developer.atlassian.com/console/myapps/](https://developer.atlassian.com/console/myapps/) and create an app.
2. Choose **OAuth 2.0 (3LO)** authorization.
3. Set the callback URL to:

   ```
   http://localhost:8080/callback
   ```

4. Add these scopes (classic):

   - `read:jira-work`
   - `write:jira-work`
   - `offline_access` (required for refresh tokens)

5. Copy the **Client ID** and **Client secret** from the app settings.

## Install

```bash
cd personal/jira-link-cli
uv sync
```

## Configure OAuth credentials

Copy the example file and add your Atlassian OAuth app credentials:

```bash
cp config.local.json.example config.local.json
chmod 600 config.local.json
# Edit config.local.json with your client_id and client_secret
```

`config.local.json` is gitignored and stays on your machine.

Example:

```json
{
  "client_id": "your-atlassian-oauth-client-id",
  "client_secret": "your-atlassian-oauth-client-secret",
  "redirect_uri": "http://localhost:8080/callback"
}
```

Credential load order (later wins):

1. `~/.config/jira-link-cli/config.json`
2. `./config.local.json` (or `--credentials-file`)
3. `ATLASSIAN_CLIENT_ID` / `ATLASSIAN_CLIENT_SECRET` env vars

OAuth tokens after login are stored separately in `~/.config/jira-link-cli/tokens.json`.

## Authenticate

From the project directory (so `config.local.json` is found):

```bash
uv run jira-link login
```

Alternatives:

```bash
export ATLASSIAN_CLIENT_ID="..." ATLASSIAN_CLIENT_SECRET="..."
uv run jira-link login

uv run jira-link login --client-id YOUR_ID --client-secret YOUR_SECRET
```

A browser window opens for Atlassian consent. After approval, tokens are stored in `~/.config/jira-link-cli/tokens.json` (mode `600`).

## Usage

```bash
# Check auth state
uv run jira-link status

# Add a web link to a ticket
uv run jira-link add OTT-123 \
  --url "https://github.com/org/repo/pull/99" \
  --title "PR #99"

# List remote links on a ticket
uv run jira-link list OTT-123
```

### Optional flags for `add`

| Flag | Purpose |
|------|---------|
| `--global-id` | Idempotent upsert — same global ID updates instead of duplicating |
| `--relationship` | Relationship label (default in Jira: "Web Link") |
| `--icon-url` | 16x16 icon URL |

### Global flags

| Flag | Purpose |
|------|---------|
| `--config-dir` | Override token storage directory (default: `~/.config/jira-link-cli`) |
| `--credentials-file` | Path to OAuth client credentials JSON (default: `./config.local.json` if present) |
| `-v`, `--verbose` | Debug logging |

## Optional global install

```bash
uv tool install -e .
jira-link status
```

## Troubleshooting

| Problem | Fix |
|---------|-----|
| `invalid_grant` on refresh | Re-run `jira-link login` |
| Scope errors | Ensure `write:jira-work` and `offline_access` are granted in the OAuth app |
| Callback never received | Confirm callback URL is exactly `http://localhost:8080/callback` and port 8080 is free |
| `Missing OAuth credentials` | Copy `config.local.json.example` to `config.local.json` and fill in values |

## How it works

- OAuth flow follows Atlassian 3LO: browser consent → code exchange → refresh tokens with rotation
- Jira API calls use `https://api.atlassian.com/ex/jira/{cloud_id}` with a Bearer token
- Remote links are created via [`POST /rest/api/3/issue/{key}/remotelink`](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-remote-links/)

## Development

```bash
uv sync
uv sync --group dev
uv run pytest
uv run jira-link --help
uv add some-package   # add a dependency
```

CI runs `uv sync --group dev --locked && uv run pytest` on push/PR to `main`.
