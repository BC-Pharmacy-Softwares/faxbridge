import customtkinter as ctk
from datetime import datetime
from typing import Callable

BRAND_AMBER  = "#FFB000"
BRAND_DARK   = "#1E1625"
BRAND_PLUM   = "#49234F"
BRAND_GREEN  = "#16A34A"
BRAND_RED    = "#DC2626"
ROW_ALT      = ("gray90", "gray20")


def _trunc(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n - 1] + "…"


class WinRxTab(ctk.CTkFrame):
    def __init__(self, master, config,
                 monitor_start_cb: Callable,
                 monitor_stop_cb: Callable):
        super().__init__(master, fg_color="transparent")
        self.config = config
        self._start_cb = monitor_start_cb
        self._stop_cb  = monitor_stop_cb
        self._running  = False
        self._row_count = 0
        self._build()

    # ── Layout ────────────────────────────────────────────────────────────────

    def _build(self) -> None:
        # Status card
        bar = ctk.CTkFrame(self, corner_radius=10,
                           fg_color=("white", "gray17"),
                           border_width=1, border_color=("gray80", "gray30"))
        bar.pack(fill="x", padx=14, pady=(12, 6))

        self._dot = ctk.CTkLabel(bar, text="●", text_color="gray40",
                                  font=("Segoe UI", 18), width=24)
        self._dot.pack(side="left", padx=(14, 6), pady=10)

        self._status_lbl = ctk.CTkLabel(
            bar, text="Not monitoring  —  set outgoing folder in Settings",
            anchor="w", font=("Segoe UI", 12))
        self._status_lbl.pack(side="left", fill="x", expand=True, pady=10)

        self._toggle_btn = ctk.CTkButton(
            bar, text="Start Monitor",
            width=150, height=34,
            font=("Segoe UI", 12, "bold"),
            fg_color=BRAND_PLUM, hover_color="#6a2f5c",
            corner_radius=8,
            command=self._toggle,
        )
        self._toggle_btn.pack(side="right", padx=12, pady=8)

        # Info strip
        ctk.CTkLabel(
            self,
            text="Picks up WinRx .xml fax jobs, sends via your outbound method, "
                 "then moves files to Sent/ or Failed/ inside the outgoing folder.",
            font=("Segoe UI", 11), text_color="gray50",
            wraplength=700, justify="left",
        ).pack(anchor="w", padx=14, pady=(0, 6))

        # Column headers
        hdr = ctk.CTkFrame(self, corner_radius=6,
                            fg_color=(BRAND_DARK, "#2a1e35"), height=32)
        hdr.pack(fill="x", padx=14, pady=(0, 2))
        hdr.pack_propagate(False)
        for text, w in [("Time", 145), ("Job File", 185), ("Fax #", 130),
                         ("Subject", 185), ("Status", 110)]:
            ctk.CTkLabel(hdr, text=text, font=("Segoe UI", 11, "bold"),
                          width=w, anchor="w", text_color="white",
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
            text="No outgoing fax jobs processed yet.\n"
                 "WinRx jobs placed in the monitored folder will appear here.",
            font=("Segoe UI", 12), text_color="gray50",
        )
        self._empty_lbl.pack(expand=True, pady=40)

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(fill="x", padx=14, pady=(0, 10))
        ctk.CTkButton(
            foot, text="Clear Log", width=100, height=28,
            font=("Segoe UI", 11),
            fg_color="transparent", border_width=1,
            border_color=("gray70", "gray50"),
            text_color=("gray30", "gray70"),
            hover_color=("gray88", "gray25"),
            corner_radius=6,
            command=self._clear,
        ).pack(side="right")

    # ── Public API ────────────────────────────────────────────────────────────

    def set_running(self, running: bool, folder: str = "") -> None:
        self._running = running
        if running:
            self._dot.configure(text_color=BRAND_AMBER)
            self._toggle_btn.configure(
                text="Stop Monitor",
                fg_color=BRAND_RED, hover_color="#b91c1c",
            )
            short = folder if len(folder) <= 55 else "…" + folder[-53:]
            self._status_lbl.configure(text=f"Monitoring  {short}")
        else:
            self._dot.configure(text_color="gray40")
            self._toggle_btn.configure(
                text="Start Monitor",
                fg_color=BRAND_PLUM, hover_color="#6a2f5c",
            )
            self._status_lbl.configure(
                text="Not monitoring  —  set outgoing folder in Settings")

    def add_sent(self, job) -> None:
        self._add_row(job.xml_path.name, job.fax_num, job.subject, "Sent", BRAND_GREEN)

    def add_failed(self, job, error: str) -> None:
        self._add_row(job.xml_path.name, job.fax_num, job.subject,
                      "Failed", BRAND_RED, error)

    # ── Internal ─────────────────────────────────────────────────────────────

    def _add_row(self, filename: str, fax: str, subject: str,
                 status: str, badge_color: str, error: str = "") -> None:
        if self._row_count == 0:
            self._empty_lbl.pack_forget()
        self._row_count += 1
        alt = self._row_count % 2 == 0
        row_bg = ROW_ALT if alt else ("gray96", "gray13")

        row = ctk.CTkFrame(self._log, fg_color=row_bg, corner_radius=0, height=38)
        row.pack(fill="x")
        row.pack_propagate(False)

        time_str = datetime.now().strftime("%Y-%m-%d  %H:%M")
        for text, w in [
            (time_str,            145),
            (_trunc(filename, 26), 185),
            (_trunc(fax, 18),      130),
            (_trunc(subject, 25),  185),
        ]:
            ctk.CTkLabel(row, text=text, width=w, anchor="w",
                          font=("Segoe UI", 11)).pack(side="left", padx=10)

        badge = ctk.CTkFrame(row, fg_color=badge_color, corner_radius=12,
                              width=100, height=24)
        badge.pack(side="left", padx=8)
        badge.pack_propagate(False)
        badge_text = "Sent ✓" if status == "Sent" else "Failed ✕"
        ctk.CTkLabel(badge, text=badge_text, text_color="white",
                     font=("Segoe UI", 10, "bold")).pack(expand=True)

        if error:
            ctk.CTkLabel(row, text=_trunc(error, 35), anchor="w",
                          font=("Segoe UI", 10), text_color="gray50",
                          ).pack(side="left", padx=4)

        ctk.CTkFrame(self._log, height=1,
                     fg_color=("gray84", "gray25"),
                     corner_radius=0).pack(fill="x")

    def _toggle(self) -> None:
        if self._running:
            self._stop_cb()
        else:
            self._start_cb()

    def _clear(self) -> None:
        self._row_count = 0
        for w in self._log.winfo_children():
            w.destroy()
        self._empty_lbl = ctk.CTkLabel(
            self._log,
            text="No outgoing fax jobs processed yet.\n"
                 "WinRx jobs placed in the monitored folder will appear here.",
            font=("Segoe UI", 12), text_color="gray50",
        )
        self._empty_lbl.pack(expand=True, pady=40)
