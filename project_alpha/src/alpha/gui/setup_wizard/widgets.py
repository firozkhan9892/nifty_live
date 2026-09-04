"""Shared widgets for the setup wizard.

``StepFrame`` provides the branded scaffold every step reuses:
a header (logo + title), a scrollable body, and a footer with the
Back / Next navigation. Steps subclass it and fill in ``_build_body``.
"""

from __future__ import annotations

import customtkinter as ctk

from . import resources, theme


class StepFrame(ctk.CTkFrame):
    """Base scaffold for a wizard step.

    Subclasses implement ``_build_body(body)`` and optionally
    ``validate()``, ``on_show()``, and ``on_hide()``.
    """

    def __init__(self, parent, controller, title: str, subtitle: str = ""):
        super().__init__(parent, fg_color=theme.COLORS["bg"], corner_radius=0)
        self.controller = controller
        self.title_text = title
        self.subtitle_text = subtitle
        self._build_scaffold()

    # ------------------------------------------------------------------
    # Scaffold
    # ------------------------------------------------------------------

    def _build_scaffold(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # -- Header ----------------------------------------------------
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(
            row=0, column=0, sticky="ew", padx=theme.SPACING["xl"], pady=theme.SPACING["xl"]
        )
        header.grid_columnconfigure(1, weight=1)

        logo = resources.load_logo_image(size=(48, 48))
        if logo is not None:
            logo_label = ctk.CTkLabel(header, image=logo, text="")
            logo_label.grid(row=0, column=0, rowspan=2, sticky="w", padx=(0, theme.SPACING["lg"]))

        title_label = ctk.CTkLabel(
            header,
            text=self.title_text,
            font=theme.FONT_HEADING,
            text_color=theme.COLORS["fg"],
            anchor="w",
        )
        title_label.grid(row=0, column=1, sticky="w")

        if self.subtitle_text:
            sub_label = ctk.CTkLabel(
                header,
                text=self.subtitle_text,
                font=theme.FONT_SMALL,
                text_color=theme.COLORS["muted"],
                anchor="w",
            )
            sub_label.grid(row=1, column=1, sticky="w", pady=(2, 0))

        # -- Body (scrollable, centered content) ------------------------
        self._body_container = ctk.CTkScrollableFrame(
            self,
            fg_color="transparent",
            scrollbar_button_color=theme.COLORS["border"],
        )
        self._body_container.grid(row=1, column=0, sticky="nsew")
        self._body_container.grid_columnconfigure(0, weight=1)

        body = ctk.CTkFrame(self._body_container, fg_color="transparent")
        body.grid(
            row=0, column=0, sticky="nsew", padx=theme.SPACING["xxl"], pady=(0, theme.SPACING["lg"])
        )
        body.grid_columnconfigure(0, weight=1)
        body.configure(width=theme.CONTENT_WIDTH)

        self._build_body(body)

        # -- Footer ------------------------------------------------------
        footer = ctk.CTkFrame(self, fg_color=theme.COLORS["surface"], corner_radius=0)
        footer.grid(row=2, column=0, sticky="ew")
        footer.grid_columnconfigure(0, weight=1)
        footer.grid_columnconfigure(1, weight=1)

        self.back_btn = ctk.CTkButton(
            footer,
            text="Back",
            command=self.controller.go_back,
            fg_color=theme.COLORS["border"],
            hover_color=theme.COLORS["surface_hover"],
            text_color=theme.COLORS["fg"],
            width=100,
            height=40,
            corner_radius=10,
            border_width=1,
            border_color=theme.COLORS["border"],
            font=theme.FONT_BODY,
        )
        self.back_btn.grid(
            row=0, column=0, sticky="w", padx=theme.SPACING["xl"], pady=theme.SPACING["md"]
        )

        self.next_btn = ctk.CTkButton(
            footer,
            text="Next",
            command=self._on_next,
            fg_color=theme.COLORS["accent"],
            hover_color=theme.COLORS["accent_hover"],
            text_color="#FFFFFF",
            width=120,
            height=40,
            corner_radius=10,
            font=theme.FONT_BODY,
        )
        self.next_btn.grid(
            row=0, column=1, sticky="e", padx=theme.SPACING["xl"], pady=theme.SPACING["md"]
        )

    # ------------------------------------------------------------------
    # Subclass hooks
    # ------------------------------------------------------------------

    def _build_body(self, body: ctk.CTkFrame) -> None:
        """Subclasses fill the body frame here."""
        raise NotImplementedError

    def validate(self) -> bool:
        """Return False to block navigation. Subclasses may override."""
        return True

    def on_show(self) -> None:
        """Hook called when the step becomes visible."""

    def on_hide(self) -> None:
        """Hook called when the step is hidden."""

    def _on_next(self) -> None:
        if self.validate():
            self.controller.go_next()

    # ------------------------------------------------------------------
    # Helpers for subclasses
    # ------------------------------------------------------------------

    def _next_free_row(self, body: ctk.CTkFrame) -> int:
        return next_free_row(body)

    def show_error(self, body: ctk.CTkFrame, message: str) -> None:
        """Render an inline error banner inside the body."""
        ctk.CTkLabel(
            body,
            text=message,
            font=theme.FONT_SMALL,
            text_color=theme.COLORS["danger"],
            wraplength=theme.CONTENT_WIDTH - theme.SPACING["xxl"],
            justify="left",
        ).grid(row=next_free_row(body), column=0, sticky="ew", pady=(theme.SPACING["sm"], 0))


def next_free_row(body: ctk.CTkFrame) -> int:
    """Return the next unused grid row in a frame."""
    row = 0
    while True:
        if not any(body.grid_slaves(row=row)):
            return row
        row += 1


class FormField:
    """Labeled input field with inline error message.

    Renders label + entry + error onto a body frame using ``grid`` rows.
    """

    def __init__(
        self,
        body: ctk.CTkFrame,
        label: str,
        show: str = "",
        required_hint: str = "",
    ):
        self.body = body

        self.label_label = ctk.CTkLabel(
            body,
            text=label,
            font=theme.FONT_BODY,
            text_color=theme.COLORS["fg"],
            anchor="w",
        )
        self.label_label.grid(
            row=next_free_row(body), column=0, sticky="w", pady=(theme.SPACING["md"], 0)
        )

        self.entry = ctk.CTkEntry(
            body,
            width=theme.CONTENT_WIDTH - theme.SPACING["xxl"],
            height=38,
            fg_color=theme.COLORS["input_bg"],
            border_color=theme.COLORS["border"],
            text_color=theme.COLORS["fg"],
            font=theme.FONT_BODY,
            corner_radius=8,
            show=show,
        )
        self.entry.grid(
            row=next_free_row(body), column=0, sticky="ew", pady=(theme.SPACING["sm"], 0)
        )

        self.error_label = ctk.CTkLabel(
            body,
            text=required_hint,
            font=theme.FONT_TINY,
            text_color=theme.COLORS["muted"],
            anchor="w",
        )
        self.error_label.grid(row=next_free_row(body), column=0, sticky="w")

    def value(self) -> str:
        return self.entry.get().strip()

    def set_error(self, message: str, *, danger: bool = False) -> None:
        self.error_label.configure(
            text=message,
            text_color=theme.COLORS["danger"] if danger else theme.COLORS["muted"],
        )

    def clear_error(self) -> None:
        self.set_error("")

    def focus(self) -> None:
        self.entry.focus_set()
