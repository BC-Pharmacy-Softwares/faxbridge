import json
import os
from pathlib import Path
from dataclasses import dataclass, field, asdict

CONFIG_DIR = Path(os.environ.get("APPDATA", Path.home())) / "FaxBridge"
CONFIG_FILE = CONFIG_DIR / "config.json"


@dataclass
class Config:
    # Inbound
    fax_receive_folder: str = ""
    winrx_fax_folder: str = ""
    winrx_pdf_folder: str = ""   # where WinRx moves imported faxes; WinRx Inbound reads from here
    auto_copy_inbound: bool = True

    # Outbound
    outbound_method: str = "Printer"       # "Printer" | "SRFax" | "Windows Fax" | "VoIP" | "RingCentral/TELUS"
    printer_name: str = ""

    # RingCentral / TELUS Business Connect (JWT sign-in)
    ringcentral_client_id:     str = ""
    ringcentral_client_secret: str = ""
    ringcentral_jwt:           str = ""
    ringcentral_server:        str = "https://platform.ringcentral.com"
    ringcentral_receive:       bool = False   # download received faxes into the Inbound Fax Folder

    # SRFax (leave blank to use credentials from WinRx SRFAX table)
    srfax_access_id:  str = ""
    srfax_access_pwd: str = ""
    srfax_caller_id:  str = ""

    # Company info (cover page)
    company_name: str = ""
    company_address: str = ""
    company_phone: str = ""
    company_fax: str = ""
    company_logo: str = ""
    sender_name: str = ""

    # Inbound format: "original" | "pdf" | "tif"
    save_format: str = "original"

    # WinRx outgoing fax jobs folder
    outgoing_fax_folder: str = r"D:\WinRX\pdf\FAXES\Outgoing Fax"
    auto_monitor_outgoing: bool = True

    # WinRx SQL Server connection
    sql_server:   str = r"localhost\SQLEXPRESS"
    sql_database: str = "winrxdata"
    # Leave blank to use Windows Authentication (Trusted_Connection)
    sql_username: str = ""
    sql_password: str = ""

    # OCR / eRx
    ocr_enabled: bool = True
    ocr_auto_trigger: bool = False   # auto-run OCR + open eRx dialog on every incoming fax
    erx_assign_user: str = "DB"     # WinRx user code (3 letters) that faxed eRx are assigned to
    erx_branch: str = "A"            # WinRx branch code written on faxed eRx


    # VoIP (SIP + T.30 over G.711 RTP — requires pyVoIP + SpanDSP)
    voip_sip_server:  str = ""
    voip_sip_port:    str = "5060"
    voip_username:    str = ""
    voip_password:    str = ""
    voip_from_number: str = ""

    # Modem (Windows Fax Service / FaxComEx)
    modem_fax_device_name: str = ""    # fragment of device name shown in Windows Fax and Scan

    fax_resolution: str = "standard"   # standard | fine | superfine (Windows Fax modem)

    # Dial prefix prepended to fax numbers for Windows Fax / modem sends
    # "" = none  |  "1" = long distance  |  "9" = outside line  |  "9,1" = outside + long distance
    fax_dial_prefix: str = ""

    # Send Log "Clear Log": entries dated at or before this ISO timestamp are hidden
    send_log_cleared_at: str = ""


    @classmethod
    def load(cls) -> "Config":
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if CONFIG_FILE.exists():
            try:
                with open(CONFIG_FILE) as f:
                    data = json.load(f)
                known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
                return cls(**known)
            except Exception:
                pass
        return cls()

    def save(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        with open(CONFIG_FILE, "w") as f:
            json.dump(asdict(self), f, indent=2)
