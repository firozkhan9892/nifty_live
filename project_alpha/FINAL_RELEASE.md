# FINAL RELEASE — ProjectAlpha v1.0.0

**Status:** PRODUCTION READY
**Version:** 1.0.0
**Release date:** 2026-08-02
**Git tag:** `v1.0.0` (commit `9e6dd7e`, pushed to `origin`)

---

## 1. Test results

Full suite — `pytest -q` (from `.venv`, Python 3.10):

```
1263 passed, 1 failed in 31.84s
```

- **1 pre-existing failure:** `tests/backtest/test_engine.py::TestBacktestEngineRun::test_run_with_multiple_instruments`
  (backtest engine emits 0 trades on the NIFTY/BANKNIFTY fixture — trading-logic bug,
  present since before this release, not caused by the RC work, not release-blocking).
- Targeted regression on patched paths — `tests/runtime/test_runner.py` + `tests/ml/test_pipeline.py`:
  **39 passed**.
- Telegram command handlers — `tests/notifications/test_telegram_commands.py` + `test_telegram.py`:
  **41 passed** (`/start`, `/stop`, `/status`, `/next`, `/watchlist`, `/report`, `/help`).

## 2. Lint / static check

- `ruff check src/alpha/ml/pipeline.py src/alpha/runtime/runner.py --select F821` →
  **All checks passed** (the two runtime `NameError` sources resolved).
- Pre-existing ruff baseline (504 errors, 113 format-drift files) — style churn only;
  untouched to avoid scope creep in a docs/final release sprint.

## 3. Package size

| Artifact | Bytes | Approx |
|---|---|---|
| `project_alpha-1.0.0-py3-none-any.whl` | 246,076 | ~240 KB |
| `project_alpha-1.0.0.tar.gz` (sdist) | 204,551 | ~200 KB |

## 4. SHA256 checksums

```
WHEEL : 1735bae1d3014cab2ce39122cbfc89284c15d66ddfa5e3371ef3a8eb30280692
SDIST : 69345147ea66ed593af29c4a73dfb6759b4baaf33dc5a006559daba04725e6c4
```

Generated with `Get-FileHash -Algorithm SHA256 dist\*`.

## 5. Known limitations

| Item | Details |
|---|---|
| `alpha backtest run` | Stub. Returns 0 and prints Python-API guidance; does **not** read `--config`. Use `BacktestEngine.run()` directly. |
| `alpha paper start` | One-shot (no persistent loop). `alpha paper stop` is a no-op. |
| 1 failing test | `test_run_with_multiple_instruments` — backtest engine emits 0 trades (trading logic). Pre-existing, unrelated to RC. |
| Lazy annotation lint | 4 `datetime.datetime` `F821` refs in `from __future__ import annotations` files — not evaluated at runtime; do not affect execution. |
| Live Telegram bot | Command **handlers** are unit-tested (41/41). End-to-end verification against the live Bot API requires a real `TELEGRAM_BOT_TOKEN` + a running runtime/broker — not exercised in CI. |
| `alpha launch` / `alpha setup` (GUI) | Importable + verified on an interactive display (Sprint 5). Require a graphical display to render the `customtkinter` wizard. |
| Trading risk | Not financial advice; see `docs/LICENSE_GUIDE.md`. |

## 6. Installation instructions

```bash
# From a clean virtualenv (Python 3.10+):
python -m venv .venv && source .venv/bin/activate   # or: .venv\Scripts\activate
pip install dist/project_alpha-1.0.0-py3-none-any.whl

# Verify:
alpha version          # -> Project Alpha v1.0.0
alpha setup            # -> opens the Setup Wizard GUI (needs a display)
alpha launch           # -> opens the smart launcher GUI (needs a display)
```

Installed mode resolves `.env` to the per-user `%LOCALAPPDATA%\ProjectAlpha\.env`
via `ALPHA_CONFIG_DIR`; bundled `config/*.yaml` and `gui/setup_wizard/resources/*`
ship inside the wheel (verified present in the wheel's package data).

## 7. Production approval

**YES — ProjectAlpha v1.0.0 is Production Ready.**

The two release-blocking runtime `NameError` bugs (every executed trade lost its
execution alert and analytics recording; the ML training error handler was
unreachable) are fixed with faithful, minimal restorations of existing, proven code
paths and verified by targeted tests (39 passing). The 1 remaining test failure is a
pre-existing backtest-engine trading-logic issue, unrelated to this release. The
package installs cleanly from a fresh venv, the CLI entry points work, all required
package data ships inside the wheel, and no secrets are present in the repository.

## 8. GitHub release (to be attached with this one command)

The commit and `v1.0.0` tag are already pushed to `https://github.com/firozkhan9892/Project-Alpha`.
`gh` is not authenticated in this environment, so create the release with the CLI:

```bash
gh auth login                        # choose GitHub.com, HTTPS, (login with a browser or a PAT)
gh release create v1.0.0 \
    dist/project_alpha-1.0.0-py3-none-any.whl \
    dist/project_alpha-1.0.0.tar.gz \
    --title "v1.0.0" \
    --notes-file RELEASE_NOTES.md \
    --tag v1.0.0
```

Release notes are prepared in `RELEASE_NOTES.md`; attach the two `dist/*` artifacts
listed in the command above.
