"""Test Telegram connection for Version 1.0."""
import customtkinter as ctk

from alpha.infrastructure.config.models import TelegramConfig
from alpha.notifications.telegram import TelegramNotifier

from .. import theme
from ..widgets import StepFrame


class TestStep(StepFrame):
    """Send a test message through the configured Telegram bot.

    Reuses the existing ``TelegramNotifier`` — no duplicate send logic.
    """

    def __init__(self, parent, controller):
        super().__init__(
            parent,
            controller,
            title="Test Telegram Connection",
            subtitle="Confirm your bot can reach you before going live",
        )

    # ------------------------------------------------------------------
    # Body
    # ------------------------------------------------------------------

    def _build_body(self, body: ctk.CTkFrame):
        hint_label = ctk.CTkLabel(
            body,
            text="We'll send a test message to your configured Telegram chat.",
            font=theme.FONT_BODY,
            text_color=theme.COLORS["fg_alt"],
            wraplength=theme.CONTENT_WIDTH - theme.SPACING["xxl"],
            justify="center",
        )
        hint_label.grid(
            row=self._next_free_row(body), column=0, sticky="ew", pady=(0, theme.SPACING["lg"])
        )

        self.test_btn = ctk.CTkButton(
            body,
            text="Send Test Message",
            command=self.test_connection,
            fg_color=theme.COLORS["accent"],
            hover_color=theme.COLORS["accent_hover"],
            text_color="#FFFFFF",
            height=44,
            corner_radius=10,
            font=theme.FONT_BODY,
        )
        self.test_btn.grid(
            row=self._next_free_row(body), column=0, sticky="ew", pady=(0, theme.SPACING["lg"])
        )

        self.result_label = ctk.CTkLabel(
            body,
            text="",
            font=theme.FONT_BODY,
            wraplength=theme.CONTENT_WIDTH - theme.SPACING["xxl"],
            justify="center",
        )
        self.result_label.grid(row=self._next_free_row(body), column=0, sticky="ew")

    # ------------------------------------------------------------------
    # Hooks
    # ------------------------------------------------------------------

    def _build_notifier(self) -> TelegramNotifier | None:
        """Build a notifier from collected config or return None if incomplete."""
        telegram = self.controller.get_config().get("telegram", {})
        token = telegram.get("token", "").strip()
        chat_id = telegram.get("chat_id", "").strip()
        enabled = telegram.get("enabled", False)

        if not enabled or not token or not chat_id:
            self.result_label.configure(
                text="Enable Telegram and complete the Telegram configuration step first.",
                text_color=theme.COLORS["warning"],
            )
            return None

        config = TelegramConfig(
            enabled=enabled,
            bot_token=token,
            chat_id=chat_id,
        )
        return TelegramNotifier(config)

    def test_connection(self):
        self.test_btn.configure(state="disabled", text="Sending...")
        self.result_label.configure(
            text="Sending test message...", text_color=theme.COLORS["muted"]
        )

        try:
            notifier = self._build_notifier()
            if notifier is None:
                self.test_btn.configure(state="normal", text="Send Test Message")
                return

            sent = notifier.send_message(
                "Project Alpha — Setup wizard connection test successful."
            )
            if sent:
                self.result_label.configure(
                    text="Connection successful. Test message delivered.",
                    text_color=theme.COLORS["success"],
                )
            else:
                self.result_label.configure(
                    text="Connection failed. Please check your credentials.",
                    text_color=theme.COLORS["danger"],
                )
        except Exception as exc:  # noqa: BLE001 - surface any failure to the user
            self.result_label.configure(
                text=f"Connection failed: {exc}",
                text_color=theme.COLORS["danger"],
            )

        self.test_btn.configure(state="normal", text="Send Test Message")
