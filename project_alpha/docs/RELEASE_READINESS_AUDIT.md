# Project Alpha — Release Readiness Audit (Sprint 4)

**Target:** First commercial release, v1.0 (commit `86a628d` + working tree).
**Scope:** READ-ONLY audit. No code changes, no trading-logic modification.
**Test baseline:** 1263 passed, 1 deselected (`tests/backtest/test_engine.py::TestBacktestEngineRun::test_run_with_multiple_instruments` — pre-existing, unrelated).
**Audit date:** 2026-08-02

This report is grouped by severity: **Critical → High → Medium → Nice-to-have**.
Every finding cites `file:line`. The release cannot ship until all Critical items
are resolved.

---

## CRITICAL — must fix before any release

### C1. Live credentials in the working tree `.env`
Real production credentials (Telegram bot token, Angel One API key / client ID /
password / TOTP secret) sit in the project-root `.env`. `.gitignore:19` keeps it
out of git (verified, not committed), but **any release archive or installer that
bundles the project folder ships live secrets** — including a naive `git archive`
or a "copy the folder" distribution.

**Action:** rotate all secrets after this audit; exclude `.env` at the build/packaging
layer, not just in git; use `.env.example` (placeholder-only, present) as the shipped
template. Consider a committed `config`-side secret policy (e.g., machine-local
credentials store) for v1.1.

### C2. Entire `src/alpha/gui/` package is uncommitted
`git status` shows `?? src/alpha/gui/` plus uncommitted `tests/cli/test_setup_launch.py`,
`tests/notifications/test_telegram_bot_formatting.py`, `tests/notifications/test_telegram_commands.py`.
The flagship desktop experience — Setup Wizard, smart launcher, splash screen, and the
`alpha launch` / `alpha setup` subcommands (`src/alpha/cli/app.py:293`, `:300`) — **cannot
be built from the only commit `86a628d`**. Any clean checkout/tag-based release is missing it.

**Action:** commit the GUI package and its tests before tagging the release.

---

## HIGH — should fix before release

### H1. Undeclared runtime dependencies
`pyproject.toml:16-23` declares only numpy/pandas/pydantic/pyyaml/structlog/python-dotenv.
`customtkinter`, `Pillow`, and `psutil` are imported at runtime:
- `customtkinter` — every `src/alpha/gui/setup_wizard/*.py` (e.g. `main.py:4`, `widgets.py:10`, `loading.py:22`)
- `Pillow` — `resources.py:64,77,121` (logo/icon generation)
- `psutil` — `notifications/telegram_bot.py:239` (`/status` system health)

`pip install .` on a clean machine → `ModuleNotFoundError` the moment the wizard,
splash, or `/status` is used. (The `dev` extras don't cover these either.)

**Action:** add to `[project.dependencies]` (they're not optional — the GUI ships with the app).

### H2. No package-data — assets won't ship in a wheel
No `[tool.setuptools.package-data]` and no `MANIFEST.in`. `src/alpha/gui/setup_wizard/resources/logo.png`
and `app.ico` (checked in) are not included in a built wheel. The fallback generators
(`resources.py:74-131`) mask this, but on read-only install locations (system-wide site-packages)
`_generate_logo`/`_generate_icon` fail silently and the app runs unbranded.

**Action:** add package-data for `gui/setup_wizard/resources/*` (and decide whether generated
assets should go to user data dir instead of the package dir).

### H3. No GUI entry point in packaging
`pyproject.toml:57` exposes only `alpha = "alpha.cli.app:main"`. The docs
(`src/alpha/gui/README.md:35-45`) correctly document `python -m alpha.gui.launcher`
and the `alpha launch`/`alpha setup` CLI paths, but a desktop release needs a
first-class console script / shortcut target (e.g. `alpha-launcher = "alpha.gui.launcher:main"`).

### H4. `backtest run` is a stub that exits 0
`src/alpha/cli/app.py:315-327`: prints "CLI integration is planned for v1.1" to stderr,
**never reads `--config`**, and returns `0`. A user invoking `alpha backtest run --config ...`
gets a silent false-success — no backtest, exit code 0. Either wire it up or remove it
from the release's help output (don't advertise a no-op as success).

### H5. `paper start` is one-shot; `paper stop` is a no-op that exits 0
`src/alpha/cli/app.py:330-334`: `stop` prints "not available yet" and returns `0`
(false success). `start` builds one market snapshot, sends one Telegram update, and
exits — not continuous paper trading. Both are misleading as released CLI surface.

### H6. `alpha launch` / `alpha setup` always exit 0 even on runtime failure
- `src/alpha/gui/launcher.py:46-67`: `_launch_runtime` calls `run_startup(...)` and
  **discards its return code** (`loading.py:277` returns 0/1), then `launch()` returns 0 unconditionally (`launcher.py:79-90`).
- `_cmd_launch`/`_cmd_setup` (`app.py:293-304`) forward that 0.

A crash during runtime startup is invisible to automation/shortcuts (no non-zero exit).

### H7. Telegram bot: synchronous blocking network calls inside the async loop
`telegram_bot.py:63-73` (`_call` via `urllib.urlopen`), `:87-97` (`_get_updates`,
long-polls **30–35 s** synchronously), and `:75-85` (`_send`) all block the event loop.
`run()` (`:516-538`) calls `_get_updates()` inline; while it blocks, the `_runner_task`
trading loop spawned by `/start` (`:113`) — whose body is full of `asyncio.sleep(5)`
(`:381-384`) — can only advance in the gaps between polls. Result: trading-loop latency
drifts toward the poll timeout, `/stop` cancellation is delayed, and handlers (`/next`,
`/report`) freeze the loop during each `_send`.

**Action:** move `_call`/`_send`/`_get_updates` off the loop (e.g. `asyncio.to_thread`)
or use an async HTTP client.

### H8. Telegram bot state desync when the trading loop crashes
`_run_trading` (`telegram_bot.py:326-389`) wraps the per-symbol body in `try/except Exception`
but the outer `while` loop calls `session.is_market_closed()` (`:351`), `is_market_open()`
(`:359`) and `_create_strategies` (`:337`) **outside any try**. If any of those raise, the
task dies while `self._running` stays `True`:
- `/start` replies "already running" forever (`:100-101`)
- `/status` reports Running (`:141-142`)
- `/stop` clears a dead task (`:115-128`) and sends "Bot stopped"

No task-exception monitor exists.

### H9. Config loader precedence contradicts its own documentation
`loader.py:6-7` documents "CLI highest", but `loader.py:156`:
`os.environ.get("ALPHA_MODE", mode)` means **the `ALPHA_MODE` env var beats an explicit
CLI `--mode`**. Additionally:
- `.env` is loaded with `setdefault` (`loader.py:81` area) → real env wins, `.env` lowest (matches docs for these keys, but see H10).
- Env-override typos are silently ignored — only keys already present in config are overridden (`loader.py:119`).

### H10. Missing config fails closed in silence
- `loader.py:34-38`: unresolved `${VAR}` placeholders resolve silently to `""` — a typo'd
  env var name silently disables Telegram/broker.
- `loader.py:57-59`: missing YAML files silently return `{}`.
- `config validate` (`app.py:307-312`) always prints "Configuration valid" and returns 0;
  its `action` argument is decorative/unused — it never reflects these silent gaps.

---

## MEDIUM — fix after the high items, before or shortly after release

### M1. No 4096-char guard on Telegram messages
Telegram rejects messages over 4096 chars with HTTP 400 ("message is too long"),
which `_send` (`telegram_bot.py:75-85`) converts to a logged exception + `False`.
The risk areas:
- `_format_status` (`:133-234`) embeds the full `runtime.symbols` watchlist (`:165-166`).
- `_handle_watchlist` (`:391-415`) iterates every entry of `_last_signals`.

Default config has 2 symbols (verified in `config/base.yaml`), but the values are unbounded
with no chunking/truncation anywhere.

### M2. No polling backoff / rate-limit handling; a handler exception kills the bot
`_get_updates` (`telegram_bot.py:87-97`) catches failures and returns `[]`, so the loop
retries a 30 s long-poll immediately — no exponential backoff, no `retry_after` handling
for HTTP 429, no handling of 409 Conflict (second getUpdates consumer). And `run()` (`:526-538`)
has **no outer try/except around `await self._dispatch(text)`** — one unhandled exception in
any handler terminates polling for good.

### M3. Bot token can leak into logs via exception URLs
`logger.exception("Failed to send Telegram message")` (`telegram_bot.py:84`) and
`logger.exception("getUpdates failed")` (`:96`) capture full urllib tracebacks; the request
URL embeds the token (`:60-61`). Depending on the error type, the token string can appear in
log output. Same pattern in `telegram.py:172`. Logging should redact the URL/token.

### M4. Wizard: Back / Settings-menu jumps silently discard typed edits
Validation + persistence only happen in `_on_next` (`widgets.py:144-146`). `go_back` /
`go_to_step` (`main.py:117-121, 281-289`) destroy and recreate the step; `on_show` re-prefills
from `setup_data`, which is only updated by `validate()`. A user who types values and then
navigates via Back or the Settings menu loses that step's input without warning.

### M5. Wizard "Test Telegram" freezes the UI
`test_step.py:91-122` calls `notifier.send_message(...)` synchronously on the Tk main thread;
`telegram.py:157` uses a blocking `urlopen` with a 10 s timeout. The window locks up for the
duration. Should run in a worker thread.

### M6. `env_writer` writes raw, unquoted values
`env_writer.py:52-54`: values are written verbatim — a value containing a newline corrupts
the file; blank fields are written as `KEY=` (loadable, but indistinguishable from "never set"
on re-read via the naive `partition("=")` at `:47`). No dotenv quoting/escaping for `#`/spaces.

### M7. Wizard `.env` path breaks under an installed wheel
`env_writer.py:28-32` derives the project root from `_CONFIG_DIR.parent` (`loader.py:81`),
which is the package location under site-packages when installed — not the user's project dir.
The wizard would write credentials to the wrong `.env` after `pip install .`.

### M8. `_handle_status` blocks the loop on `psutil.cpu_percent(interval=0.1)`
`telegram_bot.py:236-245` — a 100 ms blocking call per `/status`, plus it depends on the
undeclared `psutil` (H1).

### M9. `_runner_task`/`_running` reuse on `/start`
`_handle_start` (`telegram_bot.py:99-113`) only checks `self._running`; it never checks
whether a previous `_runner_task` is `.done()`. Combined with H8, restart semantics are fragile.

---

## NICE-TO-HAVE — hygiene before launch, otherwise v1.1

### N1. Repo hygiene for a shippable archive
- ~25 throwaway `run_*.py` diagnostic scripts at repo root (e.g. `run_backtest_fixed.py`,
  `run_conf_diag.py`, `run_sweep.py`).
- `validation_report.html`, `_btest_audit/` (12 dated audit logs), `scripts/test_telegram.py`.
- `src/project_alpha.egg-info/` present in the working tree.
- Caches: `.mypy_cache/`, `.pytest_cache/`, `.ruff_cache/`.

Move dev diagnostics under `scripts/dev/` or add to `.gitignore`/`.gitattributes export-ignore`.

### N2. `__import__("datetime")` oddity
`telegram_bot.py:430` uses `__import__("datetime").timedelta(...)` instead of the already
imported `_dt` — works, but inconsistent.

### N3. Runtime loop on the Tk main thread in `run_startup`
`loading.py:256-277`: after the splash closes, `work(ctx)` (the blocking runtime loop)
runs on the main thread. Functional (KeyboardInterrupt handled in `launcher.py:57-60`),
but it means no status/control window can be shown during runtime. Design note for v1.1.

### N4. `/stop` sends a Telegram message on every stop path
`telegram_bot.py:128` sends "Bot stopped." even on error-driven teardown. Minor UX noise.

---

## Verified clean / explicitly NOT issues

- **Wizard thread-safety:** `run_with_loading`/`run_startup` (`loading.py`) only touch Tk
  widgets from the main thread (`_poll` via `after`); workers only set a plain dict. No
  cross-thread widget access. (`set_status` is main-thread only.)
- **Docs command references:** `src/alpha/gui/README.md` uses valid `python -m alpha.gui.launcher`
  and `alpha launch`/`alpha setup`; no stale `python -m src.alpha...` / `gui-setup` refs found.
- **ruff on `telegram_bot.py`:** all 11 remaining errors are pre-existing in
  `_handle_report`/`_handle_next`/`_run_trading`/`_build_market_message` (verified by stash
  comparison); the new command-routing code is clean.
- **Test suite:** 1263 passed / 1 deselected (pre-existing, unrelated backtest case).
