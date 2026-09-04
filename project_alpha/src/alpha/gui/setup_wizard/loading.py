"""Loading screen shown while Project Alpha initializes.

The launch work runs in a background thread so the splash animation
stays responsive; a poll loop on the Tk event loop completes it.

Two entry points are provided:

- ``run_with_loading`` — an overlay splash for the Setup Wizard
  (``LoadingScreen``), used when the app is launched from the wizard.
- ``run_startup`` — a standalone frameless splash (``StartupSplash``)
  used when Project Alpha launches directly from ``alpha launch`` on an
  already-configured machine.
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable
from typing import Any

import customtkinter as ctk

from . import resources, theme


class LoadingScreen(ctk.CTkToplevel):
    """Frameless splash window with logo, status text, and spinner."""

    def __init__(self, parent, message: str = "Launching Project Alpha..."):
        super().__init__(parent)
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.configure(fg_color=theme.COLORS["bg"])

        self._center_over(parent)

        container = ctk.CTkFrame(self, fg_color=theme.COLORS["surface"], corner_radius=16)
        container.pack(fill="both", expand=True, padx=theme.SPACING["lg"], pady=theme.SPACING["lg"])
        container.grid_columnconfigure(0, weight=1)

        logo = resources.load_logo_image(size=(80, 80))
        if logo is not None:
            logo_label = ctk.CTkLabel(container, image=logo, text="")
            logo_label.grid(row=0, column=0, pady=(theme.SPACING["xl"], theme.SPACING["sm"]))

        title = ctk.CTkLabel(
            container,
            text=theme.APP_NAME,
            font=theme.FONT_TITLE,
            text_color=theme.COLORS["fg"],
        )
        title.grid(row=1, column=0)

        version = ctk.CTkLabel(
            container,
            text=f"v{theme.APP_VERSION}",
            font=theme.FONT_TINY,
            text_color=theme.COLORS["muted"],
        )
        version.grid(row=2, column=0, pady=(0, theme.SPACING["sm"]))

        self.status_label = ctk.CTkLabel(
            container,
            text=message,
            font=theme.FONT_SMALL,
            text_color=theme.COLORS["muted"],
        )
        self.status_label.grid(row=3, column=0, pady=theme.SPACING["md"])

        self.progress = ctk.CTkProgressBar(
            container,
            width=220,
            fg_color=theme.COLORS["border"],
            progress_color=theme.COLORS["accent"],
        )
        self.progress.grid(row=4, column=0, pady=(0, theme.SPACING["xl"]))
        self.progress.start()

        self.lift()
        self.focus_force()

    def _center_over(self, parent) -> None:
        parent.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() - 380) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - 300) // 2
        self.geometry(f"380x300+{max(x, 0)}+{max(y, 0)}")

    def set_status(self, text: str) -> None:
        self.status_label.configure(text=text)
        self.update_idletasks()

    def close(self) -> None:
        self.progress.stop()
        self.destroy()


def run_with_loading(
    parent,
    work: Callable[[], Any],
    done: Callable[[], None] | None = None,
    on_error: Callable[[Exception], None] | None = None,
    message: str = "Launching Project Alpha...",
) -> None:
    """Run ``work`` in a background thread behind a loading screen.

    The Tk event loop polls the worker; ``done`` (or ``on_error``) runs
    on the main thread when the work completes.
    """
    loading = LoadingScreen(parent, message=message)
    error: dict[str, Exception] = {}

    def _worker() -> None:
        try:
            work()
        except Exception as exc:  # noqa: BLE001 - routed to on_error
            error["exc"] = exc

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()

    def _poll() -> None:
        if thread.is_alive():
            parent.after(80, _poll)
            return
        loading.close()
        if "exc" in error:
            if on_error is not None:
                on_error(error["exc"])
            return
        if done is not None:
            done()

    parent.after(80, _poll)


class StartupSplash(ctk.CTk):
    """Standalone frameless splash used when launching Project Alpha directly.

    Unlike ``LoadingScreen`` this is a root window (no wizard parent),
    so it works for the ``alpha launch`` path on an already-configured
    machine.
    """

    def __init__(self, message: str = "Launching Project Alpha..."):
        theme.apply_theme()
        super().__init__()
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.configure(fg_color=theme.COLORS["bg"])
        self._set_window_icon()
        self._center_on_screen()

        container = ctk.CTkFrame(self, fg_color=theme.COLORS["surface"], corner_radius=16)
        container.pack(fill="both", expand=True, padx=theme.SPACING["lg"], pady=theme.SPACING["lg"])
        container.grid_columnconfigure(0, weight=1)

        logo = resources.load_logo_image(size=(80, 80))
        if logo is not None:
            logo_label = ctk.CTkLabel(container, image=logo, text="")
            logo_label.grid(row=0, column=0, pady=(theme.SPACING["xl"], theme.SPACING["sm"]))

        title = ctk.CTkLabel(
            container,
            text=theme.APP_NAME,
            font=theme.FONT_TITLE,
            text_color=theme.COLORS["fg"],
        )
        title.grid(row=1, column=0)

        version = ctk.CTkLabel(
            container,
            text=f"v{theme.APP_VERSION}",
            font=theme.FONT_TINY,
            text_color=theme.COLORS["muted"],
        )
        version.grid(row=2, column=0, pady=(0, theme.SPACING["sm"]))

        self.status_label = ctk.CTkLabel(
            container,
            text=message,
            font=theme.FONT_SMALL,
            text_color=theme.COLORS["muted"],
        )
        self.status_label.grid(row=3, column=0, pady=theme.SPACING["md"])

        self.progress = ctk.CTkProgressBar(
            container,
            width=220,
            fg_color=theme.COLORS["border"],
            progress_color=theme.COLORS["accent"],
        )
        self.progress.grid(row=4, column=0, pady=(0, theme.SPACING["xl"]))
        self.progress.start()

        self.lift()
        self.focus_force()

    def _set_window_icon(self) -> None:
        if sys.platform != "win32":
            return
        try:
            icon = resources.get_icon_path()
            if icon is not None:
                self.iconbitmap(str(icon))
        except Exception:  # noqa: BLE001 - icon is cosmetic
            pass

    def _center_on_screen(self) -> None:
        self.update_idletasks()
        width = 380
        height = 300
        x = (self.winfo_screenwidth() - width) // 2
        y = (self.winfo_screenheight() - height) // 3
        self.geometry(f"{width}x{height}+{max(x, 0)}+{max(y, 0)}")

    def set_status(self, text: str) -> None:
        self.status_label.configure(text=text)
        self.update_idletasks()

    def close(self) -> None:
        self.progress.stop()
        self.destroy()


def run_startup(
    init: Callable[[], Any],
    work: Callable[[Any], Any],
    on_error: Callable[[Exception], None] | None = None,
    message: str = "Launching Project Alpha...",
) -> int:
    """Launch Project Alpha behind a standalone splash window.

    Runs ``init()`` on a background thread while the splash animates.
    Once initialization succeeds the splash closes and ``work(ctx)``
    runs on the main thread (the blocking runtime loop). ``on_error``
    runs on the main thread if either phase raises.

    Returns:
        0 on success, 1 on error.
    """
    splash = StartupSplash(message=message)
    state: dict[str, Any] = {"ctx": None, "error": None, "init_done": False}

    def _worker() -> None:
        try:
            state["ctx"] = init()
        except Exception as exc:  # noqa: BLE001 - routed to on_error
            state["error"] = exc
        finally:
            state["init_done"] = True

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()

    def _poll() -> None:
        if not state["init_done"]:
            splash.after(80, _poll)
            return
        splash.set_status("Project Alpha is running.")
        splash.after(250, splash.close)

    splash.after(80, _poll)
    splash.mainloop()

    if state["error"] is not None:
        if on_error is not None:
            on_error(state["error"])
        return 1

    try:
        work(state["ctx"])
    except Exception as exc:  # noqa: BLE001 - routed to on_error
        if on_error is not None:
            on_error(exc)
        return 1
    return 0
