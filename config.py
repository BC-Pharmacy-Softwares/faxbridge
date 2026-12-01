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
    auto_copy_inbound: bool = True

    # Outbound
    outbound_method: str = "brother"       # "brother" | "winfax" | "srfax"
    printer_name: str = "Brother PC-FAX v.3.2"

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

    # OCR / eRx
    ocr_enabled: bool = True

    # Claude API (optional — improves prescription field extraction)
    claude_api_key: str = ""
    claude_model:   str = "claude-haiku-5-5"   # haiku: low-cost per fax; change to claude-opus-5-5 for max accuracy

    # VoIP (SIP + T.30 over G.711 RTP — requires pyVoIP + SpanDSP)
    voip_sip_server:  str = ""
    voip_sip_port:    str = "5060"
    voip_username:    str = ""
    voip_password:    str = ""
    voip_from_number: str = ""

    # Modem (Windows Fax Service / FaxComEx)
    modem_fax_device_name: str = ""    # fragment of device name shown in Windows Fax and Scan

    # Brother device (EWS web interface)
    brother_ip: str = ""
    brother_admin_pwd: str = ""
    fax_resolution: str = "standard"   # standard | fine | superfine
    real_time_tx: bool = False
    auto_redial: bool = True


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
