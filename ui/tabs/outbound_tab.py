import customtkinter as ctk
from tkinter import filedialog, messagebox
from pathlib import Path
from typing import Callable, Optional


class OutboundTab(ctk.CTkFrame):
    def __init__(self, master, config, sender):
        super().__init__(master, fg_color="transparent")
        self.config = config
        self.sender = sender
        self._attachment: Optional[str] = None
        self._build()

    # ── Layout ──────────────────────────────────────────────────────────────

    def _build(self) -> None:
        left = ctk.CTkFrame(self, fg_color="transparent")
        left.pack(side="left", fill="both", expand=True, padx=(10, 5), pady=10)

        right = ctk.CTkFrame(self, corner_radius=10, width=240)
        right.pack(side="right", fill="y", padx=(5, 10), pady=10)
        right.pack_propagate(False)

        # ── LEFT: recipient details ──────────────────────────────────────────
        ctk.CTkLabel(left, text="RECIPIENT", font=("", 11, "bold")).pack(
            anchor="w", pady=(0, 6))

        ctk.CTkLabel(left, text="To (Name)", anchor="w").pack(anchor="w")
        self._to_name = ctk.CTkEntry(left, placeholder_text="Dr. Smith")
        self._to_name.pack(fill="x", pady=(2, 10))

        ctk.CTkLabel(left, text="Fax Number", anchor="w").pack(anchor="w")
        self._fax_num = ctk.CTkEntry(left, placeholder_text="780-555-1234")
        self._fax_num.pack(fill="x", pady=(2, 10))

        ctk.CTkLabel(left, text="RE / Subject", anchor="w").pack(anchor="w")
        self._re = ctk.CTkEntry(left, placeholder_text="Prescription renewal request")
        self._re.pack(fill="x", pady=(2, 10))

        ctk.CTkLabel(left, text="Notes / Message", anchor="w").pack(anchor="w")
        self._notes = ctk.CTkTextbox(left, height=200)
        self._notes.pack(fill="both", expand=True, pady=(2, 0))

        # ── RIGHT: options ───────────────────────────────────────────────────
        pad = {"padx": 14}

        ctk.CTkLabel(right, text="OPTIONS", font=("", 11, "bold")).pack(
            anchor="w", pady=(14, 10), **pad)

        self._cover_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            right, text="Include Cover Page", variable=self._cover_var,
        ).pack(anchor="w", pady=(0, 14), **pad)

        ctk.CTkLabel(right, text="Attach Document", anchor="w").pack(
            anchor="w", **pad)
        self._attach_lbl = ctk.CTkLabel(
            right, text="No file selected",
            text_color="gray", wraplength=200, anchor="w",
        )
        self._attach_lbl.pack(anchor="w", pady=(2, 6), **pad)

        btn_row = ctk.CTkFrame(right, fg_color="transparent")
        btn_row.pack(fill="x", pady=(0, 14), **pad)
        ctk.CTkButton(
            btn_row, text="Browse…", width=90,
            command=self._browse,
        ).pack(side="left", padx=(0, 4))
        ctk.CTkButton(
            btn_row, text="Clear", width=60,
            fg_color="transparent", border_width=1,
            command=self._clear_attachment,
        ).pack(side="left")

        # Recent sends
        ctk.CTkLabel(right, text="Recent Sends", font=("", 10), anchor="w").pack(
            anchor="w", pady=(8, 2), **pad)
        self._send_log = ctk.CTkScrollableFrame(right, height=130)
        self._send_log.pack(fill="x", padx=10)

        # Send button — PharmAid amber gold CTA
        self._send_btn = ctk.CTkButton(
            right, text="Send Fax", height=44,
            font=("", 14, "bold"),
            fg_color="#FFB000", hover_color="#E6A000",
            text_color="#1E1625",
            command=self._send,
        )
        self._send_btn.pack(fill="x", padx=10, pady=(14, 12))

    # ── Callbacks ────────────────────────────────────────────────────────────

    def _browse(self) -> None:
        path = filedialog.askopenfilename(
            title="Select document to attach",
            filetypes=[
                ("Documents", "*.pdf *.tif *.tiff *.png *.jpg *.jpeg"),
                ("All files", "*.*"),
            ],
        )
        if path:
            self._attachment = path
            self._attach_lbl.configure(
                text=Path(path).name, text_color=("gray10", "gray90"))

    def _clear_attachment(self) -> None:
        self._attachment = None
        self._attach_lbl.configure(text="No file selected", text_color="gray")

    def _send(self) -> None:
        to_name = self._to_name.get().strip()
        to_fax = self._fax_num.get().strip()
        re = self._re.get().strip()
        notes = self._notes.get("1.0", "end").strip()

        if not to_fax:
            messagebox.showwarning("Missing Info", "Please enter a fax number.")
            return
        if not self._cover_var.get() and not self._attachment:
            messagebox.showwarning(
                "Nothing to Send",
                "Please enable the cover page or attach a document.",
            )
            return

        self._send_btn.configure(state="disabled", text="Sending…")

        def on_done(success: bool, msg: str) -> None:
            self._send_btn.configure(state="normal", text="Send Fax")
            color = "#22C55E" if success else "#EF4444"
            icon = "✓" if success else "✗"
            label = ctk.CTkLabel(
                self._send_log,
                text=f"{icon} {to_name or to_fax}: {msg}",
                text_color=color, anchor="w", wraplength=200,
            )
            label.pack(anchor="w", pady=1)
            if not success:
                messagebox.showerror("Send Failed", msg)

        self.sender.send(
            to_name=to_name,
            to_fax=to_fax,
            re=re,
            notes=notes,
            attachment=self._attachment,
            include_cover=self._cover_var.get(),
            on_done=lambda ok, msg: self.after(0, on_done, ok, msg),
        )

    def focus_fax_field(self) -> None:
        """Pre-focus the fax number field (called when tray opens Send Fax)."""
        self._fax_num.focus_set()


