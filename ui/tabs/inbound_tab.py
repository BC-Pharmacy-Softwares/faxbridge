import os
import subprocess
import sys
import customtkinter as ctk
from datetime import datetime
from pathlib import Path
from typing import Callable


def _open_file(path: str) -> None:
    """Open a file in the default system viewer."""
    try:
        if sys.platform == "win32":
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.call(["open", path])
        else:
            subprocess.call(["xdg-open", path])
    except Exception:
        pass


class InboundTab(ctk.CTkFrame):
    def __init__(
        self,
        master,
        config,
        watcher_start_cb: Callable,
        watcher_stop_cb: Callable,
    ):
        super().__init__(master, fg_color="transparent")
        self.config = config
        self._watcher_start = watcher_start_cb
        self._watcher_stop = watcher_stop_cb
        self._watching = False
        self._build()

    # ── Layout ──────────────────────────────────────────────────────────────

    def _build(self) -> None:
        # Status bar
        status_frame = ctk.CTkFrame(self, corner_radius=8)
        status_frame.pack(fill="x", padx=10, pady=(10, 6))

        self._dot = ctk.CTkLabel(
            status_frame, text="●", text_color="gray",
            font=("", 16), width=22,
        )
        self._dot.pack(side="left", padx=(12, 4), pady=10)

        self._status_lbl = ctk.CTkLabel(
            status_frame, text="Not watching", anchor="w",
        )
        self._status_lbl.pack(side="left", fill="x", expand=True, pady=10)

        self._toggle_btn = ctk.CTkButton(
            status_frame, text="Start Watching", width=140,
            command=self._toggle,
        )
        self._toggle_btn.pack(side="right", padx=12, pady=8)

        # Column headers
        hdr = ctk.CTkFrame(self, corner_radius=0, height=28,
                            fg_color=("gray85", "gray22"))
        hdr.pack(fill="x", padx=10)
        hdr.pack_propagate(False)

        for text, w in [("Time", 155), ("File", 200), ("Destination", 190), ("Status", 90), ("", 70)]:
            ctk.CTkLabel(hdr, text=text, font=("", 11, "bold"),
                          width=w, anchor="w").pack(side="left", padx=8, pady=4)

        # Scrollable log
        self._log = ctk.CTkScrollableFrame(self, corner_radius=0)
        self._log.pack(fill="both", expand=True, padx=10)

        # Footer row
        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(fill="x", padx=10, pady=(4, 8))
        ctk.CTkButton(
            foot, text="Clear Log", width=90,
            fg_color="transparent", border_width=1,
            command=self._clear,
        ).pack(side="right")

    # ── Public API ───────────────────────────────────────────────────────────

    def set_watching(self, is_watching: bool, folder: str = "") -> None:
        self._watching = is_watching
        if is_watching:
            self._dot.configure(text_color="#22C55E")
            self._toggle_btn.configure(text="Stop Watching")
            short = folder if len(folder) <= 60 else "…" + folder[-58:]
            self._status_lbl.configure(text=f"Watching: {short}")
        else:
            self._dot.configure(text_color="gray")
            self._toggle_btn.configure(text="Start Watching")
            self._status_lbl.configure(text="Not watching")

    def add_log(self, src: str, dest: str, status: str = "Copied", error: str = "") -> None:
        row = ctk.CTkFrame(self._log, fg_color="transparent", height=30)
        row.pack(fill="x")

        time_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        status_color = "#22C55E" if status == "Copied" else "#EF4444"
        display_dest = Path(dest).name if dest else (error[:40] if error else "—")

        for text, w, color in [
            (time_str,                  155, None),
            (Path(src).name[:30],       200, None),
            (display_dest[:35],         190, None),
            (status,                     90, status_color),
        ]:
            ctk.CTkLabel(
                row, text=text, width=w, anchor="w",
                text_color=color,
            ).pack(side="left", padx=8)

        # Preview button — only shown when destination file exists
        if dest and Path(dest).exists():
            ctk.CTkButton(
                row, text="Preview", width=68, height=22,
                font=("", 11),
                fg_color="transparent", border_width=1,
                command=lambda p=dest: _open_file(p),
            ).pack(side="left", padx=4)

        ctk.CTkFrame(self._log, height=1,
                     fg_color=("gray80", "gray28")).pack(fill="x")

    # ── Internal ─────────────────────────────────────────────────────────────

    def _toggle(self) -> None:
        if self._watching:
            self._watcher_stop()
        else:
            self._watcher_start()

    def _clear(self) -> None:
        for w in self._log.winfo_children():
            w.destroy()
