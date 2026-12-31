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

        self.title(f"FaxBridge v{APP_VERSION}")
        self.geometry("1200x740")
        self.minsize(820, 580)

        self._watcher: FaxWatcher | None = None
        self._copier: FaxCopier | None = None
        self._winrx_monitor: WinRxMonitor | None = None
        self._sender = self._make_sender()
        self._status_poller: StatusPoller | None = None
        self._ringcentral_inbox = None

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

        # Start downloading RingCentral faxes, if turned on
        self.after(1200, self._sync_ringcentral_inbox)

        # Check for updates after 3 s (non-blocking)
        self.after(3000, self._check_update)

    # ── Layout ──────────────────────────────────────────────────────────────

    def _build(self) -> None:
        sidebar = ctk.CTkFrame(self, width=172, corner_radius=0, fg_color=BRAND_DARK)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        brand = ctk.CTkFrame(sidebar, fg_color="transparent")
        brand.pack(fill="x", padx=12, pady=24)
        from PIL import Image
        logo_path = Path(__file__).resolve().parent.parent / "assets" / "logomark.png"
        if logo_path.is_file():
            with Image.open(logo_path) as source:
                logo = ctk.CTkImage(source.convert("RGBA"), size=(40, 40))
            ctk.CTkLabel(brand, image=logo, text="").pack(side="left", padx=(0, 8))
        for label, size, color in (("FaxBridge", 20, "white"), ("PharmAid", 14, BRAND_PRIMARY)):
            ctk.CTkLabel(brand, text=label, height=20, font=("Segoe UI", size, "bold"),
                         text_color=color).pack(anchor="w")

        ctk.CTkLabel(sidebar, text=f"pharmaid.ca   ·   v{APP_VERSION}", text_color="#D4C8D5",
                     font=("Segoe UI", 12)).pack(side="bottom", pady=8)
        ctk.CTkButton(sidebar, text="Help", command=self._open_help, anchor="w",
                      fg_color="transparent", hover_color=BRAND_PLUM).pack(side="bottom", fill="x", padx=12)

        workspace = ctk.CTkFrame(self, corner_radius=0)
        workspace.pack(side="left", fill="both", expand=True)
        # Update banner (hidden until an update is found)
        self._update_bar = ctk.CTkFrame(workspace, height=36, corner_radius=0,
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

        self.content = ctk.CTkFrame(workspace, corner_radius=0)
        self.content.pack(fill="both", expand=True)
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(0, weight=1)
        self.pages = {}
        self.nav_buttons = {}
        for name in ("WinRx Inbound", "WinRx Outgoing", "WinRx Fax Status", "Send Fax", "Settings"):
            page = ctk.CTkFrame(self.content, corner_radius=0)
            page.grid(row=0, column=0, sticky="nsew")
            self.pages[name] = page
            button = ctk.CTkButton(sidebar, text=name, anchor="w", height=42, corner_radius=0, border_spacing=12,
                                   fg_color="transparent", hover_color=BRAND_PLUM, text_color="white",
                                   font=("Segoe UI", 15), command=lambda n=name: self.show_page(n))
            button.pack(fill="x", pady=1)
            self.nav_buttons[name] = button
        self.show_page("WinRx Inbound")

        self.fax_inbox_tab = FaxInboxTab(
            self.pages["WinRx Inbound"],
            self.config,
        )
        self.fax_inbox_tab.pack(fill="both", expand=True)

        # Warning shown only while RingCentral faxes can't be downloaded (packed on demand)
        self._rc_bar = ctk.CTkFrame(self.pages["WinRx Inbound"], corner_radius=8,
                                    fg_color=("#FEE2E2", "#4C1D1D"))
        ctk.CTkButton(self._rc_bar, text="Open settings", width=110, height=28,
                      command=self._open_fax_settings).pack(side="right", padx=10)
        self._rc_lbl = ctk.CTkLabel(
            self._rc_bar, text="", anchor="w", justify="left", wraplength=460,
            font=("Segoe UI", 12, "bold"), text_color=("#991B1B", "#FECACA"))
        self._rc_lbl.pack(side="left", padx=14, pady=8)

        self.winrx_tab = WinRxTab(
            self.pages["WinRx Outgoing"],
            self.config,
            monitor_start_cb=self._start_winrx_monitor,
            monitor_stop_cb=self._stop_winrx_monitor,
            retry_cb=self._retry_winrx_job,
        )
        self.winrx_tab.pack(fill="both", expand=True)

        self.outbound_tab = OutboundTab(
            self.pages["Send Fax"],
            self.config,
            self._sender,
        )
        self.outbound_tab.pack(fill="both", expand=True)

        self.send_log_tab = SendLogTab(
            self.pages["WinRx Fax Status"],
            self.config,
        )
        self.send_log_tab.pack(fill="both", expand=True)

        self.settings_tab = SettingsTab(
            self.pages["Settings"],
            self.config,
            save_callback=self._on_settings_saved,
        )
        self.settings_tab.pack(fill="both", expand=True)

        self.inbound_tab = InboundTab(
            self.settings_tab.inbound_host,
            self.config,
            watcher_start_cb=self._start_watching,
            watcher_stop_cb=self._stop_watching,
            push_cb=self._manual_push,
            scan_now_cb=self._scan_now,
        )
        self.inbound_tab.pack(fill="both", expand=True)

    # ── Watcher control ──────────────────────────────────────────────────────

    def show_page(self, name):
        self.pages[name].tkraise()
        for title, button in self.nav_buttons.items():
            active = title == name
            button.configure(fg_color=BRAND_PLUM if active else "transparent",
                             text_color=BRAND_PRIMARY if active else "white")

    def _make_copier(self) -> FaxCopier:
        def _on_copied(src: str, dest: str) -> None:
            self.after(0, self.inbound_tab.add_log, src, dest, "Pushed")
            # WinRx adds its own Fax Inbox row for files dropped in its fax folder.
            self.after(500, self.fax_inbox_tab.refresh)
            if getattr(self.config, "ocr_auto_trigger", False):
                self._auto_ocr(dest)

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
            on_log_changed=lambda: self.after(0, self.send_log_tab.refresh),
        )
        self._winrx_monitor.start()
        self.winrx_tab.set_running(True, folder)
        logger.info("WinRx monitor started on %s", folder)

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
        if self.config.outbound_method == "RingCentral/TELUS":
            from outbound.ringcentral import RingCentralSender
            return RingCentralSender(self.config)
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

    def _sync_ringcentral_inbox(self) -> None:
        """Start or stop downloading RingCentral faxes to match the settings."""
        if self._ringcentral_inbox:
            self._ringcentral_inbox.stop()
            self._ringcentral_inbox = None
        self._show_ringcentral_problem("")
        if not self.config.ringcentral_receive:
            return
        from inbound.ringcentral_inbox import RingCentralInbox
        self._ringcentral_inbox = RingCentralInbox(
            self.config,
            DATA_DIR,
            on_problem=lambda msg: self.after(0, self._show_ringcentral_problem, msg),
        )
        self._ringcentral_inbox.start()

    def _show_ringcentral_problem(self, problem: str) -> None:
        """Warn while received faxes can't be downloaded; an empty problem clears it."""
        if not problem:
            self._rc_bar.pack_forget()
            return
        if not self._rc_bar.winfo_manager():   # log each outage once
            self.inbound_tab.add_log("RingCentral", "", "Error", problem)
        self._rc_lbl.configure(
            text=f"Faxes from RingCentral are not arriving: {problem[:200]}\n"
                 "Check the TELUS app for new faxes.")
        self._rc_bar.pack(fill="x", padx=14, pady=(10, 0), before=self.fax_inbox_tab)

    def _open_fax_settings(self) -> None:
        self.show_page("Settings")
        self.settings_tab.pages.set("Outbound")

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
        """Open the eRx review dialog on the main thread and switch to WinRx Inbound."""
        self.show_page("WinRx Inbound")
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
        self._sync_ringcentral_inbox()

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
        self._update_bar.pack(fill="x", before=self.content)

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
