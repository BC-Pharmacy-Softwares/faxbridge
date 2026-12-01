"""eRx Review Dialog — shown after OCR to let the pharmacist correct fields
before inserting into the WinRx ERX table as a pending electronic prescription.
"""
import logging
import threading
from pathlib import Path
from typing import Optional

import customtkinter as ctk
from tkinter import messagebox

logger = logging.getLogger(__name__)

BRAND_AMBER = "#FFB000"
BRAND_PLUM  = "#49234F"
BRAND_GREEN = "#16A34A"
BRAND_DARK  = "#1E1625"


class ErxReviewDialog(ctk.CTkToplevel):
    """Modal dialog: OCR text on the left, editable prescription fields on the right."""

    def __init__(self, master, config, fields: dict, fax_path: Optional[str] = None):
        super().__init__(master)
        self.config    = config
        self.fields    = dict(fields)  # copy so we can mutate
        self.fax_path  = fax_path
        self._vars: dict[str, ctk.StringVar] = {}
        self._result: Optional[dict] = None  # set on successful submit

        self.title("Review Fax OCR — Create eRx")
        self.geometry("900x640")
        self.minsize(760, 500)
        self.grab_set()
        self._build()
        self.after(100, self._populate_vars)

    # ── Layout ────────────────────────────────────────────────────────────────

    def _build(self) -> None:
        # Main horizontal split
        content = ctk.CTkFrame(self, fg_color="transparent")
        content.pack(fill="both", expand=True, padx=12, pady=10)
        content.grid_columnconfigure(0, weight=1)
        content.grid_columnconfigure(1, weight=1)
        content.grid_rowconfigure(0, weight=1)

        # ── LEFT: raw OCR text ────────────────────────────────────────────────
        left = ctk.CTkFrame(content, corner_radius=8)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        ctk.CTkLabel(left, text="OCR Text (read-only)",
                     font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=10, pady=(8, 4))
        self._ocr_text = ctk.CTkTextbox(left, font=("Courier New", 10), wrap="word",
                                         state="disabled")
        self._ocr_text.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        # ── RIGHT: editable fields ────────────────────────────────────────────
        right = ctk.CTkFrame(content, corner_radius=8)
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        ctk.CTkLabel(right, text="Prescription Fields",
                     font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=10, pady=(8, 4))

        form = ctk.CTkScrollableFrame(right, fg_color="transparent")
        form.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        form.grid_columnconfigure(1, weight=1)

        rows = [
            ("Patient Last Name",  "patient_surname"),
            ("Patient First Name", "patient_given"),
            ("Patient PHN",        "patient_phn"),
            ("Drug / Medication",  "drug_name"),
            ("Quantity",           "qty"),
            ("Directions (Sig)",   "sig"),
            ("Refills",            "refills"),
            ("Prescriber Name",    "dr_name"),
            ("Prescriber # / Lic", "dr_number"),
            ("Rx Date",            "rx_date"),
            ("Notes",              "note"),
        ]

        for i, (label, key) in enumerate(rows):
            ctk.CTkLabel(form, text=label, anchor="w", width=160,
                         font=("Segoe UI", 11)).grid(
                row=i, column=0, padx=(8, 4), pady=5, sticky="w")
            var = ctk.StringVar()
            self._vars[key] = var
            ctk.CTkEntry(form, textvariable=var).grid(
                row=i, column=1, padx=(0, 8), pady=5, sticky="ew")

        # ── Bottom buttons ────────────────────────────────────────────────────
        btns = ctk.CTkFrame(self, fg_color="transparent")
        btns.pack(fill="x", padx=12, pady=(0, 10))

        ctk.CTkLabel(
            btns,
            text="⚠  Review all fields carefully before creating the eRx.  "
                 "XSOURCE will be set to 'FAX'.",
            font=("Segoe UI", 10), text_color="gray50",
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            btns, text="Cancel", width=90, height=34,
            fg_color="transparent", border_width=1,
            border_color=("gray70", "gray50"),
            text_color=("gray30", "gray70"),
            hover_color=("gray88", "gray25"),
            corner_radius=6, command=self.destroy,
        ).pack(side="right", padx=(4, 0))

        ctk.CTkButton(
            btns, text="✓  Create eRx in WinRx",
            width=180, height=34, font=("Segoe UI", 11, "bold"),
            fg_color=BRAND_GREEN, hover_color="#128a3a",
            corner_radius=6, command=self._submit,
        ).pack(side="right", padx=4)

        ctk.CTkButton(
            btns, text="💾  Save Correction",
            width=150, height=34, font=("Segoe UI", 11),
            fg_color=BRAND_PLUM, hover_color="#6a2f5c",
            corner_radius=6, command=self._save_correction,
        ).pack(side="right", padx=4)

    def _populate_vars(self) -> None:
        """Fill the form and OCR text box with parsed data."""
        raw = self.fields.get("raw_text", "")
        self._ocr_text.configure(state="normal")
        self._ocr_text.delete("1.0", "end")
        self._ocr_text.insert("end", raw if raw else "(no text extracted)")
        self._ocr_text.configure(state="disabled")

        for key, var in self._vars.items():
            var.set(self.fields.get(key) or "")

    # ── Submit ────────────────────────────────────────────────────────────────

    def _submit(self) -> None:
        # Collect current values
        result = {k: v.get().strip() for k, v in self._vars.items()}
        result["raw_text"]   = self.fields.get("raw_text", "")
        result["fax_source"] = self.fax_path or ""

        if not result.get("drug_name"):
            messagebox.showwarning(
                "Missing Drug",
                "Please enter at least the Drug / Medication name before creating the eRx.",
                parent=self,
            )
            return

        def _do_insert():
            from db.erx import insert_fax_erx
            xid = insert_fax_erx(self.config, result)
            self.after(0, self._on_done, xid)

        threading.Thread(target=_do_insert, daemon=True).start()

    def _save_correction(self) -> None:
        """Save the pharmacist's edited fields as a few-shot training example."""
        corrected = {k: v.get().strip() for k, v in self._vars.items()}
        ocr_text  = self.fields.get("raw_text", "")
        if not ocr_text:
            messagebox.showwarning(
                "No OCR Text",
                "No OCR text is available for this fax — cannot save a correction.",
                parent=self,
            )
            return
        try:
            from ocr.feedback import save_correction, example_count
            save_correction(
                ocr_text=ocr_text,
                original_fields=self.fields,
                corrected_fields=corrected,
            )
            count = example_count()
            messagebox.showinfo(
                "Correction Saved",
                f"Your corrections have been saved as a training example.\n\n"
                f"The AI prescription parser now has {count} correction(s) saved.\n"
                f"Future faxes will use these to improve extraction accuracy.",
                parent=self,
            )
        except Exception as e:
            logger.error("Could not save correction: %s", e)
            messagebox.showerror(
                "Save Failed",
                f"Could not save the correction:\n{e}",
                parent=self,
            )

    def _on_done(self, xid) -> None:
        if xid is not None:
            messagebox.showinfo(
                "eRx Created",
                f"Electronic prescription created in WinRx (ID: {xid}).\n\n"
                "It will appear in the eRx inbox as a pending prescription\n"
                "with source 'FAX' for the pharmacist to process.",
                parent=self,
            )
            self._result = {"xid": xid}
            self.destroy()
        else:
            messagebox.showerror(
                "Insert Failed",
                "Could not insert the eRx into WinRx.\n"
                "Check the log file for details.\n\n"
                "Common causes:\n"
                "• SQL Server not reachable\n"
                "• ERX table schema mismatch\n"
                "• Missing required columns",
                parent=self,
            )
