"""Pre-send confirmation dialog for WinRx outgoing fax jobs."""
import customtkinter as ctk
from typing import Optional

BRAND_AMBER = "#FFB000"
BRAND_DARK  = "#1E1625"
BRAND_PLUM  = "#49234F"
BRAND_RED   = "#DC2626"
BRAND_GREEN = "#16A34A"


class ConfirmFaxDialog(ctk.CTkToplevel):
    """Modal dialog shown before sending a WinRx fax job.

    Displays job details with the fax number pre-filled (from the XML).
    The user can edit the number if needed, then click Send Fax or Cancel.

    Result is available via ``dialog.result`` after ``wait_window(dialog)``:
      - ``str``  — confirmed fax number (send)
      - ``None`` — cancelled (skip job)
    """

    def __init__(self, master, job):
        super().__init__(master)
        self.result: Optional[str] = None
        self._job = job

        self.title("Confirm Outgoing Fax")
        self.geometry("500x400")
        self.resizable(False, False)
        self.grab_set()
        self.focus_force()

        # Centre on screen
        self.update_idletasks()
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        self.geometry(f"500x400+{(sw - 500) // 2}+{(sh - 400) // 2}")

        self._build()
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Return>", lambda _: self._confirm())
        self.bind("<Escape>", lambda _: self._cancel())

    # ── Layout ────────────────────────────────────────────────────────────────

    def _build(self) -> None:
        job = self._job

        # Header strip
        hdr = ctk.CTkFrame(self, height=56, corner_radius=0, fg_color=BRAND_DARK)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        ctk.CTkLabel(hdr, text="PharmAid", font=("Segoe UI", 14, "bold"),
                     text_color="white").pack(side="left", padx=(16, 6), pady=16)
        ctk.CTkFrame(hdr, width=1, fg_color="#444060").pack(
            side="left", fill="y", pady=14)
        ctk.CTkLabel(hdr, text="Confirm Outgoing Fax", font=("Segoe UI", 13),
                     text_color=BRAND_AMBER).pack(side="left", padx=12, pady=16)

        # Job details card
        card = ctk.CTkFrame(self, corner_radius=10,
                            fg_color=("white", "gray17"),
                            border_width=1, border_color=("gray80", "gray30"))
        card.pack(fill="x", padx=16, pady=(14, 6))

        for label, value in [
            ("Job",     job.xml_path.name),
            ("To",      job.name or "—"),
            ("Subject", job.subject or "—"),
        ]:
            row = ctk.CTkFrame(card, fg_color="transparent")
            row.pack(fill="x", padx=14, pady=(5, 0))
            ctk.CTkLabel(row, text=label + ":", width=68, anchor="w",
                         font=("Segoe UI", 11), text_color="gray50").pack(side="left")
            ctk.CTkLabel(row, text=_trunc(value, 52), anchor="w",
                         font=("Segoe UI", 11)).pack(side="left", padx=4)
        ctk.CTkFrame(card, height=8, fg_color="transparent").pack()  # spacer

        # Fax number section
        num_frame = ctk.CTkFrame(self, fg_color="transparent")
        num_frame.pack(fill="x", padx=16, pady=(6, 0))

        ctk.CTkLabel(num_frame, text="Fax Number",
                     font=("Segoe UI", 12, "bold"), anchor="w").pack(anchor="w")

        entry_row = ctk.CTkFrame(num_frame, fg_color="transparent")
        entry_row.pack(fill="x", pady=(4, 0))

        self._num_entry = ctk.CTkEntry(
            entry_row, height=46,
            font=("Segoe UI", 18, "bold"),
            placeholder_text="e.g. 604-345-4123",
            corner_radius=8,
        )
        self._num_entry.pack(fill="x")

        if job.fax_num:
            self._num_entry.insert(0, job.fax_num)
            self._num_entry.select_range(0, "end")
        self._num_entry.focus()

        self._error_lbl = ctk.CTkLabel(
            num_frame, text="", text_color=BRAND_RED,
            font=("Segoe UI", 11), anchor="w")
        self._error_lbl.pack(anchor="w", pady=(2, 0))

        # Note about what happens next
        ctk.CTkLabel(
            self,
            text="FaxBridge will print the document and attempt to auto-fill "
                 "the number in the fax dialog. You may need to click Start.",
            font=("Segoe UI", 10), text_color="gray50",
            wraplength=460, justify="left",
        ).pack(anchor="w", padx=16, pady=(2, 10))

        # Buttons
        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(fill="x", padx=16, pady=(0, 16))

        ctk.CTkButton(
            btn_row, text="Cancel",
            width=120, height=42,
            font=("Segoe UI", 12),
            fg_color="transparent", border_width=1,
            border_color=("gray70", "gray50"),
            text_color=("gray30", "gray70"),
            hover_color=("gray88", "gray25"),
            corner_radius=8,
            command=self._cancel,
        ).pack(side="left")

        ctk.CTkButton(
            btn_row, text="Send Fax  →",
            width=180, height=42,
            font=("Segoe UI", 13, "bold"),
            fg_color=BRAND_AMBER, hover_color="#E6A000",
            text_color=BRAND_DARK,
            corner_radius=8,
            command=self._confirm,
        ).pack(side="right")

    # ── Actions ───────────────────────────────────────────────────────────────

    def _confirm(self) -> None:
        num = self._num_entry.get().strip()
        digits = "".join(c for c in num if c.isdigit())
        if len(digits) < 7:
            self._error_lbl.configure(
                text="Enter a valid fax number (at least 7 digits)")
            self._num_entry.focus()
            return
        self.result = num
        self.grab_release()
        self.destroy()

    def _cancel(self) -> None:
        self.result = None
        self.grab_release()
        self.destroy()


def _trunc(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n - 1] + "…"
