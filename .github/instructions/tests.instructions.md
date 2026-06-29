---
applyTo: "tests/**"
---

## Test conventions

- Use `tmp_path` for isolated filesystem state and `monkeypatch.chdir(tmp_path)` when tests must not see a local `config.local.json` in the project cwd
- Import shared helpers as `from helpers import write_json` — pytest adds `tests/` to `sys.path`, not the repo root
- Reuse fixtures from `tests/conftest.py`: `config_dir`, `credentials_file`, `logged_in_session`, `expired_session`
- Patch network at module boundaries:
  - `jira_link_cli.auth.requests.post` / `requests.get`
  - `jira_link_cli.jira_client.Jira`
  - `jira_link_cli.jira_client.requests.post` for REST fallback tests
- Use `monkeypatch.setattr("jira_link_cli.auth.time.time", ...)` for deterministic token expiry checks; set `expires_at` after patching the clock
- CLI tests: use `capsys` for stdout/stderr and `pytest.raises(SystemExit)` for exit codes
