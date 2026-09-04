"""Telegram configuration for Version 1.0."""
import re

import customtkinter as ctk

from .. import theme
from ..widgets import StepFrame

_TOKEN_RE = re.compile(r"^\d{6,12}:[A-Za-z0-9_-]{30,}$")


class TelegramStep(StepFrame):
    """Collect Telegram bot token and chat ID with inline validation."""

    def __init__(self, parent, controller):
        super().__init__(
            parent,
            controller,
            title="Telegram Notifications",
            subtitle="Receive trade alerts and market updates on your phone",
        )

    # ------------------------------------------------------------------
    # Body
    # ------------------------------------------------------------------

    def _build_body(self, body: ctk.CTkFrame):
        self._token_label = self._field_label(body, "Bot Token")
        self.token_entry = self._field_entry(body, show="")
        self._token_error = self._field_error(body)

        self._chat_label = self._field_label(body, "Chat ID")
        self.chat_id_entry = self._field_entry(body)
        self._chat_error = self._field_error(body)

        self.enabled_var = ctk.BooleanVar(value=True)
        enabled_check = ctk.CTkCheckBox(
            body,
            text="Enable Telegram notifications",
            variable=self.enabled_var,
            fg_color=theme.COLORS["accent"],
            hover_color=theme.COLORS["accent_hover"],
            text_color=theme.COLORS["fg"],
            font=theme.FONT_SMALL,
        )
        enabled_check.grid(
            row=self._next_free_row(body), column=0, sticky="w", pady=(theme.SPACING["lg"], 0)
        )

        help_text = (
            "How to get these:\n"
            "1. Message @BotFather and use /newbot to create a bot token.\n"
            "2. Message your new bot, then send /getid to @userinfobot "
            "to find your chat ID."
        )
        help_label = ctk.CTkLabel(
            body,
            text=help_text,
            font=theme.FONT_SMALL,
            text_color=theme.COLORS["muted"],
            wraplength=theme.CONTENT_WIDTH - theme.SPACING["xxl"],
            justify="left",
        )
        help_label.grid(
            row=self._next_free_row(body), column=0, sticky="w", pady=(theme.SPACING["lg"], 0)
        )

    def _field_label(self, body: ctk.CTkFrame, text: str) -> ctk.CTkLabel:
        label = ctk.CTkLabel(
            body,
            text=text,
            font=theme.FONT_BODY,
            text_color=theme.COLORS["fg"],
            anchor="w",
        )
        label.grid(
            row=self._next_free_row(body), column=0, sticky="w", pady=(theme.SPACING["md"], 0)
        )
        return label

    def _field_entry(self, body: ctk.CTkFrame, show: str = "") -> ctk.CTkEntry:
        entry = ctk.CTkEntry(
            body,
            width=theme.CONTENT_WIDTH - theme.SPACING["xxl"],
            height=38,
            fg_color=theme.COLORS["input_bg"],
            border_color=theme.COLORS["border"],
            text_color=theme.COLORS["fg"],
            font=theme.FONT_BODY,
            show=show,
        )
        entry.grid(
            row=self._next_free_row(body), column=0, sticky="ew", pady=(theme.SPACING["sm"], 0)
        )
        return entry

    def _field_error(self, body: ctk.CTkFrame) -> ctk.CTkLabel:
        label = ctk.CTkLabel(
            body,
            text="",
            font=theme.FONT_TINY,
            text_color=theme.COLORS["danger"],
            anchor="w",
        )
        label.grid(row=self._next_free_row(body), column=0, sticky="w")
        return label

    # ------------------------------------------------------------------
    # Hooks
    # ------------------------------------------------------------------

    def on_show(self):
        self._prefill()
        self.token_entry.focus_set()

    def _prefill(self) -> None:
        """Populate fields from existing config when reconfigure is running."""
        telegram = self.controller.get_config().get("telegram", {}) or {}
        token = str(telegram.get("token", "") or "")
        chat_id = str(telegram.get("chat_id", "") or "")
        enabled = bool(telegram.get("enabled", True))

        if token:
            self.token_entry.insert(0, token)
        if chat_id:
            self.chat_id_entry.insert(0, chat_id)
        self.enabled_var.set(enabled)

    def validate(self) -> bool:
        token = self.token_entry.get().strip()
        chat_id = self.chat_id_entry.get().strip()
        enabled = self.enabled_var.get()

        ok = True

        if enabled:
            if not token:
                self._token_error.configure(
                    text="Bot token is required when notifications are enabled."
                )
                ok = False
            elif not _TOKEN_RE.match(token):
                self._token_error.configure(
                    text="This does not look like a Telegram bot token (e.g. 123456:ABC-DEF...)."
                )
                ok = False
            else:
                self._token_error.configure(text="")

            if not chat_id:
                self._chat_error.configure(
                    text="Chat ID is required when notifications are enabled."
                )
                ok = False
            else:
                self._chat_error.configure(text="")
        else:
            self._token_error.configure(text="")
            self._chat_error.configure(text="")

        self.controller.update_config("telegram", {
            "enabled": enabled,
            "token": token,
            "chat_id": chat_id,
        })
        return ok
