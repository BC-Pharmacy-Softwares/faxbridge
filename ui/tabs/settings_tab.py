import customtkinter as ctk
from tkinter import filedialog, messagebox
from typing import Callable, Optional
import db.winrx as winrx_db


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
        self._section_outbound()
        self._section_company()
        self._section_database()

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
        self._header("WINRX OUTGOING  (network fax jobs)")
        f = self._card()
        self._field(f, "Outgoing Fax Jobs Folder", "outgoing_fax_folder",
                    r"D:\WinRX\pdf\FAXES\Outgoing Fax", browse="folder", row=0)

        self._vars["auto_monitor_outgoing"] = ctk.BooleanVar(
            value=getattr(self.config, "auto_monitor_outgoing", True))
        ctk.CTkCheckBox(
            f, text="Auto-start monitoring on launch",
            variable=self._vars["auto_monitor_outgoing"],
        ).grid(row=1, column=0, columnspan=3, padx=10, pady=(4, 10), sticky="w")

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
            values=["brother", "srfax"],
            width=160,
        )
        method_menu.grid(row=0, column=1, padx=(0, 10), pady=7, sticky="w")

        # Printer name row with Pick button
        ctk.CTkLabel(f, text="Printer Name (Brother)", width=170, anchor="w").grid(
            row=1, column=0, padx=(10, 4), pady=7, sticky="w")
        self._vars["printer_name"] = ctk.StringVar(
            value=getattr(self.config, "printer_name", "Brother PC-FAX v.3.2"))
        ctk.CTkEntry(f, textvariable=self._vars["printer_name"]).grid(
            row=1, column=1, padx=(0, 6), pady=7, sticky="ew")
        ctk.CTkButton(f, text="Pick…", width=70,
                      command=self._pick_printer).grid(
            row=1, column=2, padx=(0, 10), pady=7)

        # SRFax credentials
        ctk.CTkLabel(f, text="── SRFax credentials ──", width=170,
                     text_color="gray", anchor="w").grid(
            row=2, column=0, columnspan=3, padx=10, pady=(12, 2), sticky="w")
        ctk.CTkLabel(f, text="Leave blank to auto-read from WinRx SRFAX table",
                     font=("", 10), text_color="gray", anchor="w").grid(
            row=3, column=0, columnspan=3, padx=10, pady=(0, 6), sticky="w")

        self._field(f, "SRFax Access ID",    "srfax_access_id",  "", row=4)
        self._field(f, "SRFax Password",     "srfax_access_pwd", "", row=5)
        self._field(f, "Caller ID (fax #)",  "srfax_caller_id",  "17805550101", row=6)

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

    def _section_database(self) -> None:
        self._header("DATABASE  (doctor lookup)")
        f = self._card()
        self._field(f, "SQL Server",     "db_server", r"SERVERNAME\SQLEXPRESS", row=0)
        self._field(f, "Database Name",  "db_name",   "winrxdata",               row=1)

        ctk.CTkButton(
            f, text="Test Connection", width=130,
            fg_color="transparent", border_width=1,
            command=self._test_db,
        ).grid(row=2, column=1, padx=(0, 10), pady=(4, 10), sticky="w")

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

    def _test_db(self) -> None:
        # Grab current values without saving
        server = self._vars.get("db_server", ctk.StringVar()).get()
        db = self._vars.get("db_name", ctk.StringVar()).get()
        ok, msg = winrx_db.test_connection(server, db)
        if ok:
            messagebox.showinfo("Connection OK", msg)
        else:
            messagebox.showerror("Connection Failed", msg)
