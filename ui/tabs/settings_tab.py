import logging
import os
import subprocess
import sys
import threading
import customtkinter as ctk
from tkinter import filedialog, messagebox
from typing import Callable, Optional

logger = logging.getLogger(__name__)


def _find_python(tab_ref=None) -> str | None:
    """Return the path to a usable Python interpreter.

    Priority:
      1. This process's sys.executable when NOT frozen (most reliable).
      2. `py` — the Windows Python Launcher (always present alongside any
         official python.org install).
      3. Registry lookup for CPython 3.x installations.
      4. PATH scan, skipping Microsoft Store stubs (they open the Store
         instead of running Python).

    If nothing is found, logs an error message via tab_ref and returns None.
    """
    # Not frozen: our own interpreter is correct
    if not getattr(sys, "frozen", False):
        return sys.executable

    import shutil

    # 1. Windows Python Launcher — most reliable on Windows
    py_launcher = shutil.which("py")
    if py_launcher and _is_real_python(py_launcher):
        return py_launcher

    # 2. Registry: HKLM/HKCU\SOFTWARE\Python\PythonCore\<ver>\InstallPath
    try:
        import winreg
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                base = winreg.OpenKey(hive, r"SOFTWARE\Python\PythonCore")
                i = 0
                while True:
                    try:
                        ver = winreg.EnumKey(base, i)
                        try:
                            key = winreg.OpenKey(base, rf"{ver}\InstallPath")
                            path, _ = winreg.QueryValueEx(key, "ExecutablePath")
                            if path and os.path.isfile(path) and _is_real_python(path):
                                return path
                        except OSError:
                            pass
                        i += 1
                    except OSError:
                        break
            except OSError:
                pass
    except Exception:
        pass

    # 3. PATH scan — skip Microsoft Store stubs
    for name in ("python3", "python"):
        p = shutil.which(name)
        if p and _is_real_python(p):
            return p

    # Nothing found
    msg = (
        "Python is not installed (or only the Microsoft Store stub was found).\n\n"
        "Install Python from  https://python.org/downloads/\n"
        "  ✓ Tick 'Add Python to PATH' during install\n\n"
        "Then click 'Install OCR Engine' again, or run:\n"
        "  pip install rapidocr-onnxruntime"
    )
    if tab_ref is not None:
        tab_ref.after(0, tab_ref._append_log, msg)
        tab_ref.after(0, tab_ref._install_done, False)
    return None


def _is_real_python(path: str) -> bool:
    """Return True if path is a real Python interpreter, not a Store stub."""
    # Microsoft Store stubs live under WindowsApps and exit with code 9009
    # when called with --version without the Store shortcut.
    store_marker = os.path.join(
        os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WindowsApps"
    )
    if store_marker and path.lower().startswith(store_marker.lower()):
        return False
    try:
        r = subprocess.run(
            [path, "--version"],
            capture_output=True, timeout=5,
        )
        return r.returncode == 0
    except Exception:
        return False


class SettingsTab(ctk.CTkFrame):
    def __init__(self, master, config, save_callback: Optional[Callable] = None):
        super().__init__(master, fg_color="transparent")
        self.config = config
        self._save_cb = save_callback
        self._vars: dict[str, ctk.StringVar | ctk.BooleanVar] = {}
        self._build()

    # ── Layout ──────────────────────────────────────────────────────────────

    def _build(self) -> None:
        ctk.CTkButton(
            self, text="Save Settings", height=40,
            font=("", 13, "bold"),
            fg_color="#FFB000", hover_color="#E6A000",
            text_color="#1E1625",
            command=self._save,
        ).pack(side="bottom", fill="x", padx=6, pady=(6, 8))

        self.pages = ctk.CTkTabview(self, height=0)
        self.pages.pack(fill="both", expand=True)
        for name in ("Inbound", "Outbound", "WinRx Database", "OCR"):
            self.pages.add(name)

        # Inbound page isn't scrollable: the inbound activity list below scrolls itself.
        self._page = self.pages.tab("Inbound")
        self._section_inbound()
        self.inbound_host = ctk.CTkFrame(self._page, fg_color="transparent")
        self.inbound_host.pack(fill="both", expand=True)

        self._page = self._scroll_page("Outbound")
        self._section_outbound_folder()
        self._section_outbound()
        self._section_company()

        self._page = self._scroll_page("WinRx Database")
        self._section_winrx()
        self._section_erx()

        self._page = self._scroll_page("OCR")
        self._section_ocr()
        self._section_training()

    def _scroll_page(self, name: str) -> ctk.CTkScrollableFrame:
        page = ctk.CTkScrollableFrame(self.pages.tab(name), fg_color="transparent")
        page.pack(fill="both", expand=True)
        return page

    def _section_inbound(self) -> None:
        self._header("INBOUND FAX FOLDERS")
        f = self._card()

        self._field(f, "Inbound Fax Folder", "fax_receive_folder",
                    r"C:\Users\User\Documents\Brother\Received", browse="folder", row=1)
        self._field(f, "WinRx Fax Folder", "winrx_fax_folder",
                    r"C:\WinRx\FaxIn", browse="folder", row=2)
        self._field(f, "WinRx PDF Folder", "winrx_pdf_folder",
                    r"D:\WinRX\pdf", browse="folder", row=3)
        ctk.CTkLabel(
            f, text="Where WinRx moves faxes after importing them. WinRx Inbound opens faxes from here.",
            font=("", 10), text_color="gray", anchor="w",
        ).grid(row=4, column=1, columnspan=2, padx=(0, 10), pady=(0, 4), sticky="w")

        ctk.CTkLabel(f, text="Save Format", width=170, anchor="w").grid(
            row=5, column=0, padx=(10, 4), pady=7, sticky="w")
        self._vars["save_format"] = ctk.StringVar(
            value=getattr(self.config, "save_format", "original"))
        ctk.CTkOptionMenu(
            f, variable=self._vars["save_format"],
            values=["original", "pdf", "tif"],
            width=160,
        ).grid(row=5, column=1, padx=(0, 10), pady=7, sticky="w")

        self._vars["auto_copy_inbound"] = ctk.BooleanVar(
            value=self.config.auto_copy_inbound)
        ctk.CTkCheckBox(
            f, text="Auto-copy on startup if folders are set",
            variable=self._vars["auto_copy_inbound"],
        ).grid(row=6, column=0, columnspan=3, padx=10, pady=(2, 6), sticky="w")

    def _section_outbound_folder(self) -> None:
        self._header("WINRX OUTGOING FAX JOBS")
        f = self._card()
        self._field(f, "Outgoing Fax Jobs Folder", "outgoing_fax_folder",
                    r"D:\WinRX\pdf\FAXES\Outgoing Fax", browse="folder", row=0)

        self._vars["auto_monitor_outgoing"] = ctk.BooleanVar(
            value=getattr(self.config, "auto_monitor_outgoing", True))
        ctk.CTkCheckBox(
            f, text="Auto-start monitoring on launch",
            variable=self._vars["auto_monitor_outgoing"],
        ).grid(row=1, column=0, columnspan=3, padx=10, pady=(2, 10), sticky="w")

    def _section_winrx(self) -> None:
        self._header("WINRX  (SQL Server connection)")
        f = self._card()
        self._field(f, "SQL Server", "sql_server",
                    r"SERVERNAME\SQLEXPRESS", row=0)
        self._field(f, "Database", "sql_database",
                    "winrxdata", row=1)

        # SQL Server credentials (optional — blank = Windows Authentication)
        ctk.CTkLabel(
            f,
            text="SQL credentials  (leave blank to use Windows Authentication)",
            font=("", 10), text_color="gray", anchor="w",
        ).grid(row=2, column=0, columnspan=3, padx=10, pady=(6, 0), sticky="w")
        self._field(f, "SQL Username", "sql_username",
                    "Leave blank for Windows Auth", row=3)
        self._field(f, "SQL Password", "sql_password",
                    "Leave blank for Windows Auth", row=4, password=True)

        # Test Connection button + status label
        test_row = ctk.CTkFrame(f, fg_color="transparent")
        test_row.grid(row=5, column=0, columnspan=3, padx=10, pady=(6, 10), sticky="w")

        self._sql_status_lbl = ctk.CTkLabel(
            test_row, text="", font=("Segoe UI", 11), anchor="w", width=320,
            wraplength=420, justify="left")
        self._sql_status_lbl.pack(side="left", padx=(0, 12))

        ctk.CTkButton(
            test_row, text="Test Connection", width=140, height=30,
            fg_color="#2563EB", hover_color="#1d4ed8",
            font=("Segoe UI", 11),
            command=self._test_sql_connection,
        ).pack(side="left")

    def _test_sql_connection(self) -> None:
        """Try connecting with the current field values (without saving first)."""
        import threading

        self._sql_status_lbl.configure(text="Connecting…", text_color=("gray50", "gray60"))

        def _show(text: str, color: str) -> None:
            self.after(0, lambda: self._sql_status_lbl.configure(text=text, text_color=color))

        server   = self._vars["sql_server"].get().strip()
        database = self._vars["sql_database"].get().strip()
        username = self._vars["sql_username"].get().strip()
        password = self._vars["sql_password"].get()

        def _run():
            try:
                import pyodbc
                from db.winrx import build_conn_str
            except ImportError as e:
                _show(f"✗  pyodbc not available: {e}", "#DC2626")
                return
            try:
                cs = build_conn_str(server, database, username, password)
                driver = cs.split("}")[0].removeprefix("DRIVER={")
                cn = pyodbc.connect(cs, timeout=5)
                cur = cn.cursor()
                cur.execute("SELECT @@VERSION")
                ver = (cur.fetchone() or ["?"])[0].split("\n")[0].strip()
                cn.close()
                _show(f"✓  Connected ({driver})  —  {ver[:60]}", "#16A34A")
            except Exception as e:
                logger.warning("SQL test connection failed: %s", e)
                _show(f"✗  {str(e)[:180]}", "#DC2626")

        threading.Thread(target=_run, daemon=True).start()

    def _section_ocr(self) -> None:
        self._header("OCR / eRx  (fax → electronic prescription)")
        f = self._card()

        self._vars["ocr_enabled"] = ctk.BooleanVar(
            value=getattr(self.config, "ocr_enabled", True))
        ctk.CTkCheckBox(
            f, text="Enable 'OCR → eRx' button in WinRx Inbound",
            variable=self._vars["ocr_enabled"],
        ).grid(row=0, column=0, columnspan=3, padx=10, pady=(10, 4), sticky="w")

        self._vars["ocr_auto_trigger"] = ctk.BooleanVar(
            value=getattr(self.config, "ocr_auto_trigger", False))
        ctk.CTkCheckBox(
            f, text="Auto-run OCR on every incoming fax  (opens eRx dialog automatically)",
            variable=self._vars["ocr_auto_trigger"],
        ).grid(row=1, column=0, columnspan=3, padx=10, pady=(0, 4), sticky="w")

        is_frozen = getattr(sys, "frozen", False)

        ctk.CTkLabel(
            f,
            text="Uses PyMuPDF for text-layer PDFs (no extra install needed).\n"
                 "Image-only faxes and TIF files use rapidocr-onnxruntime — 100% local, PIPA compliant.",
            font=("", 10), text_color="gray", anchor="w", justify="left",
        ).grid(row=2, column=0, columnspan=3, padx=10, pady=(0, 8), sticky="w")

        # ── Engine status ─────────────────────────────────────────────────────
        status_row = ctk.CTkFrame(f, fg_color="transparent")
        status_row.grid(row=3, column=0, columnspan=3, padx=10, pady=(0, 4), sticky="ew")
        status_row.grid_columnconfigure(0, weight=1)

        from ocr.engine import ocr_engine_status
        info = ocr_engine_status()

        if is_frozen and info["installed"]:
            status_text = "OCR engine: Bundled ✓  (rapidocr-onnxruntime — local, PIPA & Health PIPA compliant)"
            status_color = "#16A34A"
        elif is_frozen and not info["installed"]:
            status_text = "OCR engine not bundled — download the latest FaxBridge installer"
            status_color = "#DC2626"
        else:
            status_color = "#16A34A" if info["installed"] else "#DC2626"
            status_text = f"Engine status:  {info['label']}"

        self._ocr_status_lbl = ctk.CTkLabel(
            status_row,
            text=status_text,
            font=("", 10, "bold"), text_color=status_color, anchor="w",
        )
        self._ocr_status_lbl.grid(row=0, column=0, sticky="w")

        if not is_frozen:
            # Install button only shown in dev / source mode
            self._ocr_install_btn = ctk.CTkButton(
                status_row,
                text="Install OCR Engine" if not info["installed"] else "Reinstall / Update",
                width=160, height=28, font=("Segoe UI", 11),
                fg_color="#49234F", hover_color="#6a2f5c",
                corner_radius=6,
                command=self._install_ocr_engine,
            )
            self._ocr_install_btn.grid(row=0, column=1, padx=(8, 0), sticky="e")

            # "Get Python" shortcut shown only when engine is not installed
            if not info["installed"]:
                import webbrowser as _wb
                ctk.CTkButton(
                    status_row,
                    text="Get Python first ↗",
                    width=140, height=28, font=("Segoe UI", 10),
                    fg_color="transparent", border_width=1,
                    border_color=("gray70", "gray50"),
                    text_color=("gray40", "gray60"),
                    hover_color=("gray88", "gray25"),
                    corner_radius=6,
                    command=lambda: _wb.open("https://www.python.org/downloads/"),
                ).grid(row=0, column=2, padx=(6, 0), sticky="e")
                ctk.CTkLabel(
                    f,
                    text="Need Python?  Click 'Get Python first ↗', install it\n"
                         "(tick 'Add Python to PATH'), then click 'Install OCR Engine'.",
                    font=("", 10), text_color="#D97706", anchor="w", justify="left",
                ).grid(row=4, column=0, columnspan=3, padx=10, pady=(0, 4), sticky="w")

            # Progress / log area (hidden until install starts)
            self._ocr_log = ctk.CTkTextbox(
                f, height=80, font=("Courier New", 9), state="disabled",
            )
            self._ocr_log.grid(row=4, column=0, columnspan=3,
                               padx=10, pady=(0, 6), sticky="ew")
            self._ocr_log.grid_remove()  # hidden initially


    def _section_erx(self) -> None:
        self._header("eRx IN WINRX")
        f = self._card()
        self._field(f, "Assign eRx to user", "erx_assign_user", "DB", row=0)
        self._field(f, "Branch code", "erx_branch", "A", row=1)
        ctk.CTkLabel(
            f,
            text="The WinRx user code (up to 3 letters, e.g. DB) that faxed eRx are assigned to. "
                 "Only the code is needed, never a password.",
            font=("", 10), text_color="gray", anchor="w",
        ).grid(row=2, column=0, columnspan=3, padx=10, pady=(0, 10), sticky="w")

    def _install_ocr_engine(self) -> None:
        """pip-install rapidocr-onnxruntime in a background thread, stream output to log."""
        self._ocr_install_btn.configure(state="disabled", text="Installing…")
        self._ocr_log.grid()          # show log area
        self._ocr_log.configure(state="normal")
        self._ocr_log.delete("1.0", "end")
        self._ocr_log.insert("end", "Installing rapidocr-onnxruntime…\n")
        self._ocr_log.configure(state="disabled")

        def _run():
            import shutil

            python = _find_python(self)
            if not python:
                return  # _find_python already logged the error and called _install_done

            # Check Python version — onnxruntime has no wheels for 3.13+ yet.
            # If the found interpreter is too new, try `py -3.12` from the launcher.
            try:
                vr = subprocess.run([python, "--version"], capture_output=True, text=True)
                ver_str = (vr.stdout.strip() or vr.stderr.strip())  # e.g. "Python 3.15.0"
                parts = ver_str.split()[-1].split(".")
                major, minor = int(parts[0]), int(parts[1])
                if major == 3 and minor >= 13:
                    self.after(0, self._append_log,
                               f"⚠  {ver_str} detected — trying Python 3.12 for compatibility…")
                    py_launcher = shutil.which("py")
                    if py_launcher:
                        chk = subprocess.run(
                            [py_launcher, "-3.12", "--version"],
                            capture_output=True, text=True,
                        )
                        if chk.returncode == 0:
                            python = py_launcher
                            # Signal the Popen below to use the launcher version flag
                            python = None  # handled via py312_cmd below
                            py312_cmd = [py_launcher, "-3.12", "-m", "pip", "install",
                                         "--upgrade", "rapidocr-onnxruntime"]
                        else:
                            self.after(0, self._install_done, False, "version_too_new")
                            return
                    else:
                        self.after(0, self._install_done, False, "version_too_new")
                        return
            except Exception:
                pass

            if python is None:
                cmd = py312_cmd  # noqa: F821
            else:
                cmd = [python, "-m", "pip", "install", "--upgrade", "rapidocr-onnxruntime"]

            log_lines: list[str] = []
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                for line in proc.stdout:
                    log_lines.append(line)
                    self.after(0, self._append_log, line.rstrip())
                proc.wait()
                success = proc.returncode == 0
            except Exception as e:
                self.after(0, self._append_log, f"ERROR: {e}")
                success = False

            full_log = "".join(log_lines)
            if not success and (
                "ResolutionImpossible" in full_log
                or "No matching distribution" in full_log
            ):
                self.after(0, self._install_done, False, "version_too_new")
            else:
                self.after(0, self._install_done, success, "")

        threading.Thread(target=_run, daemon=True).start()

    def _append_log(self, line: str) -> None:
        self._ocr_log.configure(state="normal")
        self._ocr_log.insert("end", line + "\n")
        self._ocr_log.see("end")
        self._ocr_log.configure(state="disabled")

    def _install_done(self, success: bool, fail_reason: str = "") -> None:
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
                "The 'OCR → eRx' button in WinRx Inbound can now process\n"
                "image-only faxes and TIF files.",
            )
        else:
            self._append_log("\n✗  Installation failed — see steps below.")
            import webbrowser as _wb
            if fail_reason == "version_too_new":
                answer = messagebox.askokcancel(
                    "Python Version Too New",
                    "The OCR engine requires Python 3.12 or earlier.\n\n"
                    "Python 3.13+ does not yet have compatible onnxruntime wheels.\n\n"
                    "Steps to fix:\n"
                    "  1. Click OK to open  python.org/downloads\n"
                    "  2. Download Python 3.12 (Latest Stable Release)\n"
                    "  3. Run the installer — tick 'Add Python to PATH'\n"
                    "  4. Restart FaxBridge\n"
                    "  5. Click 'Install OCR Engine' again\n\n"
                    "You can keep your newer Python — 3.12 installs alongside it.",
                )
            else:
                answer = messagebox.askokcancel(
                    "Install Failed — Python Required",
                    "Could not install the OCR engine.\n\n"
                    "Most likely cause: Python is not installed.\n\n"
                    "Steps to fix:\n"
                    "  1. Click OK to open  python.org/downloads\n"
                    "  2. Download Python 3.12 (Latest Stable)\n"
                    "  3. Run the installer — tick 'Add Python to PATH'\n"
                    "  4. Restart FaxBridge\n"
                    "  5. Click 'Install OCR Engine' again\n\n"
                    "Or install manually in a command prompt:\n"
                    "  pip install rapidocr-onnxruntime",
                )
            if answer:
                _wb.open("https://www.python.org/downloads/")

    # ── Training data ────────────────────────────────────────────────────────

    def _section_training(self) -> None:
        self._header("OCR TRAINING DATA")
        f = self._card()

        from ocr.feedback import count as _training_count, training_dir
        self._training_count = _training_count()
        td = training_dir()

        # Count + folder path
        info_row = ctk.CTkFrame(f, fg_color="transparent")
        info_row.grid(row=0, column=0, columnspan=3, padx=10, pady=(10, 4), sticky="ew")
        info_row.grid_columnconfigure(0, weight=1)

        self._training_count_lbl = ctk.CTkLabel(
            info_row,
            text=self._training_label(),
            font=("", 11), anchor="w",
        )
        self._training_count_lbl.grid(row=0, column=0, sticky="w")

        ctk.CTkLabel(
            f,
            text=f"Training folder (persists across reinstalls):  {td}",
            font=("", 10), text_color="gray50", anchor="w",
        ).grid(row=1, column=0, columnspan=3, padx=10, pady=(0, 6), sticky="w")

        ctk.CTkLabel(
            f,
            text="How it works: each time you correct OCR fields and click\n"
                 "\"Save as Training Sample\", FaxBridge learns your forms.\n"
                 "The next similar fax from the same clinic will be pre-filled automatically.",
            font=("", 10), text_color="gray50", anchor="w", justify="left",
        ).grid(row=2, column=0, columnspan=3, padx=10, pady=(0, 10), sticky="w")

        # Action buttons row
        btn_row = ctk.CTkFrame(f, fg_color="transparent")
        btn_row.grid(row=3, column=0, columnspan=3, padx=10, pady=(0, 10), sticky="w")

        ctk.CTkButton(
            btn_row, text="🔬  Test OCR on a File",
            width=170, height=30, font=("Segoe UI", 11),
            fg_color="#2563EB", hover_color="#1d4ed8",
            corner_radius=6, command=self._test_ocr,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            btn_row, text="📤  Export Training Data",
            width=170, height=30, font=("Segoe UI", 11),
            fg_color="#49234F", hover_color="#6a2f5c",
            corner_radius=6, command=self._export_training,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            btn_row, text="📥  Import Saved Corrections",
            width=185, height=30, font=("Segoe UI", 11),
            fg_color="transparent", border_width=1,
            border_color=("gray70", "gray50"),
            text_color=("gray30", "gray70"),
            hover_color=("gray88", "gray25"),
            corner_radius=6, command=self._import_training,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            btn_row, text="📦  Import Training Dataset",
            width=185, height=30, font=("Segoe UI", 11),
            fg_color="#1E4D2B", hover_color="#2d6e3e",
            corner_radius=6, command=self._import_dataset,
        ).pack(side="left")

    def _training_label(self) -> str:
        from ocr.feedback import count as _c
        n = _c()
        if n == 0:
            return "No training samples yet.  Correct OCR fields and click \"Save as Training Sample\" to start."
        return f"{n} training sample{'s' if n != 1 else ''} saved  ✓"

    def _refresh_training_count(self) -> None:
        if hasattr(self, "_training_count_lbl"):
            self._training_count_lbl.configure(text=self._training_label())

    def _test_ocr(self) -> None:
        """Let the user pick a PDF/TIF, run OCR, and open the eRx review dialog."""
        from ocr.engine import ocr_engine_status
        if not ocr_engine_status()["installed"]:
            if getattr(sys, "frozen", False):
                messagebox.showerror(
                    "OCR Engine Not Bundled",
                    "The OCR engine is not included in this build of FaxBridge.\n\n"
                    "Download the latest installer from GitHub to get a build\n"
                    "with OCR bundled — no Python installation required:\n\n"
                    "  github.com/BC-Pharmacy-Softwares/faxbridge/releases",
                )
            else:
                messagebox.showerror(
                    "OCR Engine Not Installed",
                    "The OCR engine must be installed before you can test OCR.\n\n"
                    "Steps:\n"
                    "  1. Make sure Python is installed (click 'Get Python first ↗' if unsure)\n"
                    "  2. Click  'Install OCR Engine'  in the OCR section above\n"
                    "  3. Wait for the green  ✓ Installed  status\n"
                    "  4. Then click 'Test OCR on a File' again\n\n"
                    "TIF files from Windows Fax and image-only PDFs both require\n"
                    "the OCR engine — text-layer PDFs work without it.",
                )
            return
        path = filedialog.askopenfilename(
            title="Choose a fax PDF or TIF to test OCR",
            filetypes=[("Fax files", "*.pdf *.tif *.tiff"), ("All files", "*.*")],
        )
        if not path:
            return

        def _run():
            from pathlib import Path as _Path
            from ocr.engine import extract_text
            from ocr.parser import parse_prescription
            try:
                text, method = extract_text(_Path(path))
                if method.startswith("error:"):
                    err_detail = method[6:].strip()
                    self.after(0, messagebox.showerror, "OCR Failed",
                               f"The OCR engine ran but could not process the file.\n\n"
                               f"Error detail:\n{err_detail}\n\n"
                               f"This usually means the OCR model files are missing from\n"
                               f"this build. Download the latest FaxBridge installer from:\n"
                               f"github.com/BC-Pharmacy-Softwares/faxbridge/releases")
                    return
                fields = parse_prescription(text, config=self.config)
                fields["note"] = f"Test OCR ({method}): {_Path(path).name}"
                self.after(0, self._open_review, fields, path)
            except Exception as e:
                self.after(0, messagebox.showerror, "OCR Error", str(e))

        threading.Thread(target=_run, daemon=True).start()

    def _open_review(self, fields: dict, path: str) -> None:
        from ui.dialogs.erx_review import ErxReviewDialog
        dlg = ErxReviewDialog(self.winfo_toplevel(), self.config, fields, fax_path=path)
        # Refresh count after dialog closes (user may have saved a correction)
        self.after(500, self._refresh_training_count)

    def _export_training(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Export training data",
            defaultextension=".zip",
            filetypes=[("Zip archive", "*.zip")],
            initialfile="faxbridge_training.zip",
        )
        if not path:
            return
        try:
            from ocr.feedback import export_zip
            n = export_zip(path)
            messagebox.showinfo("Export Complete",
                                f"Exported {n} training sample{'s' if n != 1 else ''} to:\n{path}\n\n"
                                "Copy this file to any new machine and use Import Training Data.")
        except Exception as e:
            messagebox.showerror("Export Failed", str(e))

    def _import_training(self) -> None:
        path = filedialog.askopenfilename(
            title="Import Saved Corrections",
            filetypes=[("Zip archive", "*.zip"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            from ocr.feedback import import_zip
            summary = import_zip(path)
            self._refresh_training_count()
            if summary.new_samples > 0 or summary.updated_samples > 0:
                msg = (
                    f"Import complete.\n\n"
                    f"  New:        {summary.new_samples}\n"
                    f"  Updated:    {summary.updated_samples}\n"
                    f"  Duplicates: {summary.identical_duplicates} (skipped)\n"
                    f"  Skipped:    {summary.skipped}\n"
                )
                if summary.invalid:
                    msg += f"  Invalid:    {summary.invalid}\n"
                messagebox.showinfo("Import Complete", msg)
            else:
                messagebox.showinfo("Nothing New",
                                    "All samples in that archive are already in your training folder.")
        except Exception as e:
            messagebox.showerror("Import Failed", str(e))

    def _import_dataset(self) -> None:
        path = filedialog.askopenfilename(
            title="Import OCR Training Dataset",
            filetypes=[("Zip archive", "*.zip"), ("All files", "*.*")],
        )
        if not path:
            return

        def _run():
            try:
                from ocr.dataset_importer import import_training_dataset
                summary = import_training_dataset(path, dry_run=False, run_ocr=True)
                self.after(0, self._show_dataset_result, summary)
            except Exception as e:
                self.after(0, messagebox.showerror, "Import Failed", str(e))

        threading.Thread(target=_run, daemon=True).start()

    def _show_dataset_result(self, summary) -> None:
        from ocr.dataset_importer import DatasetSummary
        s = summary
        if s.total_manifest_entries == 0:
            messagebox.showerror("Import Failed",
                                 "No manifest entries found.\n\n"
                                 "Make sure you selected a structured OCR training dataset ZIP\n"
                                 "(not a saved-corrections ZIP — use 'Import Saved Corrections' for those).")
            return

        msg = (
            f"Dataset import complete.\n\n"
            f"  Manifest entries: {s.total_manifest_entries}\n"
            f"  Matched pairs:    {s.matched_pairs}\n"
            f"  Train:            {s.imported_train}\n"
            f"  Validation:       {s.imported_validation}\n"
            f"  Test:             {s.imported_test}\n"
            f"  OCR method:       {s.ocr_method}\n"
        )
        if s.invalid or s.skipped:
            msg += f"\n  Invalid:          {s.invalid}\n"
            msg += f"  Skipped:          {s.skipped}\n"
        msg += (
            f"\nDataset ID: {s.dataset_id[:8]}…\n\n"
            f"Synthetic data stored separately — will not appear in WinRx."
        )
        messagebox.showinfo("Dataset Import Complete", msg)

    def _section_outbound(self) -> None:
        self._header("OUTBOUND")
        f = self._card()

        # Migrate old stored values to new display names
        _legacy = {"brother": "Printer", "winfax": "Printer",
                   "modem": "Windows Fax", "srfax": "SRFax", "voip": "VoIP"}
        stored = getattr(self.config, "outbound_method", "Printer")
        display_val = _legacy.get(stored, stored)

        ctk.CTkLabel(f, text="Send Method", width=170, anchor="w").grid(
            row=0, column=0, padx=(10, 4), pady=7, sticky="w")
        self._vars["outbound_method"] = ctk.StringVar(value=display_val)
        ctk.CTkOptionMenu(
            f, variable=self._vars["outbound_method"],
            values=["Printer", "SRFax", "Windows Fax", "VoIP", "RingCentral/TELUS"],
            width=200,
            command=self._on_method_change,
        ).grid(row=0, column=1, padx=(0, 10), pady=7, sticky="w")

        # ── Printer sub-frame ────────────────────────────────────────────────
        self._printer_frame = ctk.CTkFrame(f, fg_color="transparent")
        self._printer_frame.grid(row=1, column=0, columnspan=3, sticky="ew")
        self._printer_frame.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(self._printer_frame, text="Fax Printer Name", width=170, anchor="w").grid(
            row=0, column=0, padx=(10, 4), pady=7, sticky="w")
        self._vars["printer_name"] = ctk.StringVar(
            value=getattr(self.config, "printer_name", ""))
        ctk.CTkEntry(self._printer_frame, textvariable=self._vars["printer_name"],
                     placeholder_text="e.g. Fax  or  Canon Fax").grid(
            row=0, column=1, padx=(0, 6), pady=7, sticky="ew")
        ctk.CTkButton(self._printer_frame, text="Pick…", width=70,
                      command=self._pick_printer).grid(row=0, column=2, padx=(0, 10), pady=7)

        # ── Windows Fax sub-frame ────────────────────────────────────────────
        self._winfax_frame = ctk.CTkFrame(f, fg_color="transparent")
        self._winfax_frame.grid(row=1, column=0, columnspan=3, sticky="ew")
        self._winfax_frame.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(self._winfax_frame, text="Modem Device", width=170, anchor="w").grid(
            row=0, column=0, padx=(10, 4), pady=7, sticky="w")
        self._vars["modem_fax_device_name"] = ctk.StringVar(
            value=getattr(self.config, "modem_fax_device_name", ""))
        ctk.CTkEntry(self._winfax_frame, textvariable=self._vars["modem_fax_device_name"],
                     placeholder_text="e.g. CX11252  (leave blank for auto)").grid(
            row=0, column=1, padx=(0, 6), pady=7, sticky="ew")
        ctk.CTkButton(self._winfax_frame, text="Detect…", width=70,
                      command=self._detect_fax_devices).grid(row=0, column=2, padx=(0, 10), pady=7)

        ctk.CTkLabel(self._winfax_frame, text="Dial Prefix", width=170, anchor="w").grid(
            row=1, column=0, padx=(10, 4), pady=7, sticky="w")
        self._vars["fax_dial_prefix"] = ctk.StringVar(
            value=getattr(self.config, "fax_dial_prefix", "") or "None")
        ctk.CTkOptionMenu(
            self._winfax_frame,
            variable=self._vars["fax_dial_prefix"],
            values=["None", "1", "9", "9,1"],
            width=120,
        ).grid(row=1, column=1, padx=(0, 6), pady=7, sticky="w")
        ctk.CTkLabel(
            self._winfax_frame,
            text="Prepended to every outgoing fax number",
            font=("", 10), text_color="gray", anchor="w",
        ).grid(row=1, column=2, padx=(0, 10), pady=7, sticky="w")

        # ── SRFax sub-frame ───────────────────────────────────────────────────
        self._srfax_frame = ctk.CTkFrame(f, fg_color="transparent")
        self._srfax_frame.grid(row=1, column=0, columnspan=3, sticky="ew")
        self._srfax_frame.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(
            self._srfax_frame,
            text="Leave blank to auto-read from WinRx SRFAX table",
            font=("", 10), text_color="gray", anchor="w",
        ).grid(row=0, column=0, columnspan=3, padx=10, pady=(6, 0), sticky="w")
        self._field(self._srfax_frame, "SRFax Access ID",   "srfax_access_id",  "",            row=1)
        self._field(self._srfax_frame, "SRFax Password",    "srfax_access_pwd", "",            row=2, password=True)
        self._field(self._srfax_frame, "Caller ID (fax #)", "srfax_caller_id",  "17805550101", row=3)

        # ── VoIP sub-frame ────────────────────────────────────────────────────
        self._voip_frame = ctk.CTkFrame(f, fg_color="transparent")
        self._voip_frame.grid(row=1, column=0, columnspan=3, sticky="ew")
        self._voip_frame.grid_columnconfigure(1, weight=1)
        self._field(self._voip_frame, "SIP Server",   "voip_sip_server",  "sip.voip.ms",  row=0)
        self._field(self._voip_frame, "SIP Port",     "voip_sip_port",    "5060",          row=1)
        self._field(self._voip_frame, "Username",     "voip_username",    "",              row=2)
        self._field(self._voip_frame, "Password",     "voip_password",    "",              row=3, password=True)
        self._field(self._voip_frame, "From Number",  "voip_from_number", "17805550101",   row=4)
        ctk.CTkLabel(
            self._voip_frame,
            text="Recommended: VoIP.ms (Canadian SIP provider) — supports real PSTN fax numbers",
            font=("", 10), text_color="gray", anchor="w",
        ).grid(row=5, column=0, columnspan=3, padx=10, pady=(2, 4), sticky="w")
        ctk.CTkButton(
            self._voip_frame, text="Check Dependencies", width=160,
            command=self._check_voip_deps,
        ).grid(row=6, column=0, columnspan=3, padx=10, pady=(4, 10), sticky="w")

        # ── RingCentral/TELUS sub-frame ──────────────────────────────────────
        self._ringcentral_frame = rc = ctk.CTkFrame(f, fg_color="transparent")
        rc.grid(row=1, column=0, columnspan=3, sticky="ew")
        rc.grid_columnconfigure(1, weight=1)

        def _hint(text: str, row: int) -> None:
            ctk.CTkLabel(rc, text=text, font=("", 10), text_color="gray", anchor="w").grid(
                row=row, column=1, columnspan=2, padx=(0, 10), sticky="w")

        self._field(rc, "Client ID",     "ringcentral_client_id",     row=0)
        self._field(rc, "Client Secret", "ringcentral_client_secret", row=1, password=True)
        self._field(rc, "JWT",           "ringcentral_jwt",           row=2, password=True)
        _hint("From developers.ringcentral.com, signed in as the user who owns the fax number", 3)

        ctk.CTkLabel(rc, text="Receiving", width=170, anchor="w").grid(
            row=4, column=0, padx=(10, 4), pady=7, sticky="w")
        self._vars["ringcentral_receive"] = ctk.BooleanVar(value=self.config.ringcentral_receive)
        ctk.CTkCheckBox(
            rc, text="Download received faxes into the Inbound Fax Folder",
            variable=self._vars["ringcentral_receive"],
        ).grid(row=4, column=1, columnspan=2, padx=(0, 10), pady=7, sticky="w")
        _hint("Turn on for one PC only, or faxes arrive twice. Stays on if you change Send Method.", 5)

        test_row = ctk.CTkFrame(rc, fg_color="transparent")
        test_row.grid(row=6, column=0, columnspan=3, padx=10, pady=(6, 10), sticky="w")
        ctk.CTkButton(
            test_row, text="Test Connection", width=140, height=30,
            fg_color="#2563EB", hover_color="#1d4ed8",
            font=("Segoe UI", 11),
            command=self._test_ringcentral,
        ).pack(side="left", padx=(0, 12))
        self._rc_status_lbl = ctk.CTkLabel(
            test_row, text="", font=("Segoe UI", 11), anchor="w",
            wraplength=420, justify="left")
        self._rc_status_lbl.pack(side="left")

        # Apply initial show/hide state
        self._on_method_change(display_val)

    def _on_method_change(self, value: str) -> None:
        if not hasattr(self, "_printer_frame"):
            return
        frames = {
            "Printer":     self._printer_frame,
            "Windows Fax": self._winfax_frame,
            "SRFax":       self._srfax_frame,
            "VoIP":        self._voip_frame,
            "RingCentral/TELUS": self._ringcentral_frame,
        }
        for method, frame in frames.items():
            if method == value:
                frame.grid()
            else:
                frame.grid_remove()

    def _test_ringcentral(self) -> None:
        """Sign in with the current field values (without saving first)."""
        from dataclasses import replace

        self._rc_status_lbl.configure(text="Signing in…", text_color=("gray50", "gray60"))
        config = replace(self.config, **{
            key: self._vars[key].get()
            for key in ("ringcentral_client_id", "ringcentral_client_secret", "ringcentral_jwt")
        })

        def _show(text: str, color: str) -> None:
            self.after(0, lambda: self._rc_status_lbl.configure(text=text, text_color=color))

        def _run():
            try:
                from outbound.ringcentral import check_connection
                check_connection(config)
                _show("✓  Signed in — the fax inbox can be read", "#16A34A")
            except Exception as e:
                logger.warning("RingCentral test connection failed: %s", e)
                _show(f"✗  {str(e)[:180]}", "#DC2626")

        threading.Thread(target=_run, daemon=True).start()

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

        dlg = ctk.CTkToplevel(self)
        dlg.title("Fax Devices")
        dlg.geometry("440x300")
        dlg.grab_set()

        ctk.CTkLabel(dlg, text="Select a device:", anchor="w").pack(
            padx=16, pady=(16, 8), anchor="w")

        frame = ctk.CTkScrollableFrame(dlg)
        frame.pack(fill="both", expand=True, padx=16, pady=(0, 12))

        def _select(name: str) -> None:
            self._vars["modem_fax_device_name"].set(name)
            dlg.destroy()

        for d in devices:
            ctk.CTkButton(
                frame, text=d, anchor="w", fg_color="transparent",
                border_width=1, hover_color=("gray85", "gray25"),
                text_color=("gray10", "gray90"),
                command=lambda n=d: _select(n),
            ).pack(fill="x", pady=3)


    def _section_company(self) -> None:
        self._header("COMPANY  (cover page)")
        f = self._card()
        self._field(f, "Company Name",   "company_name",    "Your Pharmacy Name",       row=0)
        self._field(f, "Address",        "company_address", "123 Main St, Edmonton AB", row=1)
        self._field(f, "Phone",          "company_phone",   "780-555-0100",             row=2)
        self._field(f, "Fax",            "company_fax",     "780-555-0101",             row=3)
        self._field(f, "Sender Name",    "sender_name",     "Pharmacist Name",          row=4)
        self._field(f, "Logo (PNG/JPG)", "company_logo",    "",
                    browse="file", row=5)


    # ── Helpers ──────────────────────────────────────────────────────────────

    def _header(self, title: str) -> None:
        ctk.CTkLabel(self._page, text=title, font=("", 12, "bold")).pack(
            anchor="w", padx=6, pady=(14, 4))

    def _card(self) -> ctk.CTkFrame:
        f = ctk.CTkFrame(self._page, corner_radius=8)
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
        password: bool = False,
    ) -> None:
        ctk.CTkLabel(parent, text=label, width=170, anchor="w").grid(
            row=row, column=0, padx=(10, 4), pady=7, sticky="w")

        var = ctk.StringVar(value=getattr(self.config, key, ""))
        self._vars[key] = var

        entry = ctk.CTkEntry(
            parent, textvariable=var, placeholder_text=placeholder,
            show="●" if password else "",
        )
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
            val = var.get()
            if key == "fax_dial_prefix" and val == "None":
                val = ""
            setattr(self.config, key, val)
        self.config.save()
        if self._save_cb:
            self._save_cb()
        messagebox.showinfo("Saved", "Settings saved successfully.")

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

