"""Welcome screen for Version 1.0."""
import customtkinter as ctk

from .. import resources, theme
from ..widgets import StepFrame


class WelcomeStep(StepFrame):
    """Branded welcome screen with terms acceptance."""

    def __init__(self, parent, controller):
        super().__init__(
            parent,
            controller,
            title="Welcome to Project Alpha",
            subtitle="Institutional-grade signals for Indian markets",
        )

    # ------------------------------------------------------------------
    # Body
    # ------------------------------------------------------------------

    def _build_body(self, body: ctk.CTkFrame):
        logo = resources.load_logo_image(size=(112, 112))
        if logo is not None:
            logo_label = ctk.CTkLabel(body, image=logo, text="")
            logo_label.grid(row=0, column=0, pady=(theme.SPACING["lg"], theme.SPACING["lg"]))

        tagline = ctk.CTkLabel(
            body,
            text="This wizard will configure Project Alpha for your trading needs.\n"
                 "Set up Telegram alerts and your Angel One broker in under a minute.",
            font=theme.FONT_BODY,
            text_color=theme.COLORS["fg_alt"],
            wraplength=theme.CONTENT_WIDTH - theme.SPACING["xxl"],
            justify="center",
        )
        tagline.grid(row=1, column=0, pady=(0, theme.SPACING["lg"]))

        features = (
            "\u2022 Telegram trade alerts and status updates\n"
            "\u2022 Angel One broker connectivity\n"
            "\u2022 Live NIFTY and BANKNIFTY signals"
        )
        features_label = ctk.CTkLabel(
            body,
            text=features,
            font=theme.FONT_SMALL,
            text_color=theme.COLORS["muted"],
            wraplength=theme.CONTENT_WIDTH - theme.SPACING["xxl"],
            justify="left",
        )
        features_label.grid(row=2, column=0, pady=(0, theme.SPACING["xl"]))

        self.accept_var = ctk.BooleanVar(value=False)
        accept_check = ctk.CTkCheckBox(
            body,
            text="I accept the Terms of Service and Privacy Policy",
            variable=self.accept_var,
            command=self._on_accept_toggled,
            fg_color=theme.COLORS["accent"],
            hover_color=theme.COLORS["accent_hover"],
            text_color=theme.COLORS["fg"],
            font=theme.FONT_SMALL,
        )
        accept_check.grid(row=3, column=0, pady=(theme.SPACING["sm"], 0))

        self.terms_note = ctk.CTkLabel(
            body,
            text="",
            font=theme.FONT_TINY,
            text_color=theme.COLORS["muted"],
        )
        self.terms_note.grid(row=4, column=0, pady=(theme.SPACING["xs"], 0))

    def _on_accept_toggled(self):
        if self.accept_var.get():
            self.terms_note.configure(text="")
            self.next_btn.configure(state="normal")
        else:
            self.next_btn.configure(state="disabled")

    # ------------------------------------------------------------------
    # Hooks
    # ------------------------------------------------------------------

    def on_show(self):
        self.next_btn.configure(state="normal" if self.accept_var.get() else "disabled")

    def validate(self) -> bool:
        if not self.accept_var.get():
            self.terms_note.configure(
                text="Please accept the Terms of Service to continue.",
                text_color=theme.COLORS["danger"],
            )
            return False
        return True
