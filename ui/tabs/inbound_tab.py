import os
import subprocess
import sys
import customtkinter as ctk
from datetime import datetime
from pathlib import Path
from typing import Callable

BRAND_AMBER  = "#FFB000"
BRAND_DARK   = "#1E1625"
BRAND_PLUM   = "#49234F"
BRAND_GREEN  = "#16A34A"
BRAND_RED    = "#DC2626"
ROW_ALT      = ("gray90", "gray20")   # alternating row tint


def _open_file(path: str) -> None:
    try:
        if sys.platform == "win32":
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.call(["open", path])
        else:
            subprocess.call(["xdg-open", path])
    except Exception:
        pass


def _trunc(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n - 1] + "…"


class InboundTab(ctk.CTkFrame):
    def __init__(
        self,
        master,
        config,
        watcher_start_cb: Callable,
        watcher_stop_cb: Callable,
        push_cb: Callable | None = None,
        scan_now_cb: Callable | None = None,
    ):
        super().__init__(master, fg_color="transparent")
        self.config = config
        self._watcher_start = watcher_start_cb
        self._watcher_stop  = watcher_stop_cb
        self._push_cb       = push_cb
        self._scan_now_cb   = scan_now_cb
        self._watching      = False
        self._row_count     = 0
        self._build()

    # ── Layout ──────────────────────────────────────────────────────────────

    def _build(self) -> None:
        # ── Status bar ──────────────────────────────────────────────────────
        status_card = ctk.CTkFrame(self, corner_radius=10,
                                   fg_color=("white", "gray17"),
                                   border_width=1,
                                   border_color=("gray80", "gray30"))
        status_card.pack(fill="x", padx=14, pady=(12, 6))

        self._dot = ctk.CTkLabel(
            status_card, text="●",
            text_color="gray40", font=("Segoe UI", 18), width=24,
        )
        self._dot.pack(side="left", padx=(14, 6), pady=10)

        self._status_lbl = ctk.CTkLabel(
            status_card, text="Not watching  —  configure folders in Settings",
            anchor="w", font=("Segoe UI", 12),
        )
        self._status_lbl.pack(side="left", fill="x", expand=True, pady=10)

        self._scan_btn = ctk.CTkButton(
            status_card,
            text="Scan Now",
            width=100, height=34,
            font=("Segoe UI", 12),
            fg_color=BRAND_AMBER, hover_color="#E6A000",
            text_color=BRAND_DARK,
            corner_radius=8,
            command=self._scan_now,
        )
        self._scan_btn.pack(side="right", padx=(0, 6), pady=8)

        self._toggle_btn = ctk.CTkButton(
            status_card,
            text="Start Watching",
            width=150, height=34,
            font=("Segoe UI", 12, "bold"),
            fg_color=BRAND_PLUM, hover_color="#6a2f5c",
            corner_radius=8,
            command=self._toggle,
        )
        self._toggle_btn.pack(side="right", padx=12, pady=8)

        # ── Column headers ──────────────────────────────────────────────────
        hdr = ctk.CTkFrame(self, corner_radius=6,
                            fg_color=(BRAND_DARK, "#2a1e35"), height=32)
        hdr.pack(fill="x", padx=14, pady=(0, 2))
        hdr.pack_propagate(False)

        for text, w in [("Time", 150), ("File", 210), ("Destination", 210),
                         ("Status", 110), ("Actions", 130)]:
            ctk.CTkLabel(
                hdr, text=text, font=("Segoe UI", 11, "bold"),
                width=w, anchor="w", text_color="white",
            ).pack(side="left", padx=10, pady=6)

        # ── Scrollable log ──────────────────────────────────────────────────
        self._log = ctk.CTkScrollableFrame(
            self, corner_radius=8,
            fg_color=("white", "gray15"),
            border_width=1, border_color=("gray80", "gray30"),
        )
        self._log.pack(fill="both", expand=True, padx=14, pady=(0, 6))

        self._empty_lbl = ctk.CTkLabel(
            self._log,
            text="No faxes received yet.\nFaxes arriving in the watched folder will appear here.",
            font=("Segoe UI", 12), text_color="gray50",
        )
        self._empty_lbl.pack(expand=True, pady=40)

        # ── Footer ──────────────────────────────────────────────────────────
        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(fill="x", padx=14, pady=(0, 10))
        ctk.CTkButton(
            foot, text="Clear Log",
            width=100, height=28,
            font=("Segoe UI", 11),
            fg_color="transparent", border_width=1,
            border_color=("gray70", "gray50"),
            text_color=("gray30", "gray70"),
            hover_color=("gray88", "gray25"),
            corner_radius=6,
            command=self._clear,
        ).pack(side="right")

    # ── Public API ───────────────────────────────────────────────────────────

    def set_watching(self, is_watching: bool, folder: str = "") -> None:
        self._watching = is_watching
        if is_watching:
            self._dot.configure(text_color="#22C55E")
            self._toggle_btn.configure(
                text="Stop Watching",
                fg_color=BRAND_RED, hover_color="#b91c1c",
            )
            short = folder if len(folder) <= 55 else "…" + folder[-53:]
            self._status_lbl.configure(text=f"Watching  {short}")
        else:
            self._dot.configure(text_color="gray40")
            self._toggle_btn.configure(
                text="Start Watching",
                fg_color=BRAND_PLUM, hover_color="#6a2f5c",
            )
            self._status_lbl.configure(
                text="Not watching  —  configure folders in Settings")

    def add_log(self, src: str, dest: str, status: str = "Pushed",
                error: str = "") -> None:
        # Hide the empty-state label on first entry
        if self._row_count == 0:
            self._empty_lbl.pack_forget()

        self._row_count += 1
        alt = self._row_count % 2 == 0
        row_bg = ROW_ALT if alt else ("gray96", "gray13")

        row = ctk.CTkFrame(self._log, fg_color=row_bg, corner_radius=0, height=38)
        row.pack(fill="x")
        row.pack_propagate(False)

        time_str     = datetime.now().strftime("%Y-%m-%d  %H:%M")
        display_file = _trunc(Path(src).name, 28)
        display_dest = _trunc(Path(dest).name, 28) if dest else _trunc(error, 28) if error else "—"

        pushed = status == "Pushed"
        not_pushed = status == "Not Pushed"

        # Time
        ctk.CTkLabel(row, text=time_str, width=150, anchor="w",
                     font=("Segoe UI", 11)).pack(side="left", padx=10)
        # File
        ctk.CTkLabel(row, text=display_file, width=210, anchor="w",
                     font=("Segoe UI", 11)).pack(side="left", padx=4)
        # Destination
        ctk.CTkLabel(row, text=display_dest, width=210, anchor="w",
                     font=("Segoe UI", 11), text_color=("gray40", "gray60"),
                     ).pack(side="left", padx=4)

        # Status badge
        if pushed:
            badge_fg, badge_txt = BRAND_GREEN, "Pushed ✓"
        elif not_pushed:
            badge_fg, badge_txt = BRAND_AMBER, "Not Pushed"
        else:
            badge_fg, badge_txt = BRAND_RED, "Error"

        badge = ctk.CTkFrame(row, fg_color=badge_fg, corner_radius=12,
                              width=100, height=24)
        badge.pack(side="left", padx=8)
        badge.pack_propagate(False)
        ctk.CTkLabel(badge, text=badge_txt, text_color="white",
                     font=("Segoe UI", 10, "bold")).pack(expand=True)

        # Action buttons
        actions = ctk.CTkFrame(row, fg_color="transparent", width=130)
        actions.pack(side="left", padx=6)

        if dest and Path(dest).exists():
            ctk.CTkButton(
                actions, text="Preview",
                width=80, height=26,
                font=("Segoe UI", 11),
                fg_color=BRAND_PLUM, hover_color="#6a2f5c",
                corner_radius=6,
                command=lambda p=dest: _open_file(p),
            ).pack(side="left", padx=2)

        elif not_pushed and self._push_cb:
            status_lbl_ref = [badge]  # mutable reference

            def _do_push(s=src, b=badge):
                b.configure(fg_color="#D97706")
                for w in b.winfo_children():
                    w.configure(text="Pushing…")
                for w in actions.winfo_children():
                    w.configure(state="disabled")
                try:
                    self._push_cb(s)
                    b.configure(fg_color=BRAND_GREEN)
                    for w in b.winfo_children():
                        w.configure(text="Pushed ✓")
                    for w in actions.winfo_children():
                        w.destroy()
                except Exception:
                    b.configure(fg_color=BRAND_RED)
                    for w in b.winfo_children():
                        w.configure(text="Error")

            ctk.CTkButton(
                actions, text="Push Now",
                width=90, height=26,
                font=("Segoe UI", 11, "bold"),
                fg_color=BRAND_AMBER, hover_color="#E6A000",
                text_color=BRAND_DARK,
                corner_radius=6,
                command=_do_push,
            ).pack(side="left", padx=2)

        # Separator line
        ctk.CTkFrame(self._log, height=1,
                     fg_color=("gray84", "gray25"),
                     corner_radius=0).pack(fill="x")

    # ── Internal ─────────────────────────────────────────────────────────────

    def _toggle(self) -> None:
        if self._watching:
            self._watcher_stop()
        else:
            self._watcher_start()

    def _scan_now(self) -> None:
        if self._scan_now_cb:
            self._scan_now_cb()

    def _clear(self) -> None:
        self._row_count = 0
        for w in self._log.winfo_children():
            w.destroy()
        self._empty_lbl = ctk.CTkLabel(
            self._log,
            text="No faxes received yet.\nFaxes arriving in the watched folder will appear here.",
            font=("Segoe UI", 12), text_color="gray50",
        )
        self._empty_lbl.pack(expand=True, pady=40)
