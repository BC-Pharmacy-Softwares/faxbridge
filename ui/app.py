import os
import logging
import threading
import webbrowser
from pathlib import Path

import customtkinter as ctk

from ui.tabs.inbound_tab import InboundTab
from ui.tabs.outbound_tab import OutboundTab
from ui.tabs.settings_tab import SettingsTab
from ui.tabs.winrx_tab import WinRxTab
from ui.tabs.fax_inbox_tab import FaxInboxTab
from ui.tabs.send_log_tab import SendLogTab
from inbound.watcher import FaxWatcher
from inbound.copier import FaxCopier
from outbound.sender import FaxSender
from outbound.srfax import SRFaxSender
from outbound.winrx_monitor import WinRxMonitor
from outbound.status_poller import StatusPoller
import updater
from version import __version__ as APP_VERSION

ctk.set_appearance_mode("system")
ctk.set_default_color_theme("blue")

# PharmAid brand palette
BRAND_PRIMARY   = "#FFB000"   # Amber gold
BRAND_DARK      = "#1E1625"   # Aubergine
BRAND_PLUM      = "#49234F"   # Rich plum
BRAND_MAGENTA   = "#873D70"   # Magenta
BRAND_LIGHT     = "#F5F0F7"   # Off-white

logger = logging.getLogger(__name__)

DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / "FaxBridge"


class FaxBridgeApp(ctk.CTk):
    def __init__(self, config):
        super().__init__()
        self.config = config
        DATA_DIR.mkdir(parents=True, exist_ok=True)

        self.title("FaxBridge")
        self.geometry("980x670")
        self.minsize(820, 580)

        self._watcher: FaxWatcher | None = None
        self._copier: FaxCopier | None = None
        self._winrx_monitor: WinRxMonitor | None = None
        self._sender = self._make_sender()
        self._status_poller: StatusPoller | None = None

        self._build()

        # Auto-start inbound watcher
        if (
            config.fax_receive_folder
            and config.winrx_fax_folder
            and config.auto_copy_inbound
        ):
            self.after(600, self._start_watching)

        # Auto-start WinRx outgoing monitor
        if (
            getattr(config, "outgoing_fax_folder", "")
            and getattr(config, "auto_monitor_outgoing", True)
        ):
            self.after(800, self._start_winrx_monitor)

        # Start SRFax status poller
        if config.outbound_method in ("srfax", "SRFax"):
            self.after(1000, self._start_status_poller)

        # Check for updates after 3 s (non-blocking)
        self.after(3000, self._check_update)

    # ── Layout ──────────────────────────────────────────────────────────────

    def _build(self) -> None:
        # App header — PharmAid brand bar
        hdr = ctk.CTkFrame(self, height=56, corner_radius=0,
                            fg_color=BRAND_DARK)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)

        # Brand mark — load logomark image, fall back to text
        logo_widget = None
        try:
            from PIL import Image as PILImage
            import customtkinter as _ctk
            _lm_path = Path(__file__).parent.parent / "assets" / "logomark.png"
            if _lm_path.exists():
                _img = PILImage.open(_lm_path).convert("RGBA").resize((36, 36), PILImage.LANCZOS)
                _ctk_img = _ctk.CTkImage(light_image=_img, dark_image=_img, size=(36, 36))
                logo_widget = ctk.CTkLabel(hdr, image=_ctk_img, text="")
        except Exception:
            pass
        if logo_widget:
            logo_widget.pack(side="left", padx=(12, 4), pady=10)
        else:
            ctk.CTkLabel(
                hdr, text="R",
                font=("Georgia", 22, "bold"),
                text_color=BRAND_PRIMARY,
            ).pack(side="left", padx=(16, 4), pady=10)

        ctk.CTkLabel(
            hdr, text="PharmAid",
            font=("", 18, "bold"),
            text_color="white",
        ).pack(side="left", padx=(0, 12), pady=10)

        ctk.CTkFrame(hdr, width=1, fg_color="#444060").pack(
            side="left", fill="y", pady=14)

        ctk.CTkLabel(
            hdr, text="FaxBridge",
            font=("", 13),
            text_color=BRAND_PRIMARY,
        ).pack(side="left", padx=12, pady=10)

        ctk.CTkLabel(
            hdr, text="pharmaid.ca",
            font=("", 10),
            text_color="#877aa0",
            cursor="hand2",
        ).pack(side="right", padx=16, pady=10)

        ctk.CTkButton(
            hdr, text="? Help",
            width=64, height=28,
            font=("", 10),
            fg_color="transparent",
            border_width=1, border_color="#444060",
            text_color="#877aa0",
            hover_color="#2a1e35",
            corner_radius=6,
            cursor="hand2",
            command=self._open_help,
        ).pack(side="right", padx=(0, 8), pady=14)

        # Update banner (hidden until an update is found)
        self._update_bar = ctk.CTkFrame(self, height=36, corner_radius=0,
                                         fg_color=BRAND_PRIMARY)
        self._update_bar.pack_propagate(False)
        # (not packed yet — shown only when update available)

        ctk.CTkLabel(
            self._update_bar,
            text="",
            font=("", 12, "bold"),
            text_color=BRAND_DARK,
        ).pack(side="left", padx=16)
        self._update_lbl = self._update_bar.winfo_children()[-1]

        ctk.CTkButton(
            self._update_bar,
            text="Download Update",
            height=26, width=140,
            font=("", 11, "bold"),
            fg_color=BRAND_DARK, hover_color=BRAND_PLUM,
            text_color="white",
            command=self._open_releases,
        ).pack(side="right", padx=12, pady=4)

        ctk.CTkButton(
            self._update_bar, text="✕", width=26, height=26,
            font=("", 11), fg_color="transparent",
            text_color=BRAND_DARK,
            command=lambda: self._update_bar.pack_forget(),
        ).pack(side="right", pady=4)

        # Tab view
        self.tabs = ctk.CTkTabview(self)
        self.tabs.pack(fill="both", expand=True, padx=12, pady=12)

        for name in ("Fax Inbox", "Inbound", "WinRx Outgoing",
                      "Send Fax", "Send Log", "Settings"):
            self.tabs.add(name)

        self.fax_inbox_tab = FaxInboxTab(
            self.tabs.tab("Fax Inbox"),
            self.config,
        )
        self.fax_inbox_tab.pack(fill="both", expand=True)

        self.inbound_tab = InboundTab(
            self.tabs.tab("Inbound"),
            self.config,
            watcher_start_cb=self._start_watching,
            watcher_stop_cb=self._stop_watching,
            push_cb=self._manual_push,
            scan_now_cb=self._scan_now,
        )
        self.inbound_tab.pack(fill="both", expand=True)

        self.winrx_tab = WinRxTab(
            self.tabs.tab("WinRx Outgoing"),
            self.config,
            monitor_start_cb=self._start_winrx_monitor,
            monitor_stop_cb=self._stop_winrx_monitor,
            retry_cb=self._retry_winrx_job,
        )
        self.winrx_tab.pack(fill="both", expand=True)

        self.outbound_tab = OutboundTab(
            self.tabs.tab("Send Fax"),
            self.config,
            self._sender,
        )
        self.outbound_tab.pack(fill="both", expand=True)

        self.send_log_tab = SendLogTab(
            self.tabs.tab("Send Log"),
            self.config,
        )
        self.send_log_tab.pack(fill="both", expand=True)

        self.settings_tab = SettingsTab(
            self.tabs.tab("Settings"),
            self.config,
            save_callback=self._on_settings_saved,
        )
        self.settings_tab.pack(fill="both", expand=True)

    # ── Watcher control ──────────────────────────────────────────────────────

    def _make_copier(self) -> FaxCopier:
        def _on_copied(src: str, dest: str) -> None:
            self.after(0, self.inbound_tab.add_log, src, dest, "Pushed")
            # Insert into WINMAIL_RECEIVED, refresh Fax Inbox, and optionally
            # auto-run OCR and open the eRx review dialog.
            import threading
            def _insert():
                from db.winrx import insert_received_fax
                insert_received_fax(self.config, dest)
                self.after(0, self.fax_inbox_tab.refresh)
                if getattr(self.config, "ocr_auto_trigger", False):
                    self._auto_ocr(dest)
            threading.Thread(target=_insert, daemon=True).start()

        copier = FaxCopier(
            winrx_fax_folder=self.config.winrx_fax_folder,
            data_dir=DATA_DIR,
            on_copied=_on_copied,
            on_error=lambda src, err: self.after(
                0, self.inbound_tab.add_log, src, "", "Not Pushed", err),
            save_format=getattr(self.config, "save_format", "original"),
        )
        self._copier = copier
        return copier

    def _manual_push(self, src: str) -> None:
        """Push a specific inbound file to WinRx on demand (called from Push button)."""
        import threading
        from pathlib import Path as _Path

        def _run():
            if not self._copier:
                # Build a one-shot copier using current config
                copier = FaxCopier(
                    winrx_fax_folder=self.config.winrx_fax_folder,
                    data_dir=DATA_DIR,
                    save_format=getattr(self.config, "save_format", "original"),
                )
            else:
                copier = self._copier
            copier.copy(_Path(src), force=True)

        threading.Thread(target=_run, daemon=True).start()

    def _scan_now(self) -> None:
        """Manually scan the inbound folder and process any unprocessed files."""
        import threading
        from pathlib import Path as _Path
        folder = self.config.fax_receive_folder
        if not folder:
            from tkinter import messagebox
            messagebox.showwarning("Settings Required",
                                   "Set the Inbound Fax Folder in Settings first.")
            return

        def _run():
            extensions = {".pdf", ".tif", ".tiff"}
            try:
                paths = sorted(_Path(folder).iterdir())
            except Exception as e:
                self.after(0, lambda: __import__("tkinter.messagebox",
                           fromlist=["messagebox"]).messagebox.showerror(
                           "Scan Error", str(e)))
                return
            if not self._copier:
                copier = self._make_copier()
            else:
                copier = self._copier
            found = 0
            for p in paths:
                if p.is_file() and p.suffix.lower() in extensions:
                    copier.copy(p, force=False)
                    found += 1
            if found == 0:
                self.after(0, self.inbound_tab.add_log,
                           folder, "", "No new files", "")
            else:
                self.after(500, self.fax_inbox_tab.refresh)

        threading.Thread(target=_run, daemon=True).start()

    def _start_watching(self) -> None:
        from tkinter import messagebox

        if not self.config.fax_receive_folder:
            messagebox.showwarning(
                "Settings Required",
                "Set the Brother inbound fax folder in Settings first.",
            )
            return
        if not self.config.winrx_fax_folder:
            messagebox.showwarning(
                "Settings Required",
                "Set the WinRx fax folder in Settings first.",
            )
            return

        copier = self._make_copier()

        if self._watcher:
            self._watcher.restart(self.config.fax_receive_folder, copier)
        else:
            self._watcher = FaxWatcher(self.config.fax_receive_folder, copier)
            self._watcher.start()

        self.inbound_tab.set_watching(True, self.config.fax_receive_folder)
        logger.info("Started watching %s", self.config.fax_receive_folder)

    def _stop_watching(self) -> None:
        if self._watcher:
            self._watcher.stop()
        self.inbound_tab.set_watching(False)
        logger.info("Stopped watching")

    def _start_winrx_monitor(self) -> None:
        folder = getattr(self.config, "outgoing_fax_folder", "")
        if not folder:
            return
        if self._winrx_monitor:
            self._winrx_monitor.stop()
        self._winrx_monitor = WinRxMonitor(
            folder=folder,
            config=self.config,
            on_sent=lambda job: self.after(0, self.winrx_tab.add_sent, job),
            on_failed=lambda job, err: self.after(0, self.winrx_tab.add_failed, job, err),
            on_progress=lambda job, state, detail: self.after(
                0, self.winrx_tab.set_job_status, job, state, detail),
        )
        self._winrx_monitor.start()
        self.winrx_tab.set_running(True, folder)
        logger.info("WinRx monitor started on %s", folder)
        threading.Thread(
            target=self._winrx_monitor.load_history,
            daemon=True,
            name="winrx-history-loader",
        ).start()

    def _retry_winrx_job(self, job) -> None:
        if self._winrx_monitor:
            self._winrx_monitor.retry_failed(job)
        else:
            from outbound.winrx_monitor import _move_job
            _move_job(job, Path(self.config.outgoing_fax_folder))

    def _stop_winrx_monitor(self) -> None:
        if self._winrx_monitor:
            self._winrx_monitor.stop()
        self.winrx_tab.set_running(False)
        logger.info("WinRx monitor stopped")

    def _make_sender(self):
        if self.config.outbound_method in ("srfax", "SRFax"):
            sender = SRFaxSender(self.config)
            # Patch send() to track the queue ID in the status poller
            _orig_send = sender.send

            def _patched_send(to_name, to_fax, **kwargs):
                on_done_orig = kwargs.pop("on_done", None)

                def _on_done(ok, msg):
                    if ok and self._status_poller:
                        # msg is "Queued (ID <id>)" — extract the ID
                        import re
                        m = re.search(r"ID\s+(\S+)", msg)
                        if m:
                            self._status_poller.track(m.group(1))
                    if on_done_orig:
                        on_done_orig(ok, msg)

                _orig_send(to_name, to_fax, on_done=_on_done, **kwargs)

            sender.send = _patched_send
            return sender
        if self.config.outbound_method in ("modem", "Windows Fax"):
            from outbound.modem import ModemSender
            return ModemSender(self.config)
        if self.config.outbound_method in ("voip", "VoIP"):
            from outbound.voip import VoIPFaxSender
            return VoIPFaxSender(self.config)
        # "Printer" and legacy "brother"/"winfax" values all use the printer sender
        from outbound.winfax import WinFaxSender
        return WinFaxSender(self.config)

    def _start_status_poller(self) -> None:
        if self._status_poller:
            self._status_poller.stop()
        self._status_poller = StatusPoller(
            self.config,
            on_status=lambda sid, st: self.after(
                0, self.send_log_tab.update_srfax_status, sid, st),
        )
        self._status_poller.start()

    def _auto_ocr(self, file_path: str) -> None:
        """Run OCR on a newly received fax and open the eRx review dialog.
        Called from a background thread; schedules UI work on the main thread.
        """
        import threading
        from pathlib import Path as _Path

        def _run():
            try:
                from ocr.engine import extract_text
                from ocr.parser import parse_prescription
                text, method = extract_text(_Path(file_path))
                fields = parse_prescription(text, config=self.config)
                fields.setdefault("note", f"Auto-OCR ({method}): {_Path(file_path).name}")
                self.after(0, self._open_erx_review, fields, file_path)
            except Exception as e:
                logger.warning("Auto-OCR failed for %s: %s", file_path, e)

        threading.Thread(target=_run, daemon=True, name="auto-ocr").start()

    def _open_erx_review(self, fields: dict, fax_path: str) -> None:
        """Open the eRx review dialog on the main thread and switch to Fax Inbox."""
        self.tabs.set("Fax Inbox")
        from ui.dialogs.erx_review import ErxReviewDialog
        ErxReviewDialog(self, self.config, fields, fax_path=fax_path)

    def _on_settings_saved(self) -> None:
        self._sender = self._make_sender()
        self.outbound_tab.sender = self._sender
        # Restart watcher whenever inbound tab shows it as active,
        # regardless of whether the underlying thread is still alive
        if self.inbound_tab._watching:
            self._start_watching()
        if self.winrx_tab._running:
            self._start_winrx_monitor()
        # Start or stop status poller depending on current outbound method
        if self.config.outbound_method in ("srfax", "SRFax"):
            self._start_status_poller()
        elif self._status_poller:
            self._status_poller.stop()
            self._status_poller = None

    # ── Update check ─────────────────────────────────────────────────────────

    def _check_update(self) -> None:
        def _on_result(available: bool, version: str, url: str) -> None:
            if available:
                self.after(0, self._show_update_banner, version, url)
        updater.check_async(_on_result)

    def _show_update_banner(self, version: str, url: str) -> None:
        self._update_url = url
        self._update_lbl.configure(
            text=f"FaxBridge {version} is available — you have {APP_VERSION}"
        )
        self._update_bar.pack(fill="x", after=self.winfo_children()[0])

    def _open_releases(self) -> None:
        url = getattr(self, "_update_url", updater.RELEASES_URL)
        webbrowser.open(url)

    def _open_help(self) -> None:
        from version import GITHUB_REPO
        webbrowser.open(f"https://github.com/{GITHUB_REPO}#readme")

    # ── Window protocol ──────────────────────────────────────────────────────

    def on_close(self) -> None:
        """Hide to tray instead of quitting."""
        self.withdraw()
