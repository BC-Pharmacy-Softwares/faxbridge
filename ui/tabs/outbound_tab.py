import customtkinter as ctk
from tkinter import filedialog, messagebox
from pathlib import Path
from typing import Callable, Optional
import db.winrx as winrx_db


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
        fax_row = ctk.CTkFrame(left, fg_color="transparent")
        fax_row.pack(fill="x", pady=(2, 10))
        self._fax_num = ctk.CTkEntry(fax_row, placeholder_text="780-555-1234")
        self._fax_num.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ctk.CTkButton(
            fax_row, text="Lookup", width=85,
            command=self._open_lookup,
        ).pack(side="right")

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

    def _open_lookup(self) -> None:
        LookupDialog(self, self.config, self._on_doctor_selected)

    def _on_doctor_selected(self, name: str, fax: str) -> None:
        self._to_name.delete(0, "end")
        self._to_name.insert(0, name)
        self._fax_num.delete(0, "end")
        self._fax_num.insert(0, fax)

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


# ── Doctor lookup dialog ─────────────────────────────────────────────────────

class LookupDialog(ctk.CTkToplevel):
    def __init__(self, parent, config, callback: Callable[[str, str], None]):
        super().__init__(parent)
        self.title("Doctor Lookup")
        self.geometry("500x420")
        self.grab_set()
        self.config = config
        self.callback = callback
        self._build()
        self._search_entry.focus_set()

    def _build(self) -> None:
        ctk.CTkLabel(self, text="Search by name:", anchor="w").pack(
            padx=16, pady=(16, 4), anchor="w")

        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(0, 10))

        self._search_entry = ctk.CTkEntry(
            row, placeholder_text="Enter doctor name…")
        self._search_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self._search_entry.bind("<Return>", lambda _e: self._search())

        ctk.CTkButton(row, text="Search", width=85,
                       command=self._search).pack(side="right")

        self._results = ctk.CTkScrollableFrame(self, height=300)
        self._results.pack(fill="both", expand=True, padx=16, pady=(0, 16))

    def _search(self) -> None:
        query = self._search_entry.get().strip()
        if not query:
            return

        for w in self._results.winfo_children():
            w.destroy()

        doctors = winrx_db.search_doctors(
            self.config.db_server, self.config.db_name, query)

        if not doctors:
            ctk.CTkLabel(self._results, text="No results found.").pack(pady=20)
            return

        for doc in doctors:
            row = ctk.CTkFrame(self._results, fg_color="transparent")
            row.pack(fill="x", pady=3)
            ctk.CTkLabel(row, text=doc["name"], width=210, anchor="w").pack(
                side="left")
            ctk.CTkLabel(row, text=doc["fax"], width=140, anchor="w",
                          text_color="gray").pack(side="left")
            ctk.CTkButton(
                row, text="Select", width=70,
                command=lambda d=doc: self._select(d),
            ).pack(side="right")

    def _select(self, doc: dict) -> None:
        self.callback(doc["name"], doc["fax"])
        self.destroy()
