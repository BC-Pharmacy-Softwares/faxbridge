import customtkinter as ctk
from tkinter import filedialog, messagebox
from pathlib import Path
from typing import Optional


class OutboundTab(ctk.CTkFrame):
    def __init__(self, master, config, sender):
        super().__init__(master, fg_color="transparent")
        self.config = config
        self.sender = sender
        self._attachment: Optional[str] = None
        self._build()

    # ── Layout ──────────────────────────────────────────────────────────────

    def _build(self) -> None:
        self.columnconfigure(0, weight=1)
        self.columnconfigure(1, weight=0)
        self.rowconfigure(0, weight=1)

        # ── LEFT: form ───────────────────────────────────────────────────────
        left = ctk.CTkFrame(self, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nsew", padx=(12, 6), pady=12)
        left.columnconfigure(1, weight=1)

        row = 0

        # Section header
        ctk.CTkLabel(
            left, text="RECIPIENT", font=("Segoe UI", 11, "bold"),
            anchor="w",
        ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(0, 8))
        row += 1

        for label, attr, placeholder in [
            ("To (Name)",    "_to_name", "Dr. Smith / Clinic Name"),
            ("Fax Number",   "_fax_num", "780-555-1234"),
            ("RE / Subject", "_re",      "Prescription renewal request"),
        ]:
            ctk.CTkLabel(
                left, text=label, width=110, anchor="w",
                font=("Segoe UI", 12),
            ).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=5)
            entry = ctk.CTkEntry(left, placeholder_text=placeholder, height=34)
            entry.grid(row=row, column=1, sticky="ew", pady=5)
            setattr(self, attr, entry)
            row += 1

        ctk.CTkLabel(
            left, text="Message", width=110, anchor="w",
            font=("Segoe UI", 12),
        ).grid(row=row, column=0, sticky="nw", padx=(0, 8), pady=(8, 0))
        self._notes = ctk.CTkTextbox(left, height=180, font=("Segoe UI", 12))
        self._notes.grid(row=row, column=1, sticky="nsew", pady=(8, 0))
        left.rowconfigure(row, weight=1)

        # ── RIGHT: options panel ─────────────────────────────────────────────
        right = ctk.CTkFrame(self, corner_radius=10, width=240,
                             fg_color=("gray92", "gray17"))
        right.grid(row=0, column=1, sticky="ns", padx=(6, 12), pady=12)
        right.pack_propagate(False)
        right.grid_propagate(False)

        def _section(text):
            ctk.CTkLabel(
                right, text=text, font=("Segoe UI", 11, "bold"), anchor="w",
            ).pack(anchor="w", padx=14, pady=(14, 6))

        def _divider():
            ctk.CTkFrame(right, height=1, fg_color=("gray80", "gray30")).pack(
                fill="x", padx=14, pady=6)

        _section("OPTIONS")

        self._cover_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            right, text="Include Cover Page",
            variable=self._cover_var,
        ).pack(anchor="w", padx=14, pady=(0, 10))

        _divider()
        ctk.CTkLabel(
            right, text="Attach Document",
            font=("Segoe UI", 11, "bold"), anchor="w",
        ).pack(anchor="w", padx=14, pady=(6, 4))

        self._attach_lbl = ctk.CTkLabel(
            right, text="No file selected",
            text_color="gray", wraplength=200, anchor="w",
            font=("Segoe UI", 11),
        )
        self._attach_lbl.pack(anchor="w", padx=14, pady=(0, 6))

        btn_row = ctk.CTkFrame(right, fg_color="transparent")
        btn_row.pack(fill="x", padx=14, pady=(0, 10))
        ctk.CTkButton(
            btn_row, text="Browse…", width=100, height=30,
            command=self._browse,
        ).pack(side="left", padx=(0, 6))
        ctk.CTkButton(
            btn_row, text="Clear", width=60, height=30,
            fg_color="transparent", border_width=1,
            command=self._clear_attachment,
        ).pack(side="left")

        _divider()
        ctk.CTkLabel(
            right, text="Recent Sends",
            font=("Segoe UI", 10), text_color="gray", anchor="w",
        ).pack(anchor="w", padx=14, pady=(4, 4))
        self._send_log = ctk.CTkScrollableFrame(right, height=140)
        self._send_log.pack(fill="x", padx=10, pady=(0, 10))

        # Send button
        self._send_btn = ctk.CTkButton(
            right, text="Send Fax", height=44,
            font=("Segoe UI", 14, "bold"),
            fg_color="#FFB000", hover_color="#E6A000",
            text_color="#1E1625",
            command=self._send,
        )
        self._send_btn.pack(fill="x", padx=10, pady=(4, 14))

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
        to_fax  = self._fax_num.get().strip()
        re      = self._re.get().strip()
        notes   = self._notes.get("1.0", "end").strip()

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
            icon  = "✓" if success else "✗"
            ctk.CTkLabel(
                self._send_log,
                text=f"{icon} {to_name or to_fax}: {msg}",
                text_color=color, anchor="w", wraplength=200,
                font=("Segoe UI", 10),
            ).pack(anchor="w", pady=1)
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
        self._fax_num.focus_set()
