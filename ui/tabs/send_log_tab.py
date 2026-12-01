"""Send Log tab — shows WINMAIL_SENDLOG with live SRFax delivery status."""
import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

import customtkinter as ctk
from tkinter import messagebox

logger = logging.getLogger(__name__)

BRAND_AMBER  = "#FFB000"
BRAND_DARK   = "#1E1625"
BRAND_PLUM   = "#49234F"
BRAND_GREEN  = "#16A34A"
BRAND_RED    = "#DC2626"
BRAND_BLUE   = "#2563EB"
BRAND_GRAY   = "#6B7280"
ROW_ALT      = ("gray90", "gray20")


def _trunc(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n - 1] + "…"


def _fmt_date(raw: str) -> str:
    raw = (raw or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%m/%d/%Y %H:%M:%S",
                "%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d  %H:%M")
        except ValueError:
            pass
    return raw[:16] if raw else "—"


# Maps SRFax API status strings to (display_text, colour)
_SRFAX_STATUS: dict[str, tuple[str, str]] = {
    "Sent":          ("Sent ✓",      BRAND_GREEN),
    "Failed":        ("Failed ✕",    BRAND_RED),
    "In Progress":   ("Sending…",    BRAND_AMBER),
    "Queued":        ("Queued",      BRAND_BLUE),
    "Pending":       ("Pending",     BRAND_BLUE),
    "No Answer":     ("No Answer",   BRAND_RED),
    "Busy":          ("Busy",        BRAND_AMBER),
}


class SendLogTab(ctk.CTkFrame):
    """
    Lists rows from WINMAIL_SENDLOG.
    Polls SRFax delivery status for entries that have an SRFaxID.
    Shows a Resend button for entries whose SRFaxID status is failed/no-answer.
    """

    def __init__(self, master, config):
        super().__init__(master, fg_color="transparent")
        self.config = config
        self._rows: list[dict] = []
        self._row_count = 0
        # fax_id → (badge_frame, badge_label) for live status updates
        self._status_widgets: dict[int, tuple[ctk.CTkFrame, ctk.CTkLabel]] = {}
        self._build()
        self.after(300, self.refresh)

    # ── Layout ────────────────────────────────────────────────────────────────

    def _build(self) -> None:
        # Toolbar
        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.pack(fill="x", padx=14, pady=(10, 4))

        ctk.CTkLabel(toolbar, text="Send Log",
                     font=("Segoe UI", 14, "bold")).pack(side="left")

        ctk.CTkButton(
            toolbar, text="⟳  Refresh",
            width=90, height=28, font=("Segoe UI", 11),
            fg_color=BRAND_PLUM, hover_color="#6a2f5c",
            corner_radius=6, command=self.refresh,
        ).pack(side="right", padx=(4, 0))

        ctk.CTkButton(
            toolbar, text="Check Delivery Status",
            width=150, height=28, font=("Segoe UI", 11),
            fg_color="transparent", border_width=1,
            border_color=("gray70", "gray50"),
            text_color=("gray30", "gray70"),
            hover_color=("gray88", "gray25"),
            corner_radius=6, command=self._poll_all_statuses,
        ).pack(side="right", padx=4)

        # Column headers
        hdr = ctk.CTkFrame(self, corner_radius=6,
                            fg_color=(BRAND_DARK, "#2a1e35"), height=32)
        hdr.pack(fill="x", padx=14, pady=(0, 2))
        hdr.pack_propagate(False)
        for text, w in [("Date", 150), ("To (Name)", 170), ("Fax #", 130),
                         ("File", 170), ("SRFax ID", 110), ("Status", 120), ("", 90)]:
            ctk.CTkLabel(hdr, text=text, width=w, anchor="w",
                          font=("Segoe UI", 11, "bold"), text_color="white",
                          ).pack(side="left", padx=10, pady=6)

        # Scrollable log
        self._log = ctk.CTkScrollableFrame(
            self, corner_radius=8,
            fg_color=("white", "gray15"),
            border_width=1, border_color=("gray80", "gray30"),
        )
        self._log.pack(fill="both", expand=True, padx=14, pady=(0, 6))

        self._empty_lbl = ctk.CTkLabel(
            self._log,
            text="No send log entries yet.\nSent faxes appear here automatically.",
            font=("Segoe UI", 12), text_color="gray50",
        )
        self._empty_lbl.pack(expand=True, pady=40)

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(fill="x", padx=14, pady=(0, 10))
        ctk.CTkButton(
            foot, text="Clear View", width=100, height=28,
            font=("Segoe UI", 11),
            fg_color="transparent", border_width=1,
            border_color=("gray70", "gray50"),
            text_color=("gray30", "gray70"),
            hover_color=("gray88", "gray25"),
            corner_radius=6, command=self._clear,
        ).pack(side="right")

    # ── Public API ────────────────────────────────────────────────────────────

    def refresh(self) -> None:
        def _load():
            from db.winrx import get_send_log
            try:
                rows = get_send_log(self.config)
            except Exception as e:
                logger.warning("Send Log: could not read WINMAIL_SENDLOG: %s", e)
                err = str(e)
                self.after(0, self._show_error, err)
                return
            self.after(0, self._populate, rows)
        threading.Thread(target=_load, daemon=True).start()

    def _show_error(self, error: str) -> None:
        self._populate([])
        self._empty_lbl.configure(
            text="Can't read the WinRx send log — FaxBridge isn't connected to the database.\n"
                 "Go to Settings → Test Connection to fix it, then click Refresh.\n\n"
                 f"{_trunc(error, 220)}",
            text_color=BRAND_RED, wraplength=700, justify="center",
        )

    def add_row_live(self, name: str, fax_num: str, filename: str,
                     srfax_id: str = "", status: str = "Queued") -> None:
        """Called directly from the sender (no DB round-trip needed)."""
        row = {
            "ID": None,
            "EntryDate": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "NAME": name,
            "FAXNUM": fax_num,
            "FILENAME": filename,
            "SRFaxID": srfax_id,
            "SRFaxFileName": "",
            "_live_status": status,
        }
        self._rows.insert(0, row)
        self._render_row(row, 0)

    # ── Populate from DB ──────────────────────────────────────────────────────

    def _populate(self, rows: list[dict]) -> None:
        for w in self._log.winfo_children():
            w.destroy()
        self._row_count = 0
        self._status_widgets.clear()
        self._rows = rows

        if not rows:
            self._empty_lbl = ctk.CTkLabel(
                self._log,
                text="No send log entries yet.\nSent faxes appear here automatically.",
                font=("Segoe UI", 12), text_color="gray50",
            )
            self._empty_lbl.pack(expand=True, pady=40)
            return

        for i, row in enumerate(rows):
            self._render_row(row, i)

    def _render_row(self, row: dict, idx: int) -> None:
        if self._row_count == 0:
            # remove empty label if present
            for w in self._log.winfo_children():
                if isinstance(w, ctk.CTkLabel):
                    w.destroy()
                    break

        self._row_count += 1
        alt = self._row_count % 2 == 0
        row_bg = ROW_ALT if alt else ("gray96", "gray13")

        frame = ctk.CTkFrame(self._log, fg_color=row_bg, corner_radius=0, height=38)
        frame.pack(fill="x")
        frame.pack_propagate(False)

        date_str = _fmt_date(str(row.get("EntryDate") or ""))
        name     = _trunc(str(row.get("NAME") or ""), 22)
        fax_num  = _trunc(str(row.get("FAXNUM") or ""), 18)
        filename = _trunc(Path(str(row.get("FILENAME") or "")).name, 22)
        srfax_id = str(row.get("SRFaxID") or "")

        for text, w in [
            (date_str,          150),
            (name,              170),
            (fax_num,           130),
            (filename,          170),
            (_trunc(srfax_id, 14), 110),
        ]:
            ctk.CTkLabel(frame, text=text, width=w, anchor="w",
                          font=("Segoe UI", 11)).pack(side="left", padx=10)

        # Status badge
        live_status = row.get("_live_status", "")
        display, color = _SRFAX_STATUS.get(
            live_status, ("Sent ✓" if not live_status else (live_status, BRAND_GRAY))
        ) if live_status else ("Sent ✓", BRAND_GREEN)
        # For DB rows with no special flag, treat as Sent
        badge = ctk.CTkFrame(frame, fg_color=color, corner_radius=12,
                              width=108, height=24)
        badge.pack(side="left", padx=4)
        badge.pack_propagate(False)
        badge_lbl = ctk.CTkLabel(badge, text=display, text_color="white",
                                  font=("Segoe UI", 10, "bold"))
        badge_lbl.pack(expand=True)

        row_id = row.get("ID") or id(row)
        self._status_widgets[row_id] = (badge, badge_lbl)

        # Resend button (shown for rows that have a file on disk)
        file_path = str(row.get("FILENAME") or "")
        if file_path and Path(file_path).exists() and row.get("FAXNUM"):
            ctk.CTkButton(
                frame, text="Resend", width=76, height=26,
                font=("Segoe UI", 10, "bold"),
                fg_color=BRAND_AMBER, hover_color="#E6A000",
                text_color=BRAND_DARK, corner_radius=6,
                command=lambda r=row, b=badge, bl=badge_lbl: self._resend(r, b, bl),
            ).pack(side="left", padx=6)

        ctk.CTkFrame(self._log, height=1,
                     fg_color=("gray84", "gray25"), corner_radius=0).pack(fill="x")

    # ── Delivery status polling ────────────────────────────────────────────────

    def _poll_all_statuses(self) -> None:
        """Check SRFax delivery status for every row that has an SRFaxID."""
        ids_to_check = [
            (r.get("ID") or id(r), str(r.get("SRFaxID") or "").strip())
            for r in self._rows
            if str(r.get("SRFaxID") or "").strip()
        ]
        if not ids_to_check:
            messagebox.showinfo("Status Check",
                                "No SRFax IDs found in this log to check.")
            return
        threading.Thread(
            target=self._fetch_statuses, args=(ids_to_check,), daemon=True).start()

    def _fetch_statuses(self, id_pairs: list[tuple]) -> None:
        from outbound.srfax import get_fax_status
        from db.winrx import get_srfax_credentials

        access_id, access_pwd, _ = get_srfax_credentials(self.config)
        # fall back to config fields
        if not access_id:
            access_id  = getattr(self.config, "srfax_access_id",  "")
            access_pwd = getattr(self.config, "srfax_access_pwd", "")

        if not access_id or not access_pwd:
            self.after(0, messagebox.showwarning,
                       "SRFax Credentials Missing",
                       "No SRFax credentials found — configure them in Settings.")
            return

        for row_id, srfax_id in id_pairs:
            try:
                resp = get_fax_status(access_id, access_pwd, srfax_id)
                status_str = str(resp.get("Result") or "")
                # SRFax returns a list; get first item's status if present
                if isinstance(resp.get("Result"), list) and resp["Result"]:
                    status_str = str(resp["Result"][0].get("SentStatus", ""))
                self.after(0, self._update_status_badge, row_id, status_str)
            except Exception as e:
                logger.warning("Status check for %s: %s", srfax_id, e)

    def update_srfax_status(self, srfax_id: str, status: str) -> None:
        """Called by background poller to update a specific fax's badge."""
        for row in self._rows:
            if str(row.get("SRFaxID") or "") == srfax_id:
                row_id = row.get("ID") or id(row)
                self.after(0, self._update_status_badge, row_id, status)

    def _update_status_badge(self, row_id: int, status: str) -> None:
        widgets = self._status_widgets.get(row_id)
        if not widgets:
            return
        badge, lbl = widgets
        display, color = _SRFAX_STATUS.get(status, (status or "Unknown", BRAND_GRAY))
        badge.configure(fg_color=color)
        lbl.configure(text=display)

    # ── Resend ────────────────────────────────────────────────────────────────

    def _resend(self, row: dict, badge: ctk.CTkFrame, lbl: ctk.CTkLabel) -> None:
        from db.winrx import get_srfax_credentials

        file_path = str(row.get("FILENAME") or "")
        fax_num   = str(row.get("FAXNUM") or "")
        to_name   = str(row.get("NAME") or "")

        if not file_path or not fax_num:
            messagebox.showwarning("Resend", "Missing file path or fax number.")
            return

        badge.configure(fg_color=BRAND_AMBER)
        lbl.configure(text="Sending…")

        def _run():
            try:
                from outbound.srfax import send_fax

                access_id  = getattr(self.config, "srfax_access_id",  "")
                access_pwd = getattr(self.config, "srfax_access_pwd", "")
                caller_id  = getattr(self.config, "srfax_caller_id",  "")

                if not access_id:
                    access_id, access_pwd, caller_id = get_srfax_credentials(self.config)

                ok, msg = send_fax(
                    access_id=access_id, access_pwd=access_pwd,
                    to_fax=fax_num, files=[file_path],
                    caller_id=caller_id, to_name=to_name,
                )
                if ok:
                    self.after(0, lambda: (badge.configure(fg_color=BRAND_GREEN),
                                           lbl.configure(text="Sent ✓")))
                else:
                    self.after(0, lambda: (badge.configure(fg_color=BRAND_RED),
                                           lbl.configure(text="Failed ✕")))
                    self.after(0, messagebox.showerror, "Resend Failed", msg)
            except Exception as e:
                err = str(e)
                self.after(0, lambda: (badge.configure(fg_color=BRAND_RED),
                                       lbl.configure(text="Error")))
                self.after(0, messagebox.showerror, "Resend Error", err)

        threading.Thread(target=_run, daemon=True).start()

    # ── Clear ─────────────────────────────────────────────────────────────────

    def _clear(self) -> None:
        self._row_count = 0
        self._status_widgets.clear()
        for w in self._log.winfo_children():
            w.destroy()
        self._empty_lbl = ctk.CTkLabel(
            self._log,
            text="No send log entries yet.\nSent faxes appear here automatically.",
            font=("Segoe UI", 12), text_color="gray50",
        )
        self._empty_lbl.pack(expand=True, pady=40)
