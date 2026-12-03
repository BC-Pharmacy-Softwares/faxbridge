"""Fax Inbox tab — shows received faxes from WINMAIL_RECEIVED with an in-app PDF viewer."""
import logging
import os
import subprocess
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import customtkinter as ctk
from tkinter import messagebox

from inbound.winrx_files import resolve_fax_path, sender_label
from ui.zoom import next_zoom

logger = logging.getLogger(__name__)

BRAND_AMBER  = "#FFB000"
BRAND_PLUM = "#49234F"


def _fmt_date(raw: str) -> str:
    """Normalise WinRx EntryDate varchar to a readable string."""
    raw = (raw or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%m/%d/%Y %H:%M:%S",
                "%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M",
                "%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d  %H:%M")
        except ValueError:
            pass
    return raw[:16] if raw else "—"


class FaxInboxTab(ctk.CTkFrame):
    """
    Left pane: list of received faxes from WINMAIL_RECEIVED.
    Right pane: multi-page PDF/TIF viewer rendered with PyMuPDF.
    """

    def __init__(self, master, config):
        super().__init__(master, fg_color="transparent")
        self.config = config
        self._rows: list[dict] = []          # current DB rows
        self._selected_id: Optional[int] = None
        self._page_index: int = 0
        self._placeholder = "Select a fax from the list to preview its pages."
        self._doc = None                     # fitz.Document or None
        self._zoom: Optional[int] = None     # None = fit whole page, else percent
        self._row_widgets: dict[int, ctk.CTkFrame] = {}  # id → row frame
        self._build()
        self.after(300, self.refresh)        # initial load

    # ── Layout ────────────────────────────────────────────────────────────────

    def _build(self) -> None:
        pane = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        pane.pack(fill="both", expand=True)
        list_frame = ctk.CTkFrame(pane, width=252, corner_radius=0, fg_color=("white", "gray15"))
        pane.grid_columnconfigure(0, weight=3, uniform="inbox")
        pane.grid_columnconfigure(1, weight=7, uniform="inbox")
        pane.grid_rowconfigure(0, weight=1)
        list_frame.grid(row=0, column=0, sticky="nsew")
        list_frame.pack_propagate(False)
        heading = ctk.CTkFrame(list_frame, fg_color="transparent")
        heading.pack(fill="x", padx=12, pady=(16, 4))
        ctk.CTkLabel(heading, text="WinRx Inbound", font=("Segoe UI", 20, "bold")).pack(side="left")
        self._unread_badge = ctk.CTkLabel(heading, text="", font=("Segoe UI", 12))
        actions = ctk.CTkFrame(list_frame, fg_color="transparent")
        actions.pack(fill="x", padx=12, pady=(4, 12))
        for label, command in (("Refresh", self.refresh), ("Mark all read", self._mark_all_read)):
            ctk.CTkButton(actions, text=label, command=command, width=78, height=32,
                          fg_color="transparent", border_width=1, border_color=("gray80", "gray40"),
                          text_color=("gray15", "gray85"), hover_color=("gray92", "gray25"),
                          font=("Segoe UI", 13)).pack(side="left", padx=(0, 8))

        self._list_scroll = ctk.CTkScrollableFrame(
            list_frame, fg_color="transparent", corner_radius=0)
        self._list_scroll.pack(fill="both", expand=True)

        self._list_empty = ctk.CTkLabel(
            self._list_scroll,
            text="No faxes found.\nClick Refresh to load.",
            font=("Segoe UI", 11), text_color="gray50",
        )
        self._list_empty.pack(expand=True, pady=30)

        # ── RIGHT: viewer ─────────────────────────────────────────────────────
        viewer_frame = ctk.CTkFrame(pane, corner_radius=10,
                                     fg_color=("white", "gray17"),
                                     border_width=1, border_color=("gray80", "gray30"))
        viewer_frame.grid(row=0, column=1, sticky="nsew")

        # viewer toolbar
        vtb = ctk.CTkFrame(viewer_frame, fg_color=("gray95", "gray20"),
                            corner_radius=0, height=38)
        vtb.pack(side="bottom", fill="x")
        vtb.pack_propagate(False)

        self._prev_btn = ctk.CTkButton(
            vtb, text="◀", width=32, height=28, font=("Segoe UI", 13),
            fg_color="transparent", text_color=("gray30", "gray70"),
            hover_color=("gray80", "gray30"), command=self._prev_page,
        )
        self._prev_btn.pack(side="left", padx=(8, 2), pady=4)

        self._page_lbl = ctk.CTkLabel(
            vtb, text="—", width=80, font=("Segoe UI", 11), text_color="gray50")
        self._page_lbl.pack(side="left", padx=4)

        self._next_btn = ctk.CTkButton(
            vtb, text="▶", width=32, height=28, font=("Segoe UI", 13),
            fg_color="transparent", text_color=("gray30", "gray70"),
            hover_color=("gray80", "gray30"), command=self._next_page,
        )
        self._next_btn.pack(side="left", padx=(2, 8))

        zoom_btn = dict(width=28, height=28, font=("Segoe UI", 13),
                        fg_color="transparent", text_color=("gray30", "gray70"),
                        hover_color=("gray80", "gray30"))
        ctk.CTkButton(vtb, text="−", command=self._zoom_out, **zoom_btn).pack(side="left")
        self._zoom_lbl = ctk.CTkLabel(vtb, text="Fit", width=44, font=("Segoe UI", 11),
                                      text_color=("gray30", "gray70"))
        self._zoom_lbl.pack(side="left")
        ctk.CTkButton(vtb, text="+", command=self._zoom_in, **zoom_btn).pack(side="left")
        ctk.CTkButton(
            vtb, text="Fit", width=40, height=26, font=("Segoe UI", 11),
            fg_color="transparent", border_width=1, border_color=("gray70", "gray50"),
            text_color=("gray30", "gray70"), hover_color=("gray88", "gray25"),
            corner_radius=6, command=self._zoom_fit,
        ).pack(side="left", padx=(4, 8))

        header = ctk.CTkFrame(viewer_frame, fg_color="transparent")
        header.pack(fill="x", padx=12, pady=8)
        self._viewer_info = ctk.CTkLabel(header, text="Select a fax", anchor="w",
                                         font=("Segoe UI", 18, "bold"))
        self._ocr_erx_btn = ctk.CTkButton(header, text="OCR → eRx", width=108, height=32,
                                          fg_color=BRAND_PLUM, hover_color="#693365",
                                          command=self._ocr_to_erx)
        self._ocr_erx_btn.pack(side="right")
        self._open_ext_btn = ctk.CTkButton(header, text="Open in viewer", width=110, height=32,
                                           fg_color="transparent", border_width=1,
                                           text_color=(BRAND_PLUM, "gray85"), hover_color=("gray92", "gray25"),
                                           command=self._open_external)
        self._open_ext_btn.pack(side="right", padx=8)
        self._viewer_info.pack(side="left", fill="x", expand=True)

        # Canvas for PDF page rendering, scrollable when zoomed in
        import tkinter as tk
        canvas_box = ctk.CTkFrame(viewer_frame, fg_color="transparent", corner_radius=0)
        canvas_box.pack(fill="both", expand=True)
        canvas_box.grid_rowconfigure(0, weight=1)
        canvas_box.grid_columnconfigure(0, weight=1)
        self._canvas = tk.Canvas(
            canvas_box, bg="#F5F0F7" if ctk.get_appearance_mode() == "Light" else "#262029", highlightthickness=0, cursor="fleur")
        self._canvas.grid(row=0, column=0, sticky="nsew")
        vbar = ctk.CTkScrollbar(canvas_box, orientation="vertical", command=self._canvas.yview)
        vbar.grid(row=0, column=1, sticky="ns")
        hbar = ctk.CTkScrollbar(canvas_box, orientation="horizontal", command=self._canvas.xview)
        hbar.grid(row=1, column=0, sticky="ew")
        self._canvas.configure(yscrollcommand=vbar.set, xscrollcommand=hbar.set)
        self._canvas.bind("<Configure>", lambda e: self._redraw())
        self._canvas.bind("<MouseWheel>", self._on_wheel)
        self._canvas.bind("<Shift-MouseWheel>", lambda e: self._on_wheel(e, horizontal=True))
        self._canvas.bind("<Control-MouseWheel>", self._on_ctrl_wheel)
        self._canvas.bind("<ButtonPress-1>", lambda e: self._canvas.scan_mark(e.x, e.y))
        self._canvas.bind("<B1-Motion>", lambda e: self._canvas.scan_dragto(e.x, e.y, gain=1))
        self._canvas_img = None   # keep reference to avoid GC

    # ── Public API ────────────────────────────────────────────────────────────

    def refresh(self) -> None:
        """Reload inbox from DB in a background thread."""
        def _load():
            from db.winrx import get_received_faxes
            rows = get_received_faxes(self.config)
            self.after(0, self._populate, rows)
        threading.Thread(target=_load, daemon=True).start()

    # ── List population ───────────────────────────────────────────────────────

    def _populate(self, rows: list[dict]) -> None:
        self._rows = rows

        # Clear existing list rows
        for w in self._list_scroll.winfo_children():
            w.destroy()
        self._row_widgets.clear()

        if not rows:
            self._list_empty = ctk.CTkLabel(
                self._list_scroll,
                text="No faxes found.\nClick Refresh to load.",
                font=("Segoe UI", 11), text_color="gray50",
            )
            self._list_empty.pack(expand=True, pady=30)
            self._update_unread_badge(0)
            return

        previous_day = None
        today = datetime.now().date()
        unread_count = 0
        for i, row in enumerate(rows):
            fax_id = row.get("ID", i)
            unread  = int(row.get("Unread") or 0)
            if unread:
                unread_count += 1
            stamp = _fmt_date(str(row.get("EntryDate") or ""))
            day, _, time = stamp.partition("  ")
            if day != previous_day:
                group = {today.isoformat(): "Today", (today - timedelta(days=1)).isoformat(): "Yesterday"}.get(day, day)
                ctk.CTkLabel(self._list_scroll, text=group, anchor="w",
                             font=("Segoe UI", 14, "bold")).pack(fill="x", padx=10, pady=(12, 4))
                previous_day = day
            self._add_list_row(fax_id, row, time, unread)

        self._update_unread_badge(unread_count)

    def _add_list_row(self, fax_id: int, row: dict, time: str, unread: int) -> None:
        selected = fax_id == self._selected_id
        frame = ctk.CTkFrame(self._list_scroll, corner_radius=0, cursor="hand2",
                             fg_color=("#FFF0C2", "#3a2a10") if selected else ("white", "gray15"))
        frame.pack(fill="x")
        marker = ctk.CTkLabel(frame, width=14, text="●" if unread else "", text_color=BRAND_AMBER)
        marker.pack(side="left", padx=(4, 0))
        pages = str(row.get("PAGES") or "").strip()
        ctk.CTkLabel(frame, text=sender_label(row), height=24, anchor="w",
                     font=("Segoe UI", 15, "bold" if unread else "normal")).pack(fill="x", pady=(6, 0))
        count = ""
        if pages.isdecimal() and int(pages) > 0:
            count = f"{pages} page" if pages == "1" else f"{pages} pages"
        ctk.CTkLabel(frame, text=" · ".join(filter(None, (time, count))), height=20,
                     anchor="w", font=("Segoe UI", 13)).pack(fill="x", pady=(0, 6))

        sep = ctk.CTkFrame(self._list_scroll, height=1,
                           fg_color=("gray84", "gray25"), corner_radius=0)
        sep.pack(fill="x")

        self._row_widgets[fax_id] = frame
        frame.bind("<Button-1>", lambda e, fid=fax_id: self._select(fid))
        for child in frame.winfo_children():
            child.bind("<Button-1>", lambda e, fid=fax_id: self._select(fid))

    def _update_unread_badge(self, count: int) -> None:
        if count > 0:
            self._unread_badge.configure(text=f"{count} unread")
            self._unread_badge.pack(side="left", padx=(6, 0))
        else:
            self._unread_badge.pack_forget()

    # ── Row selection & viewer ────────────────────────────────────────────────

    def _select(self, fax_id: int) -> None:
        # Highlight selected row
        for fid, frame in self._row_widgets.items():
            frame.configure(fg_color=("#FFF0C2", "#3a2a10") if fid == fax_id
                            else ("white", "gray15"))

        self._selected_id = fax_id
        row = next((r for r in self._rows if r.get("ID") == fax_id), None)
        if not row:
            return

        # Mark as read
        unread = int(row.get("Unread") or 0)
        if unread:
            row["Unread"] = 0
            threading.Thread(
                target=self._do_mark_read, args=(fax_id,), daemon=True).start()

        self._viewer_info.configure(text=sender_label(row))
        self._load_document(row)

    def _do_mark_read(self, fax_id: int) -> None:
        from db.winrx import mark_read
        mark_read(self.config, fax_id)
        self.after(0, self.refresh)

    def _fax_path(self, row: dict) -> Optional[Path]:
        return resolve_fax_path(str(row.get("FILENAME") or ""),
                                getattr(self.config, "winrx_fax_folder", ""),
                                getattr(self.config, "winrx_pdf_folder", ""))

    def _load_document(self, row: dict) -> None:
        self._doc = None
        self._page_index = 0
        self._zoom = None
        filename = str(row.get("FILENAME") or "")

        if not filename:
            self._show_placeholder("No file path recorded for this fax.")
            return
        path = self._fax_path(row)
        if path is None:
            self._show_placeholder(
                f"File not found:\n{filename}\n\n"
                f"Check the WinRx PDF Folder in Settings → Inbound.")
            return

        try:
            import fitz  # PyMuPDF
            self._doc = fitz.open(str(path))
        except Exception as e:
            self._show_placeholder(f"Cannot open file:\n{e}")
            return

        self._redraw()

    def _show_placeholder(self, msg: str) -> None:
        self._placeholder = msg
        self._canvas.delete("all")
        w = self._canvas.winfo_width() or 400
        h = self._canvas.winfo_height() or 500
        self._canvas.configure(scrollregion=(0, 0, w, h))
        self._canvas.xview_moveto(0)
        self._canvas.yview_moveto(0)
        self._canvas.create_text(w // 2, h // 2, text=msg,
                                  fill="gray50", font=("Segoe UI", 11),
                                  justify="center")
        self._page_lbl.configure(text="—")

    # ── Zoom ──────────────────────────────────────────────────────────────────

    def _zoom_in(self) -> None:
        if self._doc:
            self._zoom = next_zoom(self._current_percent(), +1)
            self._redraw()

    def _zoom_out(self) -> None:
        if self._doc:
            self._zoom = next_zoom(self._current_percent(), -1)
            self._redraw()

    def _zoom_fit(self) -> None:
        if self._doc:
            self._zoom = None
            self._redraw()

    def _current_percent(self) -> float:
        return self._scale_for_page(self._doc[self._page_index]) * 72 / 96 * 100

    def _scale_for_page(self, page) -> float:
        if self._zoom is None:
            w = max(self._canvas.winfo_width(), 100)
            h = max(self._canvas.winfo_height(), 100)
            return min(w / page.rect.width, h / page.rect.height)
        return self._zoom / 100 * 96 / 72

    def _on_wheel(self, event, horizontal: bool = False) -> None:
        steps = -1 if event.delta > 0 else 1
        if horizontal:
            self._canvas.xview_scroll(steps * 3, "units")
        else:
            self._canvas.yview_scroll(steps * 3, "units")

    def _on_ctrl_wheel(self, event) -> None:
        self._zoom_in() if event.delta > 0 else self._zoom_out()

    # ── PDF page rendering ────────────────────────────────────────────────────

    def _redraw(self) -> None:
        if not self._doc:
            self._show_placeholder(self._placeholder)
            return
        self._canvas.delete("all")

        w = max(self._canvas.winfo_width(), 100)
        h = max(self._canvas.winfo_height(), 100)

        page = self._doc[self._page_index]
        scale = self._scale_for_page(page)
        mat = __import__("fitz").Matrix(scale, scale)
        pix = page.get_pixmap(matrix=mat, alpha=False)

        from PIL import Image, ImageTk
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        self._canvas_img = ImageTk.PhotoImage(img)

        # Centre the page when it is smaller than the panel; scroll when larger
        x = max(0, (w - pix.width) // 2)
        y = max(0, (h - pix.height) // 2)
        self._canvas.create_image(x, y, anchor="nw", image=self._canvas_img)
        self._canvas.configure(scrollregion=(0, 0, max(w, pix.width), max(h, pix.height)))
        self._zoom_lbl.configure(
            text="Fit" if self._zoom is None else f"{self._zoom}%")

        total = self._doc.page_count
        self._page_lbl.configure(
            text=f"Page {self._page_index + 1} / {total}",
            text_color=("gray30", "gray70"),
        )
        self._prev_btn.configure(state="normal" if self._page_index > 0 else "disabled")
        self._next_btn.configure(
            state="normal" if self._page_index < total - 1 else "disabled")

    def _prev_page(self) -> None:
        if self._doc and self._page_index > 0:
            self._page_index -= 1
            self._redraw()
            self._canvas.yview_moveto(0)

    def _next_page(self) -> None:
        if self._doc and self._page_index < self._doc.page_count - 1:
            self._page_index += 1
            self._redraw()
            self._canvas.yview_moveto(0)

    def _open_external(self) -> None:
        row = next((r for r in self._rows if r.get("ID") == self._selected_id), None)
        if not row:
            return
        found = self._fax_path(row)
        if found is None:
            messagebox.showwarning("File not found",
                                   f"Cannot find:\n{row.get('FILENAME') or ''}")
            return
        path = str(found)
        try:
            if sys.platform == "win32":
                os.startfile(path)
            elif sys.platform == "darwin":
                subprocess.call(["open", path])
            else:
                subprocess.call(["xdg-open", path])
        except Exception as e:
            messagebox.showerror("Error", str(e))

    # ── OCR → eRx ────────────────────────────────────────────────────────────

    def _ocr_to_erx(self) -> None:
        """Run OCR on the selected fax and open the eRx review dialog."""
        row = next((r for r in self._rows if r.get("ID") == self._selected_id), None)
        if not row:
            messagebox.showwarning("No Fax Selected",
                                   "Please select a fax from the list first.")
            return

        found = self._fax_path(row)
        if found is None:
            messagebox.showwarning("File Not Found",
                                   f"Cannot find fax file:\n{row.get('FILENAME') or ''}")
            return
        path_str = str(found)

        # Show spinner-style label while OCR runs in background
        self._ocr_erx_btn.configure(text="⏳ Running…", state="disabled")

        def _run():
            from pathlib import Path as _Path
            from ocr.engine import extract_text
            from ocr.parser import parse_prescription
            fax_path = _Path(path_str)
            text, method = extract_text(fax_path)
            fields = parse_prescription(text, config=self.config)
            fields["note"] = f"Fax OCR via {method}: {fax_path.name}"
            self.after(0, self._show_erx_dialog, fields, path_str)

        threading.Thread(target=_run, daemon=True).start()

    def _show_erx_dialog(self, fields: dict, fax_path: str) -> None:
        """Restore button and open the review dialog on the main thread."""
        self._ocr_erx_btn.configure(text="OCR → eRx", state="normal")
        from ui.dialogs.erx_review import ErxReviewDialog
        ErxReviewDialog(self, self.config, fields, fax_path=fax_path)

    # ── Mark all read ─────────────────────────────────────────────────────────

    def _mark_all_read(self) -> None:
        unread_ids = [r["ID"] for r in self._rows if int(r.get("Unread") or 0)]
        if not unread_ids:
            return

        def _run():
            from db.winrx import mark_read
            for fid in unread_ids:
                mark_read(self.config, fid)
            self.after(0, self.refresh)

        threading.Thread(target=_run, daemon=True).start()
