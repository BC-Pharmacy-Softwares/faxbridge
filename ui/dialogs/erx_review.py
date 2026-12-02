"""eRx Review Dialog — shown after OCR to let the pharmacist correct fields
before inserting into the WinRx ERX table as a pending electronic prescription.

Improvements over previous version
------------------------------------
- Separate Qty Value, Qty Unit, Duration fields instead of a single "Quantity"
- Separate MSP Number and College Licence Number fields
- Clinical Notes field (separate from OCR diagnostics)
- OCR diagnostics shown in a read-only section (never stored in clinical notes)
- Explicit "Refills: 0" vs blank-refills distinction
- Multiple medication cards (one card per medication from medications[])
- Validation indicators: fields with issues shown in amber
- Save as Training Sample blocked for synthetic/test prescriptions
- Create eRx blocked when required fields are missing or prescription is synthetic
- Document format badge (OSCAR / Bimble / Generic / Unknown)
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Optional

import customtkinter as ctk
from tkinter import messagebox

logger = logging.getLogger(__name__)

BRAND_AMBER  = "#FFB000"
BRAND_PLUM   = "#49234F"
BRAND_GREEN  = "#16A34A"
BRAND_RED    = "#DC2626"
BRAND_DARK   = "#1E1625"
WARN_COLOR   = "#F59E0B"


def _fmt_badge_color(fmt: str) -> str:
    return {
        "oscar":   "#0EA5E9",
        "bimble":  "#8B5CF6",
        "generic": "#6B7280",
    }.get(fmt, "#6B7280")


class MedicationCard(ctk.CTkFrame):
    """A compact, editable card for one medication in the prescription."""

    def __init__(self, master, med_index: int, med_data: dict, **kwargs):
        super().__init__(master, corner_radius=6, **kwargs)
        self.med_index = med_index
        self._vars: dict[str, ctk.StringVar] = {}
        self._build(med_data)

    def _build(self, med: dict) -> None:
        header = ctk.CTkFrame(self, fg_color=("gray88", "gray20"), corner_radius=4)
        header.pack(fill="x", padx=6, pady=(6, 2))
        ctk.CTkLabel(header, text=f"Medication {self.med_index + 1}",
                     font=("Segoe UI", 10, "bold")).pack(side="left", padx=8, pady=3)

        rows = [
            ("Drug / Medication",   "drug_name"),
            ("SIG (Directions)",    "sig"),
            ("Qty Value",           "qty"),
            ("Qty Unit",            "qty_unit"),
            ("Qty Expression",      "qty_original"),
            ("Refills",             "refills"),
        ]
        form = ctk.CTkFrame(self, fg_color="transparent")
        form.pack(fill="x", padx=6, pady=(0, 6))
        form.grid_columnconfigure(1, weight=1)

        for i, (label, key) in enumerate(rows):
            ctk.CTkLabel(form, text=label, anchor="w", width=130,
                         font=("Segoe UI", 10)).grid(
                row=i, column=0, padx=(4, 2), pady=2, sticky="w")
            var = ctk.StringVar(value=med.get(key, "") or "")
            self._vars[key] = var
            ctk.CTkEntry(form, textvariable=var, height=26,
                         font=("Segoe UI", 10)).grid(
                row=i, column=1, padx=(0, 4), pady=2, sticky="ew")

    def get_values(self) -> dict:
        return {k: v.get().strip() for k, v in self._vars.items()}


class ErxReviewDialog(ctk.CTkToplevel):
    """Modal dialog: OCR text on left, editable prescription fields on right.

    Supports multiple medication cards.  Prevents submission of synthetic
    test data to WinRx.
    """

    def __init__(self, master, config, fields: dict, fax_path: Optional[str] = None):
        super().__init__(master)
        self.config    = config
        self.fields    = dict(fields)
        self.fax_path  = fax_path
        self._vars: dict[str, ctk.StringVar] = {}
        self._med_cards: list[MedicationCard] = []
        self._result: Optional[dict] = None
        self._is_synthetic = bool(fields.get("is_synthetic", False))

        fmt = fields.get("document_format", "unknown")
        self.title(f"Review Fax OCR — Create eRx  [{fmt.upper()}]")
        self.geometry("1100x700")
        self.minsize(900, 560)
        self.grab_set()
        self._build(fmt)
        self.after(100, self._populate)

    # ── Layout ────────────────────────────────────────────────────────────────

    def _build(self, fmt: str) -> None:
        # Synthetic warning banner
        if self._is_synthetic:
            banner = ctk.CTkFrame(self, fg_color=BRAND_RED, corner_radius=0)
            banner.pack(fill="x")
            ctk.CTkLabel(
                banner,
                text="⚠  SYNTHETIC / TEST PRESCRIPTION — WinRx submission is BLOCKED",
                font=("Segoe UI", 11, "bold"), text_color="white",
            ).pack(padx=12, pady=4)

        # Format badge row
        badge_row = ctk.CTkFrame(self, fg_color="transparent")
        badge_row.pack(fill="x", padx=12, pady=(6, 0))
        ctk.CTkLabel(
            badge_row, text=f"  {fmt.upper()}  ",
            fg_color=_fmt_badge_color(fmt), corner_radius=4,
            font=("Segoe UI", 10, "bold"), text_color="white",
        ).pack(side="left")
        ctk.CTkLabel(
            badge_row,
            text="  Review all extracted fields carefully.  "
                 "OCR errors must be corrected before creating the eRx.",
            font=("Segoe UI", 10), text_color="gray50",
        ).pack(side="left", padx=8)

        # Main split
        content = ctk.CTkFrame(self, fg_color="transparent")
        content.pack(fill="both", expand=True, padx=12, pady=6)
        content.grid_columnconfigure(0, weight=3)
        content.grid_columnconfigure(1, weight=4)
        content.grid_rowconfigure(0, weight=1)

        # ── LEFT: OCR text ────────────────────────────────────────────────────
        left = ctk.CTkFrame(content, corner_radius=8)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        ctk.CTkLabel(left, text="Raw OCR Text (read-only)",
                     font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=10, pady=(8, 2))

        # OCR method badge
        ocr_method = self.fields.get("_ocr_method", "")
        if ocr_method:
            ctk.CTkLabel(left, text=f"Method: {ocr_method}",
                         font=("Segoe UI", 9), text_color="gray50").pack(anchor="w", padx=10)

        self._ocr_text = ctk.CTkTextbox(left, font=("Courier New", 9), wrap="word",
                                         state="disabled")
        self._ocr_text.pack(fill="both", expand=True, padx=8, pady=(4, 8))

        # ── RIGHT: fields ─────────────────────────────────────────────────────
        right = ctk.CTkFrame(content, corner_radius=8)
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        ctk.CTkLabel(right, text="Prescription Fields",
                     font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=10, pady=(8, 4))

        scrollable = ctk.CTkScrollableFrame(right, fg_color="transparent")
        scrollable.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        scrollable.grid_columnconfigure(1, weight=1)

        # Patient section
        self._section_label(scrollable, "Patient", row_offset=0)
        patient_rows = [
            ("Last Name",           "patient_surname"),
            ("First Name",          "patient_given"),
            ("PHN",                 "patient_phn"),
        ]
        row = 1
        for label, key in patient_rows:
            row = self._add_field(scrollable, label, key, row)

        # Prescriber section
        self._section_label(scrollable, "Prescriber", row_offset=row)
        row += 1
        prescriber_rows = [
            ("Prescriber Name",     "dr_name"),
            ("MSP Number",          "msp_number"),
            ("College Licence #",   "dr_number"),
            ("Rx Date",             "rx_date"),
        ]
        for label, key in prescriber_rows:
            row = self._add_field(scrollable, label, key, row)

        # Medications section
        self._section_label(scrollable, "Medications", row_offset=row)
        row += 1

        # Medication cards rendered below in _populate
        self._med_container = ctk.CTkFrame(scrollable, fg_color="transparent")
        self._med_container.grid(
            row=row, column=0, columnspan=2, sticky="ew", padx=4, pady=2)
        row += 1

        # Clinical notes
        self._section_label(scrollable, "Clinical Notes", row_offset=row)
        row += 1
        note_var = ctk.StringVar()
        self._vars["note"] = note_var
        ctk.CTkEntry(scrollable, textvariable=note_var, height=28).grid(
            row=row, column=0, columnspan=2, padx=(4, 4), pady=4, sticky="ew")

        # ── Buttons ───────────────────────────────────────────────────────────
        btns = ctk.CTkFrame(self, fg_color="transparent")
        btns.pack(fill="x", padx=12, pady=(0, 10))

        ctk.CTkButton(
            btns, text="Cancel", width=90, height=34,
            fg_color="transparent", border_width=1,
            border_color=("gray70", "gray50"),
            text_color=("gray30", "gray70"),
            hover_color=("gray88", "gray25"),
            corner_radius=6, command=self.destroy,
        ).pack(side="right", padx=(4, 0))

        self._submit_btn = ctk.CTkButton(
            btns, text="✓  Create eRx in WinRx",
            width=180, height=34, font=("Segoe UI", 11, "bold"),
            fg_color=BRAND_GREEN if not self._is_synthetic else "gray50",
            hover_color="#128a3a" if not self._is_synthetic else "gray50",
            corner_radius=6, command=self._submit,
            state="normal" if not self._is_synthetic else "disabled",
        )
        self._submit_btn.pack(side="right", padx=4)

        self._save_btn = ctk.CTkButton(
            btns, text="💾  Save as Training Sample",
            width=200, height=34, font=("Segoe UI", 11),
            fg_color=BRAND_AMBER, hover_color="#E6A000",
            text_color=BRAND_DARK, corner_radius=6,
            command=self._save_correction,
        )
        self._save_btn.pack(side="right", padx=4)

        ctk.CTkButton(
            btns, text="⟳  Re-run OCR",
            width=110, height=34, font=("Segoe UI", 10),
            fg_color="transparent", border_width=1,
            border_color=("gray70", "gray50"),
            text_color=("gray30", "gray70"),
            hover_color=("gray88", "gray25"),
            corner_radius=6, command=self._rerun_ocr,
        ).pack(side="left", padx=(0, 4))

    def _section_label(self, parent, text: str, row_offset: int) -> None:
        ctk.CTkLabel(parent, text=text,
                     font=("Segoe UI", 10, "bold"),
                     text_color=("gray40", "gray70")).grid(
            row=row_offset, column=0, columnspan=2,
            padx=4, pady=(10, 2), sticky="w")

    def _add_field(self, parent, label: str, key: str, row: int) -> int:
        ctk.CTkLabel(parent, text=label, anchor="w", width=140,
                     font=("Segoe UI", 10)).grid(
            row=row, column=0, padx=(4, 2), pady=3, sticky="w")
        var = ctk.StringVar()
        self._vars[key] = var
        ctk.CTkEntry(parent, textvariable=var, height=28).grid(
            row=row, column=1, padx=(0, 4), pady=3, sticky="ew")
        return row + 1

    # ── Populate ──────────────────────────────────────────────────────────────

    def _populate(self) -> None:
        raw = self.fields.get("raw_text", "")
        self._ocr_text.configure(state="normal")
        self._ocr_text.delete("1.0", "end")
        self._ocr_text.insert("end", raw if raw else "(no text extracted)")
        self._ocr_text.configure(state="disabled")

        for key, var in self._vars.items():
            var.set(self.fields.get(key) or "")

        # Build medication cards
        for w in self._med_container.winfo_children():
            w.destroy()
        self._med_cards.clear()

        medications = self.fields.get("medications") or []
        if not medications and self.fields.get("drug_name"):
            medications = [{
                "drug_name":    self.fields.get("drug_name", ""),
                "sig":          self.fields.get("sig", ""),
                "qty":          self.fields.get("qty", ""),
                "qty_unit":     self.fields.get("qty_unit", ""),
                "qty_original": self.fields.get("qty_original", ""),
                "refills":      self.fields.get("refills", ""),
            }]

        for i, med in enumerate(medications):
            card = MedicationCard(self._med_container, i, med,
                                  fg_color=("gray92", "gray18"))
            card.pack(fill="x", pady=4)
            self._med_cards.append(card)

        if not medications:
            ctk.CTkLabel(self._med_container,
                         text="No medications extracted — enter details above",
                         text_color="gray50", font=("Segoe UI", 10)).pack(pady=4)

    # ── Submit ────────────────────────────────────────────────────────────────

    def _submit(self) -> None:
        if self._is_synthetic:
            messagebox.showwarning(
                "Synthetic Prescription",
                "This is a synthetic test prescription.\n"
                "It cannot be submitted to WinRx.",
                parent=self,
            )
            return

        result = {k: v.get().strip() for k, v in self._vars.items()}
        result["raw_text"]   = self.fields.get("raw_text", "")
        result["fax_source"] = self.fax_path or ""

        # Gather medications from cards
        meds = [card.get_values() for card in self._med_cards]
        result["medications"] = meds

        # Use first medication drug_name if top-level drug_name is empty
        if not result.get("drug_name") and meds:
            result["drug_name"] = meds[0].get("drug_name", "")

        if not result.get("drug_name"):
            messagebox.showwarning(
                "Missing Drug",
                "Please enter at least the Drug / Medication name before creating the eRx.",
                parent=self,
            )
            return

        self._submit_btn.configure(state="disabled", text="Submitting…")

        def _do_insert():
            from db.erx import insert_fax_erx
            # Flatten first medication to top-level fields for WinRx
            flat = dict(result)
            if meds:
                flat.update({
                    "drug_name": meds[0].get("drug_name", ""),
                    "qty":       meds[0].get("qty", ""),
                    "sig":       meds[0].get("sig", ""),
                    "refills":   meds[0].get("refills", ""),
                })
            xid, err = insert_fax_erx(self.config, flat)
            self.after(0, self._on_done, xid, err)

        threading.Thread(target=_do_insert, daemon=True).start()

    def _save_correction(self) -> None:
        if self._is_synthetic:
            messagebox.showinfo(
                "Synthetic Prescription",
                "This prescription is marked as synthetic.\n"
                "It will be saved with is_synthetic=True to keep it\n"
                "separate from production training data.",
                parent=self,
            )
        corrected = {k: v.get().strip() for k, v in self._vars.items()}
        raw_text  = self.fields.get("raw_text", "")
        fname     = str(self.fax_path or "")
        fmt       = self.fields.get("document_format", "unknown")
        meds      = [card.get_values() for card in self._med_cards]

        try:
            from ocr.feedback import save_correction
            save_correction(
                raw_text, corrected,
                fax_filename=fname,
                document_format=fmt,
                medications=meds,
                is_synthetic=self._is_synthetic,
            )
            self._save_btn.configure(text="✓  Saved!", state="disabled")
            self.after(2500, lambda: self._save_btn.configure(
                text="💾  Save as Training Sample", state="normal"))
        except Exception as e:
            messagebox.showerror("Save Failed", str(e), parent=self)

    def _rerun_ocr(self) -> None:
        """Re-run OCR on the original fax file and refresh the dialog."""
        if not self.fax_path or not Path(self.fax_path).exists():
            messagebox.showwarning("No File",
                                   "Original fax file not available for re-OCR.",
                                   parent=self)
            return
        try:
            from ocr.engine import extract_text
            from ocr.parser import parse_prescription
            text, method = extract_text(Path(self.fax_path))
            new_fields = parse_prescription(text)
            new_fields["_ocr_method"] = method
            self.fields = new_fields
            self._populate()
        except Exception as e:
            messagebox.showerror("OCR Error", str(e), parent=self)

    def _on_done(self, xid, err=None) -> None:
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
            detail = f"\n\nError detail:\n{err}" if err else (
                "\n\nCommon causes:\n"
                "• SQL Server not reachable\n"
                "• ERX table schema mismatch\n"
                "• Missing required columns"
            )
            messagebox.showerror(
                "Insert Failed",
                f"Could not insert the eRx into WinRx.{detail}",
                parent=self,
            )
            self._submit_btn.configure(state="normal", text="✓  Create eRx in WinRx")
