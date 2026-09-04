"""Summary, save, and launch for Version 1.0."""
from tkinter import messagebox

import customtkinter as ctk

from .. import theme
from ..widgets import StepFrame


class SummaryStep(StepFrame):
    """Review collected settings, save them, and launch Project Alpha."""

    def __init__(self, parent, controller):
        super().__init__(
            parent,
            controller,
            title="Configuration Summary",
            subtitle="Review your settings, then finish to save and launch",
        )

    # ------------------------------------------------------------------
    # Body
    # ------------------------------------------------------------------

    def _build_body(self, body: ctk.CTkFrame):
        self._rows: list[tuple[ctk.CTkLabel, ctk.CTkLabel]] = []

        intro_label = ctk.CTkLabel(
            body,
            text=(
                "Settings below are stored locally in your project .env "
                "file and applied when Project Alpha starts."
            ),
            font=theme.FONT_SMALL,
            text_color=theme.COLORS["muted"],
            wraplength=theme.CONTENT_WIDTH - theme.SPACING["xxl"],
            justify="left",
        )
        intro_label.grid(
            row=self._next_free_row(body), column=0, sticky="w", pady=(0, theme.SPACING["md"])
        )

        self._build_row(body, "Telegram", "Disabled")
        self._build_row(body, "Broker", "Not selected")
        self._build_row(body, "API Key", "Not set")
        self._build_row(body, "Client Code", "Not set")

    def _build_row(self, body: ctk.CTkFrame, key: str, value: str) -> None:
        key_label = ctk.CTkLabel(
            body,
            text=key,
            font=theme.FONT_BODY,
            text_color=theme.COLORS["muted"],
            anchor="w",
        )
        key_label.grid(
            row=self._next_free_row(body), column=0, sticky="w", pady=(theme.SPACING["sm"], 0)
        )

        value_label = ctk.CTkLabel(
            body,
            text=value,
            font=theme.FONT_BODY,
            text_color=theme.COLORS["fg"],
            anchor="w",
        )
        value_label.grid(
            row=self._next_free_row(body), column=0, sticky="w", padx=(theme.SPACING["lg"], 0)
        )
        self._rows.append((key_label, value_label))

    # ------------------------------------------------------------------
    # Hooks
    # ------------------------------------------------------------------

    def on_show(self):
        self._refresh_summary()

    def _refresh_summary(self) -> None:
        setup = self.controller.get_config()

        telegram = setup.get("telegram", {}) or {}
        telegram_text = "Enabled" if telegram.get("enabled") else "Disabled"
        if telegram.get("enabled") and telegram.get("chat_id"):
            telegram_text += f"  (chat {telegram['chat_id']})"

        broker = setup.get("broker", {}) or {}
        broker_text = str(broker.get("type") or "Not selected").title()

        angel_one = setup.get("angel_one", {}) or {}
        api_key = self._mask(angel_one.get("api_key", ""))
        client_code = angel_one.get("client_code") or "Not set"

        values = [telegram_text, broker_text, api_key, client_code]
        for _, (value_label, value) in zip(self._rows, values, strict=True):
            value_label.configure(text=str(value))

    def _mask(self, value: str) -> str:
        if not value:
            return "Not set"
        return "*" * min(len(value), 8)

    def _on_next(self):
        try:
            self.controller.save_configuration()
        except Exception as exc:  # noqa: BLE001 - surface failure to the user
            messagebox.showerror("Error", f"Failed to save configuration: {exc}")
            return

        self.controller.launch_application(
            on_done=lambda: messagebox.showinfo(
                "Success",
                "Project Alpha launched successfully with your configuration.",
            ),
            on_error=lambda exc: messagebox.showerror(
                "Error",
                f"Failed to launch Project Alpha: {exc}",
            ),
        )
