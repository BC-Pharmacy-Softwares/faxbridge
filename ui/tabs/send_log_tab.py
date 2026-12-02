"""Send Log tab — shows WinRx's WINMAIL_SENDLOG, whatever columns this WinRx version has."""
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

EMPTY_TEXT = "No send log entries yet.\nSent faxes appear here automatically."


def _trunc(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n - 1] + "…"


def _fmt_value(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d  %H:%M")
    return str(value).strip()


def _status_style(text: str) -> tuple[str, str]:
    """Badge (label, colour) for a status string from WinRx or SRFax."""
    t = (text or "").lower()
    if not t:
        return "—", BRAND_GRAY
    if any(k in t for k in ("fail", "error", "no answer", "busy", "cancel")):
        return _trunc(text, 16), BRAND_RED
    if any(k in t for k in ("progress", "sending", "queue", "pending", "retry")):
        return _trunc(text, 16), BRAND_AMBER
    if any(k in t for k in ("sent", "success", "complete", "deliver")):
        return _trunc(text, 16), BRAND_GREEN
    return _trunc(text, 16), BRAND_GRAY


def _parse_date(value) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value
    raw = str(value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%m/%d/%Y %I:%M:%S %p",
                "%m/%d/%Y %H:%M:%S", "%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            pass
    return None


def _is_email(row: dict, status_col: Optional[str], name_col: Optional[str]) -> bool:
    if status_col and _fmt_value(row.get(status_col)).lower() == "email":
        return True
    return bool(name_col) and "@" in _fmt_value(row.get(name_col))


def _find_column(cols: list[str], role: str) -> Optional[str]:
    """Locate the real column that plays a role (date, name, fax...) by its name."""
    up = {c: c.upper() for c in cols}

    def first(pred):
        return next((c for c in cols if pred(up[c])), None)

    if role == "date":
        return first(lambda u: "DATE" in u)
    if role == "name":
        return first(lambda u: "NAME" in u and "FILE" not in u and "SRFAX" not in u)
    if role == "fax":
        return first(lambda u: "FAX" in u and "SRFAX" not in u and any(k in u for k in ("NUM", "NO", "NUMBER")))
    if role == "subject":
        return first(lambda u: any(k in u for k in ("SUBJECT", "DESC"))) or first(lambda u: u in ("RE", "REGARDING"))
    if role == "message":
        return first(lambda u: "MESSAGE" in u or u in ("NOTE", "NOTES", "BODY"))
    if role == "status":
        return first(lambda u: "STATUS" in u)
    if role == "file":
        return first(lambda u: "FILE" in u and "SRFAX" not in u)
    if role == "srfax":
        return first(lambda u: "SRFAX" in u and u.endswith("ID"))
    return None


# Display order and widths for columns we recognise
_ROLE_WIDTHS = [("date", 140), ("name", 170), ("fax", 120), ("subject", 220), ("message", 220)]
_MAX_TEXT_COLS = 5


class SendLogTab(ctk.CTkFrame):
    """Lists rows from WINMAIL_SENDLOG, with WinRx's own status and optional SRFax checks."""

    def __init__(self, master, config):
        super().__init__(master, fg_color="transparent")
        self.config = config
        self._rows: list[dict] = []
        self._cols: list[str] = []
        self._roles: dict[str, Optional[str]] = {}
        self._row_count = 0
        # id(row) → (badge_frame, badge_label) for live status updates
        self._status_widgets: dict[int, tuple[ctk.CTkFrame, ctk.CTkLabel]] = {}
        self._build()
        self.after(300, self.refresh)

    # ── Layout ────────────────────────────────────────────────────────────────

    def _build(self) -> None:
        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.pack(fill="x", padx=14, pady=(10, 4))

        ctk.CTkLabel(toolbar, text="WinRx Fax Status",
                     font=("Segoe UI", 14, "bold")).pack(side="left")

        ctk.CTkButton(
            toolbar, text="⟳  Refresh",
            width=90, height=28, font=("Segoe UI", 11),
            fg_color=BRAND_PLUM, hover_color="#6a2f5c",
            corner_radius=6, command=self.refresh,
        ).pack(side="right", padx=(4, 0))

        ctk.CTkButton(
            toolbar, text="Check SRFax Status",
            width=150, height=28, font=("Segoe UI", 11),
            fg_color="transparent", border_width=1,
            border_color=("gray70", "gray50"),
            text_color=("gray30", "gray70"),
            hover_color=("gray88", "gray25"),
            corner_radius=6, command=self._poll_all_statuses,
        ).pack(side="right", padx=4)

        self._hdr = ctk.CTkFrame(self, corner_radius=6,
                                 fg_color=(BRAND_DARK, "#2a1e35"), height=32)
        self._hdr.pack(fill="x", padx=14, pady=(0, 2))
        self._hdr.pack_propagate(False)

        self._log = ctk.CTkScrollableFrame(
            self, corner_radius=8,
            fg_color=("white", "gray15"),
            border_width=1, border_color=("gray80", "gray30"),
        )
        self._log.pack(fill="both", expand=True, padx=14, pady=(0, 6))
        self._show_message(EMPTY_TEXT)

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(fill="x", padx=14, pady=(0, 10))
        outline = dict(height=28, font=("Segoe UI", 11), fg_color="transparent", border_width=1,
                       border_color=("gray70", "gray50"), text_color=("gray30", "gray70"),
                       hover_color=("gray88", "gray25"), corner_radius=6)
        self._show_all_btn = ctk.CTkButton(foot, text="Show All", width=90,
                                           command=self._show_all, **outline)
        ctk.CTkButton(foot, text="Clear Log", width=100,
                      command=self._clear_log, **outline).pack(side="right")
        self._cols_lbl = ctk.CTkLabel(foot, text="", anchor="w", justify="left",
                                      font=("Segoe UI", 9), text_color="gray50",
                                      wraplength=700)
        self._cols_lbl.pack(side="left", fill="x", expand=True)

    def _show_message(self, text: str, color="gray50") -> None:
        for w in self._log.winfo_children():
            w.destroy()
        ctk.CTkLabel(self._log, text=text, font=("Segoe UI", 12), text_color=color,
                     wraplength=760, justify="center").pack(expand=True, pady=40)

    # ── Public API ────────────────────────────────────────────────────────────

    def refresh(self) -> None:
        def _load():
            from db.winrx import get_send_log
            try:
                cols, rows, schema = get_send_log(self.config)
            except Exception as e:
                logger.warning("Send Log: could not read WINMAIL_SENDLOG: %s", e)
                err = str(e)
                self.after(0, self._show_error, err)
                return
            self.after(0, self._populate, cols, rows, schema)
        threading.Thread(target=_load, daemon=True).start()

    def _clear_log(self) -> None:
        """Hide everything listed now. Nothing is deleted from WinRx."""
        self.config.send_log_cleared_at = datetime.now().isoformat(timespec="seconds")
        self.config.save()
        self.refresh()

    def _show_all(self) -> None:
        self.config.send_log_cleared_at = ""
        self.config.save()
        self.refresh()

    def _cleared_at(self) -> Optional[datetime]:
        try:
            raw = getattr(self.config, "send_log_cleared_at", "")
            return datetime.fromisoformat(raw) if raw else None
        except ValueError:
            return None

    def update_srfax_status(self, srfax_id: str, status: str) -> None:
        """Called by the background SRFax poller to update a fax's badge."""
        col = self._roles.get("srfax")
        if not col:
            return
        for row in self._rows:
            if str(row.get(col) or "") == srfax_id:
                self.after(0, self._update_status_badge, id(row), status)

    # ── Populate ──────────────────────────────────────────────────────────────

    def _show_error(self, error: str) -> None:
        self._status_widgets.clear()
        not_connected = any(k in error.lower() for k in (
            "login failed", "server does not exist", "network", "timeout", "08001",
            "28000", "pyodbc", "driver", "named pipes", "tcp provider"))
        if not_connected:
            head = ("Can't connect to the WinRx database.\n"
                    "Go to Settings → Test Connection to fix it, then click Refresh.")
        else:
            head = ("Connected to WinRx, but couldn't read its send log table.\n"
                    "Please send this message to PharmAid support.")
        self._show_message(f"{head}\n\n{_trunc(error, 260)}", BRAND_RED)

    def _display_columns(self) -> list[tuple[str, int]]:
        """(column, width) pairs to show: recognised roles first, then any others."""
        chosen: list[tuple[str, int]] = []
        used = {self._roles.get("status"), self._roles.get("srfax")}
        for role, width in _ROLE_WIDTHS:
            col = self._roles.get(role)
            if col and col not in used:
                chosen.append((col, width))
                used.add(col)
        for col in self._cols:
            if len(chosen) >= _MAX_TEXT_COLS:
                break
            if col not in used:
                chosen.append((col, 130))
                used.add(col)
        return chosen[:_MAX_TEXT_COLS]

    def _populate(self, cols: list[str], rows: list[dict], schema: Optional[dict] = None) -> None:
        schema = schema or {}
        self._cols = cols
        self._roles = {r: _find_column(cols, r) for r in
                       ("date", "name", "fax", "subject", "message", "status", "file", "srfax")}
        for role in ("status", "fax", "file"):
            if schema.get(role):
                self._roles[role] = schema[role]

        faxes = [r for r in rows if not _is_email(r, self._roles["status"], self._roles["name"])]
        cleared = self._cleared_at()
        date_col = self._roles["date"]
        if cleared and date_col:
            visible = [r for r in faxes
                       if (_parse_date(r.get(date_col)) or datetime.max) > cleared]
        else:
            visible = faxes
        hidden = len(faxes) - len(visible)
        self._rows = visible

        self._status_widgets.clear()
        self._row_count = 0
        if hidden:
            self._show_all_btn.pack(side="right", padx=(0, 6))
        else:
            self._show_all_btn.pack_forget()
        values = schema.get("status_values") or []
        self._cols_lbl.configure(
            text=(f"{hidden} older fax(es) hidden by Clear Log.  " if hidden else "")
                 + f"Status column: {self._roles['status'] or 'not found'}"
                 + (f" ({', '.join(values[:8])})" if values else "")
                 + f"  ·  Columns: {', '.join(cols)}")
        rows = visible

        for w in self._hdr.winfo_children():
            w.destroy()
        shown = self._display_columns()
        for col, width in shown + [("Status", 130)]:
            ctk.CTkLabel(self._hdr, text=_trunc(col, 22), width=width, anchor="w",
                         font=("Segoe UI", 11, "bold"), text_color="white",
                         ).pack(side="left", padx=10, pady=6)

        if not rows:
            self._show_message(EMPTY_TEXT)
            return
        for w in self._log.winfo_children():
            w.destroy()
        for row in rows:
            self._render_row(row, shown)

    def _render_row(self, row: dict, shown: list[tuple[str, int]]) -> None:
        self._row_count += 1
        row_bg = ROW_ALT if self._row_count % 2 == 0 else ("gray96", "gray13")

        frame = ctk.CTkFrame(self._log, fg_color=row_bg, corner_radius=0, height=38)
        frame.pack(fill="x")
        frame.pack_propagate(False)

        for col, width in shown:
            text = _fmt_value(row.get(col))
            if col == self._roles.get("file"):
                text = Path(text).name
            ctk.CTkLabel(frame, text=_trunc(text, max(8, width // 7)), width=width,
                         anchor="w", font=("Segoe UI", 11)).pack(side="left", padx=10)

        status_col = self._roles.get("status")
        display, color = _status_style(_fmt_value(row.get(status_col)) if status_col else "")
        badge = ctk.CTkFrame(frame, fg_color=color, corner_radius=12, width=128, height=24)
        badge.pack(side="left", padx=4)
        badge.pack_propagate(False)
        badge_lbl = ctk.CTkLabel(badge, text=display, text_color="white",
                                 font=("Segoe UI", 10, "bold"))
        badge_lbl.pack(expand=True)
        self._status_widgets[id(row)] = (badge, badge_lbl)

        file_col, fax_col = self._roles.get("file"), self._roles.get("fax")
        file_path = _fmt_value(row.get(file_col)) if file_col else ""
        if file_path and fax_col and row.get(fax_col) and Path(file_path).exists():
            ctk.CTkButton(
                frame, text="Resend", width=76, height=26,
                font=("Segoe UI", 10, "bold"),
                fg_color=BRAND_AMBER, hover_color="#E6A000",
                text_color=BRAND_DARK, corner_radius=6,
                command=lambda r=row, b=badge, bl=badge_lbl: self._resend(r, b, bl),
            ).pack(side="left", padx=6)

        ctk.CTkFrame(self._log, height=1,
                     fg_color=("gray84", "gray25"), corner_radius=0).pack(fill="x")

    # ── SRFax delivery status ─────────────────────────────────────────────────

    def _poll_all_statuses(self) -> None:
        col = self._roles.get("srfax")
        pairs = [(id(r), _fmt_value(r.get(col))) for r in self._rows
                 if col and _fmt_value(r.get(col))]
        if not pairs:
            messagebox.showinfo("SRFax Status", "No SRFax IDs found in this log to check.")
            return
        threading.Thread(target=self._fetch_statuses, args=(pairs,), daemon=True).start()

    def _fetch_statuses(self, id_pairs: list[tuple]) -> None:
        from outbound.srfax import get_fax_status
        from db.winrx import get_srfax_credentials

        access_id, access_pwd, _ = get_srfax_credentials(self.config)
        if not access_id:
            access_id  = getattr(self.config, "srfax_access_id",  "")
            access_pwd = getattr(self.config, "srfax_access_pwd", "")
        if not access_id or not access_pwd:
            self.after(0, messagebox.showwarning, "SRFax Credentials Missing",
                       "No SRFax credentials found — configure them in Settings.")
            return

        for row_id, srfax_id in id_pairs:
            try:
                resp = get_fax_status(access_id, access_pwd, srfax_id)
                result = resp.get("Result")
                status = (str(result[0].get("SentStatus", "")) if isinstance(result, list) and result
                          else str(result or ""))
                self.after(0, self._update_status_badge, row_id, status)
            except Exception as e:
                logger.warning("Status check for %s: %s", srfax_id, e)

    def _update_status_badge(self, row_id: int, status: str) -> None:
        widgets = self._status_widgets.get(row_id)
        if not widgets:
            return
        badge, lbl = widgets
        display, color = _status_style(status)
        badge.configure(fg_color=color)
        lbl.configure(text=display)

    # ── Resend (SRFax) ────────────────────────────────────────────────────────

    def _resend(self, row: dict, badge: ctk.CTkFrame, lbl: ctk.CTkLabel) -> None:
        from db.winrx import get_srfax_credentials

        file_path = _fmt_value(row.get(self._roles.get("file")))
        fax_num   = _fmt_value(row.get(self._roles.get("fax")))
        to_name   = _fmt_value(row.get(self._roles.get("name"))) if self._roles.get("name") else ""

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
