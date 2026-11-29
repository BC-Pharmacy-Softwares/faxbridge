import customtkinter as ctk
from datetime import datetime
from typing import Callable

BRAND_PRIMARY = "#FFB000"
BRAND_DARK    = "#1E1625"


class WinRxTab(ctk.CTkFrame):
    def __init__(self, master, config,
                 monitor_start_cb: Callable,
                 monitor_stop_cb: Callable):
        super().__init__(master, fg_color="transparent")
        self.config = config
        self._start_cb = monitor_start_cb
        self._stop_cb = monitor_stop_cb
        self._running = False
        self._build()

    # ── Layout ───────────────────────────────────────────────────────────────

    def _build(self) -> None:
        # Status bar
        bar = ctk.CTkFrame(self, corner_radius=8)
        bar.pack(fill="x", padx=10, pady=(10, 6))

        self._dot = ctk.CTkLabel(bar, text="●", text_color="gray",
                                  font=("", 16), width=22)
        self._dot.pack(side="left", padx=(12, 4), pady=10)

        self._status_lbl = ctk.CTkLabel(bar, text="Not monitoring", anchor="w")
        self._status_lbl.pack(side="left", fill="x", expand=True, pady=10)

        self._toggle_btn = ctk.CTkButton(
            bar, text="Start Monitor", width=140,
            fg_color=BRAND_PRIMARY, hover_color="#E6A000",
            text_color=BRAND_DARK,
            command=self._toggle,
        )
        self._toggle_btn.pack(side="right", padx=12, pady=8)

        # Info label
        ctk.CTkLabel(
            self,
            text="FaxBridge picks up .xml job files from the WinRx outgoing folder, "
                 "sends them via your configured method, and moves files to Sent/ or Failed/.",
            font=("", 11), text_color="gray", wraplength=680, justify="left",
        ).pack(anchor="w", padx=12, pady=(0, 6))

        # Column headers
        hdr = ctk.CTkFrame(self, corner_radius=0, height=28,
                            fg_color=("gray85", "gray22"))
        hdr.pack(fill="x", padx=10)
        hdr.pack_propagate(False)
        for text, w in [("Time", 155), ("Job File", 180), ("Fax #", 130),
                        ("Subject", 200), ("Status", 100)]:
            ctk.CTkLabel(hdr, text=text, font=("", 11, "bold"),
                          width=w, anchor="w").pack(side="left", padx=8, pady=4)

        # Scrollable log
        self._log = ctk.CTkScrollableFrame(self, corner_radius=0)
        self._log.pack(fill="both", expand=True, padx=10)

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(fill="x", padx=10, pady=(4, 8))
        ctk.CTkButton(
            foot, text="Clear Log", width=90,
            fg_color="transparent", border_width=1,
            command=self._clear,
        ).pack(side="right")

    # ── Public API ────────────────────────────────────────────────────────────

    def set_running(self, running: bool, folder: str = "") -> None:
        self._running = running
        if running:
            self._dot.configure(text_color="#FFB000")
            self._toggle_btn.configure(text="Stop Monitor")
            short = folder if len(folder) <= 55 else "…" + folder[-53:]
            self._status_lbl.configure(text=f"Monitoring: {short}")
        else:
            self._dot.configure(text_color="gray")
            self._toggle_btn.configure(text="Start Monitor")
            self._status_lbl.configure(text="Not monitoring")

    def add_sent(self, job) -> None:
        self._add_row(
            job.xml_path.name, job.fax_num, job.subject, "Sent", "#22C55E")

    def add_failed(self, job, error: str) -> None:
        self._add_row(
            job.xml_path.name, job.fax_num, job.subject,
            f"Failed: {error[:30]}", "#EF4444")

    # ── Internal ─────────────────────────────────────────────────────────────

    def _add_row(self, filename: str, fax: str, subject: str,
                 status: str, color: str) -> None:
        row = ctk.CTkFrame(self._log, fg_color="transparent", height=28)
        row.pack(fill="x")
        time_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for text, w, c in [
            (time_str,          155, None),
            (filename[:28],     180, None),
            (fax,               130, None),
            (subject[:35],      200, None),
            (status,            100, color),
        ]:
            ctk.CTkLabel(row, text=text, width=w, anchor="w",
                          text_color=c).pack(side="left", padx=8)
        ctk.CTkFrame(self._log, height=1,
                     fg_color=("gray80", "gray28")).pack(fill="x")

    def _toggle(self) -> None:
        if self._running:
            self._stop_cb()
        else:
            self._start_cb()

    def _clear(self) -> None:
        for w in self._log.winfo_children():
            w.destroy()
