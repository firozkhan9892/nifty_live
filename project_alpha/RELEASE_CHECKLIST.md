# Release Checklist

Pre-release verification checklist for **Project Alpha** releases.

> **Severity key:** 🔴 Critical · 🟠 High · 🟠 Medium · 🟡 Nice-to-have
>
> This checklist is derived from the [Release Readiness Audit](docs/RELEASE_READINESS_AUDIT.md)
> (Sprint 4). Run it for every release build.

## 1. Repository & Working Tree

- [ ] `git status` is clean **or** the only uncommitted changes are release
      artifacts explicitly intended to ship.
- [ ] 🔴 The entire `src/alpha/gui/` package is **committed** (it is currently
      only present in the working tree — a release from the last commit would be
      missing the desktop experience).
- [ ] 🔴 No production credentials, tokens, or secrets are present anywhere in
      the tree. `git ls-files` must not include `.env`; `.gitignore` excludes it.
- [ ] 🟡 Root throwaway scripts (`run_*.py`, `validation_report.html`,
      `_btest_audit/`) are removed or moved under `scripts/dev/` and excluded
      from release archives (`export-ignore` in `.gitattributes`).
- [ ] 🟡 `src/project_alpha.egg-info/` / build dirs are not shipped.

## 2. Build & Install

- [ ] `python -m pip install --upgrade build` is available.
- [ ] `python -m build` (sdist + wheel) succeeds with no warnings.
- [ ] 🔴 Wheel contents verified:
  - [ ] `alpha/config/*.yaml` (bundled default config)
  - [ ] `alpha/gui/setup_wizard/resources/logo.png`
  - [ ] `alpha/gui/setup_wizard/resources/app.ico`
- [ ] `pip install dist/project_alpha-1.0.0-py3-none-any.whl` succeeds on a
      **clean** machine (no pre-existing deps) and pulls `customtkinter`,
      `Pillow`, `psutil` as required deps.
- [ ] Console scripts `alpha` and `alpha-launcher` are on `PATH`.

## 3. Clean-Environment Verification

- [ ] `alpha --version` → prints `Project Alpha v1.0.0`.
- [ ] `alpha config validate` runs and reports the expected fresh-install
      warnings (Telegram token empty) without crashing.
- [ ] `alpha launch` on a machine with **no** `.env`:
  - [ ] Opens the **Setup Wizard** (no traceback, no ImportError).
  - [ ] Does not write into `site-packages`.
- [ ] After wizard setup (Telegram + Angel One):
  - [ ] `alpha config validate` exits 0 (safety checks pass).
  - [ ] `%LOCALAPPDATA%\ProjectAlpha\.env` (or `$ALPHA_CONFIG_DIR`) contains the
        saved credentials.
  - [ ] `alpha launch` now launches the runtime behind the splash (does not
        re-open the wizard).
- [ ] `alpha setup` (`--reconfigure`) opens the wizard with fields
      pre-filled from the existing config.

## 4. Packaging Metadata

- [ ] `pyproject.toml` `[project]` fields are complete:
      name, version, description, requires-python, authors, license, readme.
- [ ] 🔴 Required runtime deps declared: `numpy`, `pandas`, `pydantic`,
      `pyyaml`, `structlog`, `python-dotenv`, **`customtkinter`**,
      **`Pillow`**, **`psutil`**.
- [ ] Optional extras present and named: `dev`, `ml`, `broker`,
      `notifications`, `market`, `news`, `dashboard`.
- [ ] `[project.scripts]` exposes `alpha` (and `alpha-launcher`).
- [ ] `[tool.setuptools.package-data]` includes `config/*.yaml` and
      `gui/setup_wizard/resources/*`.

## 5. Configuration & Paths

- [ ] `config/base.yaml` + mode files (`development`, `paper`, `backtest`,
      `production`) are valid YAML and load with `AlphaConfig(**config)`.
- [ ] `${VAR}` placeholders resolve from environment variables in all three
      modes (source / installed / `ALPHA_CONFIG_DIR`).
- [ ] Source-tree mode uses `./config` and `.env` at repo root (dev workflows
      unchanged).
- [ ] Installed mode uses bundled config + writable user `.env`.
- [ ] `ALPHA_MODE` / `--mode` precedence documented and matches `loader.py`.

## 6. CLI Commands

| Command | Verified exit / behavior |
|---------|--------------------------|
| `alpha version` | prints version, exit 0 |
| `alpha --help` | lists all subcommands |
| `alpha config validate` | safety checks, exits non-zero on failure |
| `alpha launch` | wizard-first or runtime, exit matches outcome |
| `alpha setup` | wizard open (reconfigure) |
| `alpha health check` | component health, exit 0/1 |
| `alpha paper start` | market snapshot + optional Telegram |
| `alpha telegram-test` | test message |
| `alpha telegram-bot` | long-polling bot starts |
| `alpha runtime start` | production runtime (market hours lifecycle) |
| `alpha backtest run` | documented as Python-API-only (stub) |
| `alpha ml train` | requires `[ml]` extra |

## 7. Desktop GUI

- [ ] Setup Wizard opens with the 6 steps: Welcome → Telegram → Broker →
      Angel One → Test → Summary.
- [ ] Logo + Windows icon render; `app.ico` used on the taskbar.
- [ ] "Test Telegram" button sends a real test message.
- [ ] Summary "Finish" saves `.env` and launches the runtime.
- [ ] Splash screen appears and closes cleanly on startup.

## 8. Safety & Security

- [ ] 🔴 Live trading is **disabled by default**
      (`execution.mode = paper`, `angel_one.enable_live_trading = false`).
- [ ] `alpha config validate` fails closed if live mode is requested without
      explicit enablement.
- [ ] 🔴 No secrets appear in logs. `redact_fields` covers
      `api_key`, `token`, `password`, `pin`, `totp` (and `access_token`/
      `refresh_token`).
- [ ] Audit log writes and is append-only.
- [ ] 🟠 `/status` system health and Telegram `/stop` work during a run.

## 9. Telegram Bot

- [ ] `/start`, `/stop`, `/status`, `/next`, `/watchlist`, `/report`, `/help`
      all respond.
- [ ] Bot ignores messages from any chat other than the configured `chat_id`.
- [ ] No `4096`-char messages truncated silently (long watchlists handled).

## 10. Tests

- [ ] `pytest` passes: **1263 passed** (the known-broken
      `test_run_with_multiple_instruments` is excluded/dismissed).
- [ ] `ruff check .` is clean on touched files.
- [ ] `mypy` is clean on touched files (per the CI config).
- [ ] New code is covered by tests where applicable.

## 11. Documentation

- [ ] `README.md` matches the actual command set and is accurate.
- [ ] `CHANGELOG.md` has an entry for this release under the correct version.
- [ ] `USER_GUIDE.md` reflects the current CLI/GUI behavior.
- [ ] `SUPPORT.md` lists contact + issue templates.
- [ ] `docs/LICENSE_GUIDE.md` is present and correct.
- [ ] [ ] Screenshots in `README.md` exist (not placeholder paths) — recommended
        before public publishing.

## 12. Post-Build

- [ ] Build the sdist and wheel are uploaded to the release asset store.
- [ ] `pip install` from the store works on a second clean machine.
- [ ] Tag the release (e.g. `git tag v1.0.0`) and push the tag.
- [ ] Announce to the community / update the website.

---

## Sign-off

| Role | Name | Date | Notes |
|------|------|------|-------|
| Release Engineer | | | |
| QA / Tests | | | |
| Security | | | |
| Docs | | | |
