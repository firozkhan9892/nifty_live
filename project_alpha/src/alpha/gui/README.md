# Project Alpha — Desktop Experience

A commercial-quality Windows desktop experience for Project Alpha, a
quantitative trading research platform for Indian markets.

## Features

- **First-launch Setup Wizard only.** On a fresh install the branded
  wizard guides you through Telegram notifications and Angel One broker
  configuration.
- **Instant launch when configured.** When a valid `.env` already exists,
  the wizard is skipped and Project Alpha launches directly behind a
  branded splash screen.
- **Settings / Reconfigure.** Re-open the wizard at any time to update
  Telegram and broker credentials without deleting `.env` — the fields
  are pre-filled from the current configuration.
- **Project Alpha logo and Windows icon.** A branded `logo.png` and a
  multi-size `app.ico` (taskbar / window icon) are generated on first run.
- **Loading / splash screen.** A frameless splash with logo, version,
  spinner, and status text is shown while Project Alpha initializes.
- **Menu bar.** The wizard includes File / Settings / Help menus.
- **Consistent styling.** Dark financial-terminal theme with branded
  colors, rounded buttons, and consistent spacing.

## Requirements

- Python 3.10+
- CustomTkinter
- Pillow (for logo / icon generation)

## Usage

```bash
# Launch Project Alpha (Setup Wizard on first launch, splash otherwise)
python -m alpha.gui.launcher

# Force-open the Setup Wizard (Settings / Reconfigure)
python -m alpha.gui.launcher --reconfigure
```

The same entry points are exposed through the `alpha` CLI:

```bash
alpha launch   # smart launch (wizard only on first run)
alpha setup    # open the Setup Wizard to reconfigure
```

## Assets

The logo (`logo.png`) and Windows icon (`app.ico`) live in
`src/alpha/gui/setup_wizard/resources/`. They are generated on first
run with Pillow if absent, so the project ships with zero required
binary assets.
