import subprocess
import sys
import threading
import webbrowser
import customtkinter as ctk
from tkinter import filedialog, messagebox
from typing import Callable, Optional


class SettingsTab(ctk.CTkScrollableFrame):
    def __init__(self, master, config, save_callback: Optional[Callable] = None):
        super().__init__(master)
        self.config = config
        self._save_cb = save_callback
        self._vars: dict[str, ctk.StringVar | ctk.BooleanVar] = {}
        self._build()

    # ── Layout ──────────────────────────────────────────────────────────────

    def _build(self) -> None:
        self._section_inbound()
        self._section_winrx()
        self._section_ocr()
        self._section_outbound()
        self._section_voip()
        self._section_modem()
        self._section_brother()
        self._section_company()

        # Save button
        ctk.CTkButton(
            self, text="Save Settings", height=40,
            font=("", 13, "bold"),
            fg_color="#FFB000", hover_color="#E6A000",
            text_color="#1E1625",
            command=self._save,
        ).pack(fill="x", padx=6, pady=(16, 8))

    def _section_inbound(self) -> None:
        self._header("INBOUND")
        f = self._card()
        self._field(f, "Inbound Fax Folder", "fax_receive_folder",
                    r"C:\Users\User\Documents\Brother\Received", browse="folder", row=0)
        self._field(f, "WinRx Fax Folder", "winrx_fax_folder",
                    r"C:\WinRx\FaxIn", browse="folder", row=1)

        # Save format selector
        ctk.CTkLabel(f, text="Save Format", width=170, anchor="w").grid(
            row=2, column=0, padx=(10, 4), pady=7, sticky="w")
        self._vars["save_format"] = ctk.StringVar(
            value=getattr(self.config, "save_format", "original"))
        ctk.CTkOptionMenu(
            f, variable=self._vars["save_format"],
            values=["original", "pdf", "tif"],
            width=160,
        ).grid(row=2, column=1, padx=(0, 10), pady=7, sticky="w")

        # Auto-copy toggle
        self._vars["auto_copy_inbound"] = ctk.BooleanVar(
            value=self.config.auto_copy_inbound)
        ctk.CTkCheckBox(
            f, text="Auto-copy on startup if folders are set",
            variable=self._vars["auto_copy_inbound"],
        ).grid(row=3, column=0, columnspan=3, padx=10, pady=(4, 10), sticky="w")

    def _section_winrx(self) -> None:
        self._header("WINRX  (SQL Server + outgoing fax jobs)")
        f = self._card()
        self._field(f, "SQL Server", "sql_server",
                    r"SERVERNAME\SQLEXPRESS", row=0)
        self._field(f, "Database", "sql_database",
                    "winrxdata", row=1)
        self._field(f, "Outgoing Fax Jobs Folder", "outgoing_fax_folder",
                    r"D:\WinRX\pdf\FAXES\Outgoing Fax", browse="folder", row=2)

        self._vars["auto_monitor_outgoing"] = ctk.BooleanVar(
            value=getattr(self.config, "auto_monitor_outgoing", True))
        ctk.CTkCheckBox(
            f, text="Auto-start monitoring on launch",
            variable=self._vars["auto_monitor_outgoing"],
        ).grid(row=3, column=0, columnspan=3, padx=10, pady=(4, 10), sticky="w")

    def _section_ocr(self) -> None:
        self._header("OCR / eRx  (fax → electronic prescription)")
        f = self._card()

        self._vars["ocr_enabled"] = ctk.BooleanVar(
            value=getattr(self.config, "ocr_enabled", True))
        ctk.CTkCheckBox(
            f, text="Enable 'OCR → eRx' button in Fax Inbox",
            variable=self._vars["ocr_enabled"],
        ).grid(row=0, column=0, columnspan=3, padx=10, pady=(10, 4), sticky="w")

        ctk.CTkLabel(
            f,
            text="Uses PyMuPDF for text-layer PDFs (no extra install needed).\n"
                 "Image-only faxes and TIFs require the rapidocr engine below (~30 MB, pure Python).",
            font=("", 10), text_color="gray", anchor="w", justify="left",
        ).grid(row=1, column=0, columnspan=3, padx=10, pady=(0, 8), sticky="w")

        # ── Engine status + install button ────────────────────────────────────
        status_row = ctk.CTkFrame(f, fg_color="transparent")
        status_row.grid(row=2, column=0, columnspan=3, padx=10, pady=(0, 4), sticky="ew")
        status_row.grid_columnconfigure(0, weight=1)

        from ocr.engine import ocr_engine_status
        info = ocr_engine_status()
        status_color = "#16A34A" if info["installed"] else "#DC2626"

        self._ocr_status_lbl = ctk.CTkLabel(
            status_row,
            text=f"Engine status:  {info['label']}",
            font=("", 10, "bold"), text_color=status_color, anchor="w",
        )
        self._ocr_status_lbl.grid(row=0, column=0, sticky="w")

        self._ocr_install_btn = ctk.CTkButton(
            status_row,
            text="Install OCR Engine" if not info["installed"] else "Reinstall / Update",
            width=160, height=28, font=("Segoe UI", 11),
            fg_color="#49234F", hover_color="#6a2f5c",
            corner_radius=6,
            command=self._install_ocr_engine,
        )
        self._ocr_install_btn.grid(row=0, column=1, padx=(8, 0), sticky="e")

        # Progress / log area (hidden until install starts)
        self._ocr_log = ctk.CTkTextbox(
            f, height=80, font=("Courier New", 9), state="disabled",
        )
        self._ocr_log.grid(row=3, column=0, columnspan=3,
                           padx=10, pady=(0, 6), sticky="ew")
        self._ocr_log.grid_remove()  # hidden initially

        # ── Claude API (optional LLM extraction) ─────────────────────────────
        ctk.CTkFrame(f, height=1, fg_color=("gray75", "gray35")).grid(
            row=4, column=0, columnspan=3, padx=10, pady=(2, 6), sticky="ew")

        ctk.CTkLabel(
            f,
            text="Claude API (optional) — improves prescription field extraction with AI.\n"
                 "Without it, the app uses regex heuristics.  Pharmacist corrections train\n"
                 "the model automatically via few-shot learning.",
            font=("", 10), text_color="gray", anchor="w", justify="left",
        ).grid(row=5, column=0, columnspan=3, padx=10, pady=(0, 4), sticky="w")

        self._field(f, "API Key", "claude_api_key",
                    "sk-ant-api03-…  (leave blank to use regex only)", row=6)

        ctk.CTkLabel(f, text="Model", width=170, anchor="w").grid(
            row=7, column=0, padx=(10, 4), pady=7, sticky="w")
        self._vars["claude_model"] = ctk.StringVar(
            value=getattr(self.config, "claude_model", "claude-haiku-5-5"))
        ctk.CTkOptionMenu(
            f, variable=self._vars["claude_model"],
            values=[
                "claude-haiku-5-5",
                "claude-sonnet-5-5",
                "claude-opus-5-5",
            ],
            width=200,
        ).grid(row=7, column=1, padx=(0, 10), pady=7, sticky="w")

        # Install anthropic SDK button
        install_row = ctk.CTkFrame(f, fg_color="transparent")
        install_row.grid(row=8, column=0, columnspan=3, padx=10, pady=(0, 10), sticky="ew")
        install_row.grid_columnconfigure(0, weight=1)

        def _has_anthropic():
            try:
                import anthropic  # noqa: F401
                return True
            except ImportError:
                return False

        sdk_color = "#16A34A" if _has_anthropic() else "#DC2626"
        sdk_label = "anthropic SDK — installed" if _has_anthropic() else "anthropic SDK — not installed"
        self._anthropic_status_lbl = ctk.CTkLabel(
            install_row, text=sdk_label,
            font=("", 10, "bold"), text_color=sdk_color, anchor="w",
        )
        self._anthropic_status_lbl.grid(row=0, column=0, sticky="w")

        self._anthropic_install_btn = ctk.CTkButton(
            install_row,
            text="Install anthropic SDK" if not _has_anthropic() else "Reinstall / Update",
            width=190, height=28, font=("Segoe UI", 11),
            fg_color="#49234F", hover_color="#6a2f5c",
            corner_radius=6,
            command=self._install_anthropic_sdk,
        )
        self._anthropic_install_btn.grid(row=0, column=1, padx=(8, 0), sticky="e")

    def _install_ocr_engine(self) -> None:
        """pip-install rapidocr-onnxruntime in a background thread, stream output to log."""
        self._ocr_install_btn.configure(state="disabled", text="Installing…")
        self._ocr_log.grid()          # show log area
        self._ocr_log.configure(state="normal")
        self._ocr_log.delete("1.0", "end")
        self._ocr_log.insert("end", "Installing rapidocr-onnxruntime…\n")
        self._ocr_log.configure(state="disabled")

        def _run():
            cmd = [sys.executable, "-m", "pip", "install",
                   "--upgrade", "rapidocr-onnxruntime"]
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                for line in proc.stdout:
                    self.after(0, self._append_log, line.rstrip())
                proc.wait()
                success = proc.returncode == 0
            except Exception as e:
                self.after(0, self._append_log, f"ERROR: {e}")
                success = False

            self.after(0, self._install_done, success)

        threading.Thread(target=_run, daemon=True).start()

    def _append_log(self, line: str) -> None:
        self._ocr_log.configure(state="normal")
        self._ocr_log.insert("end", line + "\n")
        self._ocr_log.see("end")
        self._ocr_log.configure(state="disabled")

    def _install_done(self, success: bool) -> None:
        from ocr.engine import ocr_engine_status
        info = ocr_engine_status()
        status_color = "#16A34A" if info["installed"] else "#DC2626"
        self._ocr_status_lbl.configure(
            text=f"Engine status:  {info['label']}", text_color=status_color)
        self._ocr_install_btn.configure(
            state="normal",
            text="Reinstall / Update" if success else "Install OCR Engine",
        )
        if success:
            self._append_log("\n✓  Installation complete — OCR engine ready.")
            messagebox.showinfo(
                "OCR Engine Installed",
                "rapidocr-onnxruntime installed successfully.\n\n"
                "The 'OCR → eRx' button in the Fax Inbox can now process\n"
                "image-only faxes and TIF files.",
            )
        else:
            self._append_log("\n✗  Installation failed — check log above.")
            messagebox.showerror(
                "Install Failed",
                "Could not install rapidocr-onnxruntime.\n"
                "Check the log for details.\n\n"
                "You can also install it manually:\n"
                "  pip install rapidocr-onnxruntime",
            )

    def _install_anthropic_sdk(self) -> None:
        """pip-install the anthropic SDK in a background thread."""
        self._anthropic_install_btn.configure(state="disabled", text="Installing…")
        self._ocr_log.grid()
        self._ocr_log.configure(state="normal")
        self._ocr_log.delete("1.0", "end")
        self._ocr_log.insert("end", "Installing anthropic SDK…\n")
        self._ocr_log.configure(state="disabled")

        def _run():
            cmd = [sys.executable, "-m", "pip", "install", "--upgrade", "anthropic"]
            try:
                proc = subprocess.Popen(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                for line in proc.stdout:
                    self.after(0, self._append_log, line.rstrip())
                proc.wait()
                success = proc.returncode == 0
            except Exception as e:
                self.after(0, self._append_log, f"ERROR: {e}")
                success = False
            self.after(0, self._anthropic_install_done, success)

        threading.Thread(target=_run, daemon=True).start()

    def _anthropic_install_done(self, success: bool) -> None:
        try:
            import anthropic  # noqa: F401
            installed = True
        except ImportError:
            installed = False

        sdk_color = "#16A34A" if installed else "#DC2626"
        sdk_label = "anthropic SDK — installed" if installed else "anthropic SDK — not installed"
        self._anthropic_status_lbl.configure(text=sdk_label, text_color=sdk_color)
        self._anthropic_install_btn.configure(
            state="normal",
            text="Reinstall / Update" if success else "Install anthropic SDK",
        )
        if success:
            self._append_log("\n✓  anthropic SDK installed — Claude API parsing ready.")
            messagebox.showinfo(
                "anthropic SDK Installed",
                "The anthropic SDK is installed.\n\n"
                "Enter your Claude API key in the field above and save settings\n"
                "to enable AI-powered prescription extraction.",
            )
        else:
            self._append_log("\n✗  Installation failed — check log above.")
            messagebox.showerror(
                "Install Failed",
                "Could not install the anthropic SDK.\n"
                "You can install it manually:\n  pip install anthropic",
            )

    def _section_outbound(self) -> None:
        self._header("OUTBOUND")
        f = self._card()

        # Outbound method selector
        ctk.CTkLabel(f, text="Send Method", width=170, anchor="w").grid(
            row=0, column=0, padx=(10, 4), pady=7, sticky="w")
        self._vars["outbound_method"] = ctk.StringVar(
            value=getattr(self.config, "outbound_method", "brother"))
        method_menu = ctk.CTkOptionMenu(
            f, variable=self._vars["outbound_method"],
            values=["brother", "winfax", "modem", "srfax", "voip"],
            width=200,
        )
        method_menu.grid(row=0, column=1, padx=(0, 10), pady=7, sticky="w")

        ctk.CTkLabel(
            f,
            text="brother = Brother PC-FAX  •  winfax = Windows Fax & Scan  •  modem = PCI/COM modem  •  srfax = Internet Fax  •  voip = SIP/VoIP",
            font=("", 10), text_color="gray", anchor="w",
        ).grid(row=1, column=0, columnspan=3, padx=10, pady=(0, 4), sticky="w")

        # Printer name row with Pick button
        ctk.CTkLabel(f, text="Fax Printer Name", width=170, anchor="w").grid(
            row=2, column=0, padx=(10, 4), pady=7, sticky="w")
        self._vars["printer_name"] = ctk.StringVar(
            value=getattr(self.config, "printer_name", "Brother PC-FAX v.3.2"))
        ctk.CTkEntry(f, textvariable=self._vars["printer_name"]).grid(
            row=2, column=1, padx=(0, 6), pady=7, sticky="ew")
        ctk.CTkButton(f, text="Pick…", width=70,
                      command=self._pick_printer).grid(
            row=2, column=2, padx=(0, 10), pady=7)

        ctk.CTkLabel(
            f,
            text="For 'winfax' set this to your Windows fax printer name (e.g. Fax, Canon Fax, etc.)",
            font=("", 10), text_color="gray", anchor="w",
        ).grid(row=3, column=0, columnspan=3, padx=10, pady=(0, 4), sticky="w")

        # SRFax credentials
        ctk.CTkLabel(f, text="── SRFax credentials ──", width=170,
                     text_color="gray", anchor="w").grid(
            row=4, column=0, columnspan=3, padx=10, pady=(12, 2), sticky="w")
        ctk.CTkLabel(f, text="Leave blank to auto-read from WinRx SRFAX table",
                     font=("", 10), text_color="gray", anchor="w").grid(
            row=5, column=0, columnspan=3, padx=10, pady=(0, 6), sticky="w")

        self._field(f, "SRFax Access ID",    "srfax_access_id",  "", row=6)
        self._field(f, "SRFax Password",     "srfax_access_pwd", "", row=7)
        self._field(f, "Caller ID (fax #)",  "srfax_caller_id",  "17805550101", row=8)

    def _section_voip(self) -> None:
        self._header("VOIP  (SIP + T.30 over G.711 — requires pyVoIP + SpanDSP)")
        f = self._card()

        self._field(f, "SIP Server",    "voip_sip_server",  "sip.example.com", row=0)
        self._field(f, "SIP Port",      "voip_sip_port",    "5060",             row=1)
        self._field(f, "Username",      "voip_username",    "",                 row=2)
        self._field(f, "Password",      "voip_password",    "",                 row=3)
        self._field(f, "From Number",   "voip_from_number", "17805550101",      row=4)

        ctk.CTkLabel(
            f,
            text="Free test accounts: sip2sip.info  •  Requires: pip install pyVoIP  and  brew install spandsp (macOS)",
            font=("", 10), text_color="gray", anchor="w",
        ).grid(row=5, column=0, columnspan=3, padx=10, pady=(2, 4), sticky="w")

        ctk.CTkButton(
            f, text="Check Dependencies", width=160,
            command=self._check_voip_deps,
        ).grid(row=6, column=0, columnspan=3, padx=10, pady=(4, 10), sticky="w")

    def _check_voip_deps(self) -> None:
        from tkinter import messagebox
        try:
            from outbound.voip import check_dependencies
            ok, msg = check_dependencies()
            if ok:
                messagebox.showinfo("VoIP Dependencies", f"All OK\n\n{msg}")
            else:
                messagebox.showwarning("VoIP Dependencies", f"Missing:\n\n{msg}")
        except Exception as e:
            messagebox.showerror("VoIP", str(e))

    def _section_modem(self) -> None:
        self._header("MODEM  (PCI/COM modem via Windows Fax Service)")
        f = self._card()

        # Device name
        ctk.CTkLabel(f, text="Fax Device Name", width=170, anchor="w").grid(
            row=0, column=0, padx=(10, 4), pady=7, sticky="w")
        self._vars["modem_fax_device_name"] = ctk.StringVar(
            value=getattr(self.config, "modem_fax_device_name", ""))
        ctk.CTkEntry(
            f, textvariable=self._vars["modem_fax_device_name"],
            placeholder_text="e.g. CX11252  (leave blank for auto)",
        ).grid(row=0, column=1, padx=(0, 6), pady=7, sticky="ew")

        # Detect button
        ctk.CTkButton(f, text="Detect…", width=70,
                      command=self._detect_fax_devices).grid(
            row=0, column=2, padx=(0, 10), pady=7)

        ctk.CTkLabel(
            f,
            text="Enter a fragment of the modem name as shown in Windows Fax and Scan → Fax Settings.\n"
                 "Leave blank to use whichever device Windows picks first.\n"
                 "Requires Windows Fax Service (fxssvc) to be running.",
            font=("", 10), text_color="gray", anchor="w", justify="left",
        ).grid(row=1, column=0, columnspan=3, padx=10, pady=(0, 10), sticky="w")

    def _detect_fax_devices(self) -> None:
        from tkinter import messagebox
        try:
            from outbound.modem import list_fax_devices
            devices = list_fax_devices()
        except Exception as e:
            messagebox.showerror("Detection Failed", str(e))
            return

        if not devices:
            messagebox.showinfo(
                "No Fax Devices",
                "No fax devices found.\n\n"
                "Make sure Windows Fax Service is running and your modem\n"
                "is configured in Windows Fax and Scan → Tools → Fax Settings.",
            )
            return

        dlg = __import__("customtkinter").CTkToplevel(self)
        dlg.title("Fax Devices")
        dlg.geometry("440x300")
        dlg.grab_set()

        __import__("customtkinter").CTkLabel(
            dlg, text="Select a device:", anchor="w",
        ).pack(padx=16, pady=(16, 8), anchor="w")

        frame = __import__("customtkinter").CTkScrollableFrame(dlg)
        frame.pack(fill="both", expand=True, padx=16, pady=(0, 12))

        def _select(name: str) -> None:
            self._vars["modem_fax_device_name"].set(name)
            dlg.destroy()

        for d in devices:
            __import__("customtkinter").CTkButton(
                frame, text=d, anchor="w", fg_color="transparent",
                border_width=1, hover_color=("gray85", "gray25"),
                text_color=("gray10", "gray90"),
                command=lambda n=d: _select(n),
            ).pack(fill="x", pady=3)

    def _section_brother(self) -> None:
        self._header("BROTHER DEVICE  (web settings — optional)")
        f = self._card()

        # IP address + Open Browser button
        ctk.CTkLabel(f, text="Printer IP Address", width=170, anchor="w").grid(
            row=0, column=0, padx=(10, 4), pady=7, sticky="w")
        self._vars["brother_ip"] = ctk.StringVar(
            value=getattr(self.config, "brother_ip", ""))
        ctk.CTkEntry(f, textvariable=self._vars["brother_ip"],
                     placeholder_text="e.g. 192.168.1.50").grid(
            row=0, column=1, padx=(0, 6), pady=7, sticky="ew")
        ctk.CTkButton(f, text="Open UI", width=70,
                      command=self._open_brother_ui).grid(
            row=0, column=2, padx=(0, 10), pady=7)

        # Admin password (for Sync)
        ctk.CTkLabel(f, text="Admin Password", width=170, anchor="w").grid(
            row=1, column=0, padx=(10, 4), pady=7, sticky="w")
        self._vars["brother_admin_pwd"] = ctk.StringVar(
            value=getattr(self.config, "brother_admin_pwd", ""))
        ctk.CTkEntry(f, textvariable=self._vars["brother_admin_pwd"],
                     show="*", placeholder_text="leave blank if none").grid(
            row=1, column=1, padx=(0, 10), pady=7, sticky="ew", columnspan=2)

        # Fax Resolution
        ctk.CTkLabel(f, text="Fax Resolution", width=170, anchor="w").grid(
            row=2, column=0, padx=(10, 4), pady=7, sticky="w")
        self._vars["fax_resolution"] = ctk.StringVar(
            value=getattr(self.config, "fax_resolution", "standard"))
        ctk.CTkOptionMenu(
            f, variable=self._vars["fax_resolution"],
            values=["standard", "fine", "superfine"],
            width=160,
        ).grid(row=2, column=1, padx=(0, 10), pady=7, sticky="w")
        ctk.CTkLabel(f, text="standard=200dpi  fine=300dpi  superfine=400dpi",
                     font=("", 10), text_color="gray", anchor="w").grid(
            row=3, column=0, columnspan=3, padx=10, pady=(0, 4), sticky="w")

        # Real Time TX
        self._vars["real_time_tx"] = ctk.BooleanVar(
            value=getattr(self.config, "real_time_tx", False))
        ctk.CTkCheckBox(
            f, text="Real Time TX  (send fax page-by-page, no memory)",
            variable=self._vars["real_time_tx"],
        ).grid(row=4, column=0, columnspan=3, padx=10, pady=(4, 2), sticky="w")

        # Auto Redial
        self._vars["auto_redial"] = ctk.BooleanVar(
            value=getattr(self.config, "auto_redial", True))
        ctk.CTkCheckBox(
            f, text="Auto Redial  (retry if line busy)",
            variable=self._vars["auto_redial"],
        ).grid(row=5, column=0, columnspan=3, padx=10, pady=(2, 4), sticky="w")

        # Sync button
        ctk.CTkButton(
            f, text="Sync to Brother", width=140,
            fg_color="#49234F", hover_color="#873D70",
            command=self._sync_brother,
        ).grid(row=6, column=0, columnspan=3, padx=10, pady=(8, 10), sticky="w")

        ctk.CTkLabel(
            f,
            text="Sync pushes Resolution, Real Time TX and Auto Redial to the printer's web interface.",
            font=("", 10), text_color="gray", anchor="w",
        ).grid(row=7, column=0, columnspan=3, padx=10, pady=(0, 8), sticky="w")

    def _section_company(self) -> None:
        self._header("COMPANY  (cover page)")
        f = self._card()
        self._field(f, "Company Name",   "company_name",    "Your Pharmacy Name",         row=0)
        self._field(f, "Address",        "company_address", "123 Main St, Edmonton AB", row=1)
        self._field(f, "Phone",          "company_phone",   "780-555-0100",             row=2)
        self._field(f, "Fax",            "company_fax",     "780-555-0101",             row=3)
        self._field(f, "Sender Name",    "sender_name",     "Pharmacist Name",          row=4)
        self._field(f, "Logo (PNG/JPG)", "company_logo",    "",
                    browse="file", row=5)


    # ── Helpers ──────────────────────────────────────────────────────────────

    def _header(self, title: str) -> None:
        ctk.CTkLabel(self, text=title, font=("", 12, "bold")).pack(
            anchor="w", padx=6, pady=(14, 4))

    def _card(self) -> ctk.CTkFrame:
        f = ctk.CTkFrame(self, corner_radius=8)
        f.pack(fill="x", padx=6, pady=(0, 4))
        f.grid_columnconfigure(1, weight=1)
        return f

    def _field(
        self,
        parent: ctk.CTkFrame,
        label: str,
        key: str,
        placeholder: str = "",
        browse: str = "",
        row: int = 0,
    ) -> None:
        ctk.CTkLabel(parent, text=label, width=170, anchor="w").grid(
            row=row, column=0, padx=(10, 4), pady=7, sticky="w")

        var = ctk.StringVar(value=getattr(self.config, key, ""))
        self._vars[key] = var

        entry = ctk.CTkEntry(parent, textvariable=var, placeholder_text=placeholder)
        entry.grid(row=row, column=1, padx=(0, 6 if browse else 10), pady=7, sticky="ew")

        if browse:
            def _browse(k=key, v=var, b=browse):
                if b == "folder":
                    p = filedialog.askdirectory(title=f"Select {k}")
                else:
                    p = filedialog.askopenfilename(
                        title="Select logo",
                        filetypes=[("Images", "*.png *.jpg *.jpeg"), ("All files", "*.*")],
                    )
                if p:
                    v.set(p)

            ctk.CTkButton(parent, text="Browse", width=70,
                           command=_browse).grid(
                row=row, column=2, padx=(0, 10), pady=7)

    # ── Actions ──────────────────────────────────────────────────────────────

    def _save(self) -> None:
        for key, var in self._vars.items():
            setattr(self.config, key, var.get())
        self.config.save()
        if self._save_cb:
            self._save_cb()
        messagebox.showinfo("Saved", "Settings saved successfully.")

    def _open_brother_ui(self) -> None:
        ip = self._vars["brother_ip"].get().strip()
        if not ip:
            messagebox.showwarning("No IP", "Enter the Brother printer IP address first.")
            return
        url = f"http://{ip}/"
        webbrowser.open(url)

    def _sync_brother(self) -> None:
        ip = self._vars.get("brother_ip", ctk.StringVar()).get().strip()
        if not ip:
            messagebox.showwarning("No IP", "Enter the Brother printer IP address first.")
            return
        pwd = self._vars.get("brother_admin_pwd", ctk.StringVar()).get()
        resolution_map = {"standard": "0", "fine": "1", "superfine": "2"}
        res = resolution_map.get(self._vars["fax_resolution"].get(), "0")
        rtx = "1" if self._vars["real_time_tx"].get() else "0"
        redial = "1" if self._vars["auto_redial"].get() else "0"

        def _do_sync():
            try:
                import urllib.request, urllib.parse
                url = f"http://{ip}/fax/setupsend.html"
                data = urllib.parse.urlencode({
                    "FaxResolution": res,
                    "Contrast": "0",
                    "RealTimeTX": rtx,
                    "AutoRedial": redial,
                    "Submit": "Submit",
                }).encode()
                auth = urllib.request.HTTPPasswordMgrWithDefaultRealm()
                auth.add_password(None, f"http://{ip}/", "admin", pwd)
                handler = urllib.request.HTTPBasicAuthHandler(auth)
                opener = urllib.request.build_opener(handler)
                req = urllib.request.Request(url, data=data, method="POST")
                resp = opener.open(req, timeout=8)
                code = resp.getcode()
                self.after(0, lambda: messagebox.showinfo(
                    "Sync Complete", f"Brother settings updated (HTTP {code})."))
            except Exception as e:
                self.after(0, lambda err=str(e): messagebox.showerror(
                    "Sync Failed",
                    f"Could not reach the Brother web interface:\n{err}\n\n"
                    "Use 'Open UI' to configure the printer manually."))

        threading.Thread(target=_do_sync, daemon=True).start()

    def _pick_printer(self) -> None:
        try:
            from outbound.brother import list_printers
            printers = list_printers()
        except Exception:
            printers = []

        if not printers:
            messagebox.showinfo("No Printers", "No printers found on this system.")
            return

        dlg = ctk.CTkToplevel(self)
        dlg.title("Select Printer")
        dlg.geometry("420x380")
        dlg.grab_set()

        ctk.CTkLabel(dlg, text="Choose a printer:", anchor="w").pack(
            padx=16, pady=(16, 8), anchor="w")

        frame = ctk.CTkScrollableFrame(dlg)
        frame.pack(fill="both", expand=True, padx=16, pady=(0, 12))

        def _select(name: str) -> None:
            self._vars["printer_name"].set(name)
            dlg.destroy()

        for p in printers:
            ctk.CTkButton(
                frame, text=p, anchor="w", fg_color="transparent",
                border_width=1, hover_color=("gray85", "gray25"),
                text_color=("gray10", "gray90"),
                command=lambda n=p: _select(n),
            ).pack(fill="x", pady=3)

