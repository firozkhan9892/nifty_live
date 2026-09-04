"""Smart launcher for Project Alpha.

Decides at startup whether to open the Setup Wizard or launch Project
Alpha directly:

- No valid ``.env`` → open the Setup Wizard (first launch).
- Valid ``.env``   → skip the wizard and launch Project Alpha directly.
- ``--reconfigure`` → always open the Setup Wizard so the user can update
  Telegram / broker credentials later without deleting the ``.env`` file.

Usage:
    python -m alpha.gui.launcher
    python -m alpha.gui.launcher --reconfigure
"""

from __future__ import annotations

import argparse
import sys

from .setup_wizard.readiness import is_configured


def _open_wizard() -> None:
    """Launch the Setup Wizard GUI."""
    from alpha.gui.setup_wizard.main import main as wizard_main

    wizard_main()


def _launch_runtime() -> None:
    """Launch Project Alpha directly behind a branded splash screen.

    Shows a frameless startup splash while the component graph
    initializes, then hands off to the blocking runtime loop.
    """

    def _init():
        from alpha.cli.bootstrap import initialize_application
        from alpha.infrastructure.config.loader import load_config

        config = load_config()
        ctx = initialize_application(config)
        return (config, ctx)

    def _work(state) -> None:
        import asyncio

        from alpha.runtime.runner import Runner

        config, ctx = state

        async def _run() -> None:
            runner = Runner(config=config, ctx=ctx)
            await runner.start()

        try:
            asyncio.run(_run())
        except KeyboardInterrupt:
            pass

    from alpha.gui.setup_wizard.loading import run_startup

    def _on_error(exc: Exception) -> None:
        print(f"Failed to launch Project Alpha: {exc}", file=sys.stderr)

    run_startup(init=_init, work=_work, on_error=_on_error)


def launch(reconfigure: bool = False) -> int:
    """Run Project Alpha based on current configuration.

    Args:
        reconfigure: Force the Setup Wizard open (Settings/Reconfigure).

    Returns:
        Process exit code (0 for success).
    """
    if reconfigure:
        _open_wizard()
        return 0

    if not is_configured():
        print("No valid configuration found — opening Setup Wizard.")
        _open_wizard()
        return 0

    print("Valid configuration found — launching Project Alpha.")
    _launch_runtime()
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="alpha-launcher",
        description="Launch Project Alpha (opens Setup Wizard on first launch).",
    )
    parser.add_argument(
        "--reconfigure",
        action="store_true",
        help="Open the Setup Wizard to update Telegram / broker credentials.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for the smart launcher."""
    args = _build_parser().parse_args(argv)
    return launch(reconfigure=args.reconfigure)


if __name__ == "__main__":
    sys.exit(main())
