# PharmAid FaxBridge

> Inbound & outbound fax management for WinRx pharmacies — by [PharmAid](https://www.pharmaid.ca)

FaxBridge is a Windows desktop application that connects your Brother fax receive folder to WinRx and lets you send outbound faxes through Brother PC-FAX or SRFax cloud — all with PharmAid branding, professional cover pages, and automatic WinRx doctor lookup.

---

## Download

**[⬇ Download latest FaxBridge.exe →](https://github.com/BC-Pharmacy-Softwares/faxbridge/releases/latest)**

> Windows 10 / 11 — no Python installation required

---

## Features

| Feature | Detail |
|---|---|
| **Inbound monitoring** | Watches Brother fax receive folder; copies PDF / TIF automatically to WinRx fax folder |
| **Deduplication** | Name + size key prevents double-copies across restarts |
| **Outbound (Brother)** | Prints to Brother PC-FAX v.3.2; auto-fills fax number + clicks Start |
| **Outbound (SRFax)** | Sends via SRFax cloud API; reads credentials from WinRx SRFAX table or config |
| **Cover page** | Professional PDF — your logo, company info, TO/FROM/RE/PAGES/NOTES grid |
| **Doctor Lookup** | Queries WinRx DOCTOR table (DRFAX, DRSURNAME, DRGIVEN) in real time |
| **System tray** | Runs silently; hides to tray on close |
| **Settings** | Configurable folders, company details, logo, printer, SQL Server, SRFax credentials |

---

## Installation

1. Download `FaxBridge.exe` from [Releases](https://github.com/pharmaid/faxbridge/releases/latest)
2. Run the installer — no Python or dependencies required
3. On first launch, go to **Settings** and configure:
   - Brother inbound fax folder (e.g. `C:\Users\User\Documents\Brother\Received`)
   - WinRx fax folder (e.g. `C:\WinRx\FaxIn`)
   - Company name, address, phone, fax, logo
   - Outbound method: **Brother PC-FAX** or **SRFax**
4. Click **Save Settings**, then **Start Watching** on the Inbound tab

Config is stored at `%APPDATA%\FaxBridge\config.json`.  
Logs are at `%APPDATA%\FaxBridge\faxbridge.log`.

---

## SRFax Setup

FaxBridge reads SRFax credentials in this order:

1. **Settings tab** — enter your SRFax Access ID, Password, and Caller ID directly
2. **WinRx SRFAX table** — if the fields are left blank, FaxBridge reads  
   `SRFAXSETTING1` (access_id), `SRFAXSETTING2` (access_pwd), `SRFAXSETTING3` (caller_id)  
   from the WinRx database automatically

Change **Send Method** in Settings → Outbound to `srfax` to enable cloud sending.

---

## Building from source

Requirements: Python 3.11+, Windows (for the Brother / win32 modules)

```bash
git clone https://github.com/BC-Pharmacy-Softwares/faxbridge.git
cd faxbridge
pip install -r requirements.txt
python main.py          # run directly
```

To build the .exe:

```bash
build.bat               # installs deps + runs PyInstaller
# output: dist\FaxBridge\FaxBridge.exe
```

Or use the GitHub Actions release workflow — push a tag `v*` to trigger an automatic build.

---

## Architecture

```
faxbridge/
├── main.py                 Entry point
├── config.py               JSON config (AppData/FaxBridge/config.json)
├── inbound/
│   ├── watcher.py          watchdog observer (PDF/TIF/TIFF)
│   └── copier.py           Copy + dedup (name:size key)
├── outbound/
│   ├── coverpage.py        reportlab PDF cover page
│   ├── brother.py          Brother PC-FAX dialog automation (win32gui)
│   ├── sender.py           Brother orchestrator (background thread)
│   └── srfax.py            SRFax cloud API sender
├── db/
│   └── winrx.py            DOCTOR table lookup + SRFAX credentials
└── ui/
    ├── app.py              Main CTk window
    ├── tray.py             pystray tray icon
    └── tabs/
        ├── inbound_tab.py
        ├── outbound_tab.py
        └── settings_tab.py
```

---

## Powered by [PharmAid](https://www.pharmaid.ca)

> Digital healthcare intelligence for patients, pharmacists and healthcare professionals in BC.
