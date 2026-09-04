"""Angel One broker configuration for Version 1.0."""
import customtkinter as ctk

from .. import theme
from ..widgets import FormField, StepFrame


class AngelOneStep(StepFrame):
    """Angel One credential collection screen.

    Field names mirror ``AngelOneConfig`` in
    ``alpha.infrastructure.config.models`` so saved values map cleanly.
    """

    def __init__(self, parent, controller):
        super().__init__(
            parent,
            controller,
            title="Angel One Connection",
            subtitle="Connect your Angel One trading account (V1 supports Angel One only)",
        )

    # ------------------------------------------------------------------
    # Body
    # ------------------------------------------------------------------

    def _build_body(self, body: ctk.CTkFrame):
        self.api_key_field = FormField(
            body, label="API Key", required_hint="From the Angel One SmartAPI dashboard."
        )
        self.client_code_field = FormField(
            body, label="Client Code", required_hint="Your Angel One client/user ID."
        )
        self.password_field = FormField(
            body, label="Password", show="*", required_hint="Your Angel One trading password."
        )
        self.totp_field = FormField(
            body,
            label="TOTP Secret (optional)",
            required_hint="Leave blank if TOTP is not enabled on your account.",
        )

        note_label = ctk.CTkLabel(
            body,
            text=(
                "Credentials are stored locally in your project .env file "
                "and used only to connect to Angel One SmartAPI."
            ),
            font=theme.FONT_SMALL,
            text_color=theme.COLORS["muted"],
            wraplength=theme.CONTENT_WIDTH - theme.SPACING["xxl"],
            justify="left",
        )
        note_label.grid(
            row=self._next_free_row(body), column=0, sticky="w", pady=(theme.SPACING["lg"], 0)
        )

    # ------------------------------------------------------------------
    # Hooks
    # ------------------------------------------------------------------

    def on_show(self):
        self._prefill()
        self.api_key_field.focus()

    def _prefill(self) -> None:
        """Populate fields from existing config when reconfigure is running."""
        angel_one = self.controller.get_config().get("angel_one", {}) or {}
        for source_key, field in (
            ("api_key", self.api_key_field),
            ("client_code", self.client_code_field),
            ("password", self.password_field),
            ("totp_secret", self.totp_field),
        ):
            value = str(angel_one.get(source_key, "") or "")
            if value:
                field.entry.insert(0, value)

    def validate(self) -> bool:
        api_key = self.api_key_field.value()
        client_code = self.client_code_field.value()
        password = self.password_field.value()
        totp_secret = self.totp_field.value()

        ok = True

        if not api_key:
            self.api_key_field.set_error("API Key is required.", danger=True)
            ok = False
        else:
            self.api_key_field.clear_error()

        if not client_code:
            self.client_code_field.set_error("Client Code is required.", danger=True)
            ok = False
        else:
            self.client_code_field.clear_error()

        if not password:
            self.password_field.set_error("Password is required.", danger=True)
            ok = False
        else:
            self.password_field.clear_error()

        self.controller.update_config("angel_one", {
            "api_key": api_key,
            "client_code": client_code,
            "password": password,
            "totp_secret": totp_secret,
        })
        return ok
