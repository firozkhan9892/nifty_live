"""Setup Wizard Application - Version 1.0 (polished)."""
import os

import customtkinter as ctk

from alpha.infrastructure.config import load_config

from . import resources, theme
from .env_writer import save_setup_to_env
from .loading import run_with_loading


class SetupWizardApp(ctk.CTk):
    """CustomTkinter first-run setup wizard for Project Alpha."""

    def __init__(self):
        theme.apply_theme()
        super().__init__()
        self.title(theme.WINDOW_TITLE)
        self.geometry("720x560")
        self.minsize(640, 480)

        self._set_window_icon()
        self._center_window()
        self._build_menu()

        # Existing configuration (reused for defaults + launch).
        self.config = load_config()
        # Wizard-collected settings (independent of the AlphaConfig object).
        self.setup_data: dict = self._seed_setup_data()
        self.current_step = 0
        self._steps: list = []

        self._build_layout()
        self.show_step(self.current_step)

    # ------------------------------------------------------------------
    # Window setup
    # ------------------------------------------------------------------

    def _set_window_icon(self) -> None:
        try:
            import sys

            # Windows: use a proper .ico so the taskbar / alt-tab show branding.
            if sys.platform == "win32":
                icon = resources.get_icon_path()
                if icon is not None:
                    self.iconbitmap(str(icon))
                    return
        except Exception:  # noqa: BLE001 - icon is cosmetic
            pass

        # Fallback: PhotoImage from the PNG logo.
        logo = resources.get_logo_path()
        if logo is None:
            return
        try:
            self.iconphoto(False, __import__("tkinter").PhotoImage(file=str(logo)))
        except Exception:  # noqa: BLE001 - icon is cosmetic
            pass

    def _center_window(self) -> None:
        self.update_idletasks()
        width = self.winfo_width()
        height = self.winfo_height()
        x = (self.winfo_screenwidth() - width) // 2
        y = (self.winfo_screenheight() - height) // 3
        self.geometry(f"{width}x{height}+{x}+{y}")

    # ------------------------------------------------------------------
    # Menu bar
    # ------------------------------------------------------------------

    def _build_menu(self) -> None:
        import tkinter as tk

        menubar = tk.Menu(self)

        file_menu = tk.Menu(menubar, tearoff=0)
        file_menu.add_command(label="Save Configuration", command=self._menu_save)
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self.destroy)
        menubar.add_cascade(label="File", menu=file_menu)

        settings_menu = tk.Menu(menubar, tearoff=0)
        settings_menu.add_command(label="Telegram...", command=lambda: self.go_to_step(1))
        settings_menu.add_command(label="Broker...", command=lambda: self.go_to_step(2))
        settings_menu.add_separator()
        settings_menu.add_command(label="Test Telegram...", command=lambda: self.go_to_step(4))
        menubar.add_cascade(label="Settings", menu=settings_menu)

        help_menu = tk.Menu(menubar, tearoff=0)
        help_menu.add_command(label="About Project Alpha", command=self._show_about)
        menubar.add_cascade(label="Help", menu=help_menu)

        self.config(menu=menubar)

    def _menu_save(self) -> None:
        try:
            self.save_configuration()
            from tkinter import messagebox
            messagebox.showinfo("Saved", "Configuration saved to .env.")
        except Exception as exc:  # noqa: BLE001 - surface failure to the user
            from tkinter import messagebox
            messagebox.showerror("Error", f"Failed to save configuration: {exc}")

    def _show_about(self) -> None:
        from tkinter import messagebox
        messagebox.showinfo(
            "About Project Alpha",
            f"{theme.APP_NAME} v{theme.APP_VERSION}\n\n"
            f"{theme.APP_TAGLINE}\n\n"
            "A quantitative trading research platform for Indian markets.",
        )

    def go_to_step(self, step_index: int) -> None:
        """Jump to an arbitrary wizard step (used by the Settings menu)."""
        if 0 <= step_index <= 5:
            self.current_step = step_index
            self.show_step(step_index)

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------

    def _build_layout(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.content_frame = ctk.CTkFrame(self, fg_color=theme.COLORS["bg"], corner_radius=0)
        self.content_frame.grid(row=0, column=0, sticky="nsew")
        self.content_frame.grid_columnconfigure(0, weight=1)
        self.content_frame.grid_rowconfigure(0, weight=1)

    # ------------------------------------------------------------------
    # Configuration access for steps
    # ------------------------------------------------------------------

    def _seed_setup_data(self) -> dict:
        """Pre-fill wizard settings from an existing ``.env`` config.

        Lets the wizard act as a Settings/Reconfigure screen: fields are
        populated with current values so the user can update rather than
        re-enter everything from scratch.
        """
        cfg = self.config

        telegram = cfg.notifications.telegram
        angel_one = cfg.angel_one

        return {
            "telegram": {
                "enabled": bool(telegram.bot_token) and bool(telegram.chat_id),
                "token": telegram.bot_token,
                "chat_id": telegram.chat_id,
            },
            "broker": {"type": "angel_one"},
            "angel_one": {
                "api_key": angel_one.api_key,
                "client_code": angel_one.client_code,
                "password": angel_one.password,
                "totp_secret": angel_one.totp_secret,
            },
        }

    def update_config(self, key: str, value) -> None:
        self.setup_data[key] = value

    def get_config(self) -> dict:
        return self.setup_data

    def save_configuration(self) -> None:
        """Persist wizard settings to the project .env file."""
        save_setup_to_env(self.setup_data)
        # Re-load so the launch path reflects the newly saved values.
        self.config = load_config()

    def launch_application(self, on_done, on_error) -> None:
        """Apply saved settings and start the runtime behind a loading screen.

        Initializes the shared component graph, then hands the runtime
        to a background thread so the loading screen can close once
        startup is complete.
        """
        self._apply_setup_to_environment()

        def _work():
            import asyncio
            import threading

            from alpha.cli.bootstrap import initialize_application
            from alpha.runtime.runner import Runner

            config = load_config()
            ctx = initialize_application(config)

            async def _run():
                runner = Runner(config=config, ctx=ctx)
                await runner.start()

            thread = threading.Thread(
                target=lambda: asyncio.run(_run()),
                name="alpha-runtime",
                daemon=True,
            )
            thread.start()

        run_with_loading(self, work=_work, done=on_done, on_error=on_error)

    def _apply_setup_to_environment(self) -> None:
        # Make sure wizard values win over any pre-set process environment.
        telegram = self.setup_data.get("telegram", {}) or {}
        if telegram.get("token"):
            os.environ["TELEGRAM_BOT_TOKEN"] = telegram["token"]
        if telegram.get("chat_id"):
            os.environ["TELEGRAM_CHAT_ID"] = telegram["chat_id"]

        angel_one = self.setup_data.get("angel_one", {}) or {}
        for source_key, env_name in (
            ("api_key", "ANGEL_ONE_API_KEY"),
            ("client_code", "ANGEL_ONE_CLIENT_ID"),
            ("password", "ANGEL_ONE_PASSWORD"),
            ("totp_secret", "ANGEL_ONE_TOTP_SECRET"),
        ):
            value = angel_one.get(source_key)
            if value:
                os.environ[env_name] = str(value)

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    def show_step(self, step_index):
        for widget in self.content_frame.winfo_children():
            widget.destroy()
        self._steps = []

        if step_index == 0:
            from .steps.welcome_step import WelcomeStep

            step_cls = WelcomeStep
        elif step_index == 1:
            from .steps.telegram_step import TelegramStep

            step_cls = TelegramStep
        elif step_index == 2:
            from .steps.broker_step import BrokerStep

            step_cls = BrokerStep
        elif step_index == 3:
            from .steps.angelone_step import AngelOneStep

            step_cls = AngelOneStep
        elif step_index == 4:
            from .steps.test_step import TestStep

            step_cls = TestStep
        elif step_index == 5:
            from .steps.summary_step import SummaryStep

            step_cls = SummaryStep

        step = step_cls(self.content_frame, self)
        self._steps.append(step)
        step.grid(row=0, column=0, sticky="nsew")

        self._update_nav_state()
        step.on_show()

    def _current_step(self):
        return self._steps[0] if self._steps else None

    def _update_nav_state(self):
        step = self._current_step()
        if step is None:
            return
        step.back_btn.configure(state="disabled" if self.current_step == 0 else "normal")
        step.next_btn.configure(text="Finish" if self.current_step == 5 else "Next")

    def go_next(self):
        if self.current_step < 5:
            self.current_step += 1
            self.show_step(self.current_step)

    def go_back(self):
        if self.current_step > 0:
            self.current_step -= 1
            self.show_step(self.current_step)


def main() -> None:
    """Launch the setup wizard."""
    app = SetupWizardApp()
    app.mainloop()


if __name__ == "__main__":
    main()
