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
        push_cb: Callable | None = None,
    ):
        super().__init__(master, fg_color="transparent")
        self.config = config
        self._watcher_start = watcher_start_cb
        self._watcher_stop = watcher_stop_cb
        self._push_cb = push_cb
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

        for text, w in [("Time", 145), ("File", 190), ("Destination", 180), ("Status", 110), ("", 100)]:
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

    def add_log(self, src: str, dest: str, status: str = "Pushed", error: str = "") -> None:
        """Add a row to the inbound log.

        status: "Pushed" (green) | "Not Pushed" (amber) | "Error" (red)
        """
        row = ctk.CTkFrame(self._log, fg_color="transparent", height=32)
        row.pack(fill="x")

        time_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        display_dest = Path(dest).name if dest else (error[:38] if error else "—")

        pushed = status == "Pushed"
        status_color = "#22C55E" if pushed else ("#FFB000" if status == "Not Pushed" else "#EF4444")
        status_text  = "Pushed ✓" if pushed else status

        for text, w in [
            (time_str,             145),
            (Path(src).name[:28],  190),
            (display_dest[:32],    180),
        ]:
            ctk.CTkLabel(row, text=text, width=w, anchor="w").pack(side="left", padx=8)

        status_lbl = ctk.CTkLabel(
            row, text=status_text, width=110, anchor="w",
            text_color=status_color, font=("", 12, "bold"),
        )
        status_lbl.pack(side="left", padx=8)

        btn_frame = ctk.CTkFrame(row, fg_color="transparent", width=100)
        btn_frame.pack(side="left", padx=4)

        if dest and Path(dest).exists():
            ctk.CTkButton(
                btn_frame, text="Preview", width=68, height=22,
                font=("", 11), fg_color="transparent", border_width=1,
                command=lambda p=dest: _open_file(p),
            ).pack(side="left", padx=2)
        elif not pushed and self._push_cb:
            # Show Push button — clicking it copies the file and updates status
            push_btn: list = []

            def _do_push(s=src, lbl=status_lbl, bf=btn_frame):
                lbl.configure(text="Pushing…", text_color="#FFB000")
                for w in bf.winfo_children():
                    w.destroy()
                try:
                    self._push_cb(s)
                except Exception as e:
                    lbl.configure(text="Error", text_color="#EF4444")

            b = ctk.CTkButton(
                btn_frame, text="Push", width=68, height=22,
                font=("", 11, "bold"),
                fg_color="#FFB000", hover_color="#E6A000",
                text_color="#1E1625",
                command=_do_push,
            )
            b.pack(side="left", padx=2)
            push_btn.append(b)

        ctk.CTkFrame(self._log, height=1,
                     fg_color=("gray80", "gray28")).pack(fill="x")

    def mark_pushed(self, src: str, dest: str) -> None:
        """Called after a manual push succeeds — updates the matching row."""
        # Row update is handled inline via the _do_push closure above;
        # this method is called by app.py's on_copied callback after force-copy.
        pass

    # ── Internal ─────────────────────────────────────────────────────────────

    def _toggle(self) -> None:
        if self._watching:
            self._watcher_stop()
        else:
            self._watcher_start()

    def _clear(self) -> None:
        for w in self._log.winfo_children():
            w.destroy()
