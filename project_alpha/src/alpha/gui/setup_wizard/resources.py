"""Application logo and asset support.

Ships with a zero-asset design: if a ``logo.png`` is present in the
``resources`` folder it is used; otherwise a branded placeholder logo is
generated on first run with Pillow. A matching Windows ``app.ico`` is
derived from the logo for the taskbar / window icon. If Pillow is
unavailable, the UI falls back to a text logo.
"""

from __future__ import annotations

import logging
from pathlib import Path

import customtkinter as ctk

from . import theme

logger = logging.getLogger(__name__)

RESOURCES_DIR = Path(__file__).resolve().parent / "resources"
LOGO_FILENAME = "logo.png"
LOGO_PATH = RESOURCES_DIR / LOGO_FILENAME
ICON_FILENAME = "app.ico"
ICON_PATH = RESOURCES_DIR / ICON_FILENAME

_LOGO_CTK_IMAGE = None


def get_logo_path() -> Path | None:
    """Return the logo file path, generating one if needed."""
    if LOGO_PATH.exists():
        return LOGO_PATH
    if not _generate_logo():
        return None
    return LOGO_PATH


def get_icon_path() -> Path | None:
    """Return the Windows ``.ico`` path, generating it from the logo.

    Used with ``iconbitmap`` so the taskbar and window icon show the
    Project Alpha branding. Returns ``None`` when the logo is unavailable.
    """
    if ICON_PATH.exists():
        return ICON_PATH
    if not _generate_icon():
        return None
    return ICON_PATH


def load_logo_image(size: tuple[int, int] = (64, 64)):
    """Return a CTkImage for the app logo (cached) or None."""
    global _LOGO_CTK_IMAGE

    if _LOGO_CTK_IMAGE is not None:
        return _LOGO_CTK_IMAGE

    path = get_logo_path()
    if path is None:
        return None

    try:
        from PIL import Image

        pil_image = Image.open(path).convert("RGBA")
        _LOGO_CTK_IMAGE = ctk.CTkImage(light_image=pil_image, dark_image=pil_image, size=size)
        return _LOGO_CTK_IMAGE
    except Exception:  # noqa: BLE001 - asset loading must never crash the UI
        logger.warning("Could not load application logo; using text logo.")
        return None


def _generate_logo() -> bool:
    """Draw a simple branded 'A' logo on a navy rounded square."""
    try:
        from PIL import Image, ImageDraw, ImageFont

        size = (256, 256)
        img = Image.new("RGBA", size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)

        # Rounded-square background in brand blue
        margin = 16
        radius = 56
        draw.rounded_rectangle(
            [margin, margin, size[0] - margin, size[1] - margin],
            radius=radius,
            fill=theme.COLORS["accent"],
        )

        # Letter "A" in white
        try:
            font = ImageFont.truetype("segoeuib.ttf", 150)
        except Exception:  # noqa: BLE001 - fall back to default bitmap font
            font = ImageFont.load_default()

        draw.text(
            (size[0] / 2, size[1] / 2),
            "A",
            font=font,
            fill="#FFFFFF",
            anchor="mm",
        )

        RESOURCES_DIR.mkdir(parents=True, exist_ok=True)
        img.save(LOGO_PATH)
        return True
    except Exception:  # noqa: BLE001 - logo generation is best-effort
        logger.warning("Could not generate application logo.")
        return False


def _generate_icon() -> bool:
    """Create a multi-size Windows ``.ico`` from the logo PNG."""
    try:
        logo = get_logo_path()
        if logo is None:
            return False

        from PIL import Image

        img = Image.open(logo).convert("RGBA")
        sizes = [(16, 16), (32, 32), (48, 48), 64, 128, 256]
        ico_sizes = [(s, s) if isinstance(s, int) else s for s in sizes]
        RESOURCES_DIR.mkdir(parents=True, exist_ok=True)
        img.save(ICON_PATH, format="ICO", sizes=ico_sizes)
        return True
    except Exception:  # noqa: BLE001 - icon generation is best-effort
        logger.warning("Could not generate application icon.")
        return False
