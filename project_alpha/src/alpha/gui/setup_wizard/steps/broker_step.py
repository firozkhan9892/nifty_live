"""Broker selection for Version 1.0 — Angel One only."""
import customtkinter as ctk

from .. import theme
from ..widgets import StepFrame


class BrokerStep(StepFrame):
    """Broker selection screen (single supported broker in V1)."""

    def __init__(self, parent, controller):
        super().__init__(
            parent,
            controller,
            title="Select Your Broker",
            subtitle="Project Alpha connects to your broker for live execution",
        )

    def _build_body(self, body: ctk.CTkFrame):
        self.broker_var = ctk.StringVar(value="angel_one")

        card = ctk.CTkFrame(
            body,
            fg_color=theme.COLORS["surface"],
            border_color=theme.COLORS["accent"],
            border_width=2,
            corner_radius=12,
        )
        card.grid(row=0, column=0, sticky="ew", pady=(theme.SPACING["sm"], theme.SPACING["md"]))
        card.grid_columnconfigure(0, weight=1)

        radio = ctk.CTkRadioButton(
            card,
            text="Angel One",
            variable=self.broker_var,
            value="angel_one",
            font=theme.FONT_SUBHEADING,
            fg_color=theme.COLORS["accent"],
            hover_color=theme.COLORS["accent_hover"],
            text_color=theme.COLORS["fg"],
        )
        radio.grid(row=0, column=0, sticky="w", padx=theme.SPACING["lg"], pady=theme.SPACING["lg"])

        desc = ctk.CTkLabel(
            card,
            text="SmartAPI — NSE, BSE, NFO and MCX via Angel Broking",
            font=theme.FONT_SMALL,
            text_color=theme.COLORS["muted"],
            anchor="w",
        )
        desc.grid(
            row=1,
            column=0,
            sticky="w",
            padx=(theme.SPACING["lg"], 0),
            pady=(0, theme.SPACING["lg"]),
        )

        note = ctk.CTkLabel(
            body,
            text="Angel One is the only supported broker in Version 1.0. "
                 "More brokers are coming soon.",
            font=theme.FONT_SMALL,
            text_color=theme.COLORS["muted"],
            wraplength=theme.CONTENT_WIDTH - theme.SPACING["xxl"],
            justify="left",
        )
        note.grid(row=self._next_free_row(body), column=0, sticky="w", pady=theme.SPACING["md"])

    def validate(self) -> bool:
        self.controller.update_config("broker", {"type": self.broker_var.get()})
        return True
