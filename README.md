# FaxBridge

**Inbound & outbound fax management for WinRx pharmacies.**  
Built by [PharmAid](https://pharmaid.ca) · [Releases](https://github.com/BC-Pharmacy-Softwares/faxbridge/releases)

---

## What it does

FaxBridge sits between your fax source (Brother copier, Windows Fax modem, SRFax cloud) and WinRx, handling both directions automatically:

| Direction | Flow |
|-----------|------|
| **Inbound** | Watches your fax receive folder → copies PDFs/TIFs into WinRx → inserts a row in `WINMAIL_RECEIVED` so the fax appears in the WinRx inbox |
| **Outbound** | Watches WinRx's outgoing fax jobs folder → parses each XML job → sends the fax → updates the status in `WINMAIL_SENDLOG` |
| **OCR → eRx** | Runs optical character recognition on inbound prescription faxes → pre-fills electronic prescription fields → pharmacist reviews and confirms in one click |

---

## Installation

### Requirements

- Windows 10 / 11
- WinRx installed and running
- Python 3.11+ **or** the pre-built `FaxBridge.exe` from [Releases](https://github.com/BC-Pharmacy-Softwares/faxbridge/releases)
- ODBC Driver 17 for SQL Server ([download](https://aka.ms/odbc17)) — required for WinRx SQL connectivity

### Running from the .exe (recommended)

1. Download `FaxBridge.exe` from the latest release.
2. Place it anywhere (e.g. `C:\Program Files\PharmAid\FaxBridge\`).
3. Double-click to launch. FaxBridge lives in the system tray.
4. Open **Settings** and fill in the folders and SQL connection.

### Running from source

```bash
pip install -r requirements.txt
python main.py
```

---

## First-time setup (Settings tab)

### INBOUND

| Field | What to enter |
|-------|---------------|
| **Inbound Fax Folder** | The folder where your fax machine / copier drops received faxes (e.g. `D:\Inbound_Fax\Inbox`) |
| **WinRx Fax Folder** | WinRx's inbound fax folder — where WinRx expects to find received faxes (e.g. `Z:\FAXES\Inbound fax`) |
| **Save Format** | `original` keeps the file as-is; `pdf` converts TIFs to PDF; `tif` converts PDFs to TIF |
| **Auto-copy on startup** | Tick to start watching automatically when FaxBridge launches |

Click **Start Watching** on the Inbound tab to begin. The green dot confirms it is running.  
Use **Scan Now** to process any files already in the folder without waiting for new arrivals.

---

### WINRX (SQL Server + outgoing fax jobs)

| Field | What to enter |
|-------|---------------|
| **SQL Server** | Your WinRx SQL Server instance (e.g. `SERVERNAME\SQLEXPRESS`) |
| **Database** | Usually `winrxdata` |
| **Outgoing Fax Jobs Folder** | Where WinRx writes XML fax job files (e.g. `Z:\pdf\FAXES\Outgoing Fax`) |
| **Auto-start monitoring** | Tick to watch this folder automatically on launch |

WinRx uses Windows Authentication — no username/password needed as long as you are logged in as a Windows user that has access to the SQL Server.

---

### OCR / eRx (fax → electronic prescription)

FaxBridge can read a received prescription fax and extract patient, drug, and prescriber information — ready to create an electronic prescription in WinRx in one click.

| Setting | Purpose |
|---------|---------|
| **Enable 'OCR → eRx' button** | Shows the green OCR button in the Fax Inbox tab |
| **Auto-run OCR on every incoming fax** | Opens the eRx review dialog automatically as each fax arrives (off by default) |

**Text-layer PDFs** (most modern fax-to-email services) are read instantly with no extra install.  
**Image-only PDFs and TIF files** (plain modem faxes, Windows Fax Service, scanned paper) require the OCR engine:

```
Settings → OCR / eRx → Install OCR Engine
```

This installs `rapidocr-onnxruntime` (~30 MB, pure Python, no GPU needed).

> **Python required for OCR engine install.**  
> If the button shows an error, install Python first:  
> 1. Go to [python.org/downloads](https://www.python.org/downloads/) → Download Python 3.12  
> 2. Run the installer — **tick "Add Python to PATH"**  
> 3. Restart FaxBridge, then click Install OCR Engine again  
> Or use the **"Get Python first ↗"** button that appears next to Install OCR Engine.

#### Windows Fax Service — incoming fax folder

Windows Fax Service saves received faxes as **multi-page TIF files** (not PDF).  
To have FaxBridge process them automatically:

1. Open **Windows Fax and Scan** → Tools → Fax Settings → Routing  
2. Note or set the folder where received faxes are saved  
   (default: `C:\Users\<user>\Documents\Fax\Personal Faxes`)  
3. Enter that path as the **Inbound Fax Folder** in FaxBridge Settings  
4. Click **Start Watching** — FaxBridge picks up each TIF as it arrives

The OCR engine must be installed to extract text from TIF files.

---

### OCR TRAINING DATA

The more you correct OCR results, the smarter FaxBridge gets — with **no data ever leaving your machine** (fully PIPA compliant).

**How to train:**

1. Open a fax in the **Fax Inbox** tab.
2. Click **OCR → eRx** to run extraction.
3. Correct any wrong fields in the review dialog.
4. Click **Save as Training Sample** (amber button).

After 3–5 corrections for a clinic's form, FaxBridge recognises that form and pre-fills it automatically.

**Test OCR without waiting for a live fax:**

```
Settings → OCR Training Data → Test OCR on a File
```

Pick any existing PDF or TIF from your system. The OCR result opens in the review dialog so you can correct and save it as a training sample right away.

**Training data location:**

```
%APPDATA%\FaxBridge\training\
```

This folder is **not touched by reinstalls or upgrades** — your training data persists automatically.

**Moving to a new machine:**

```
Settings → OCR Training Data → Export Training Data   (saves a .zip)
```

Copy the zip to the new machine, then:

```
Settings → OCR Training Data → Import Training Data
```

Full accuracy from day one on the new system.

---

### OUTBOUND — Send Method

| Method | When to use |
|--------|-------------|
| **Printer** | Print-to-fax printer (Windows Fax and Scan configured as a fax printer) |
| **SRFax** | Cloud fax via srfax.com — enter your SRFax credentials below |
| **Windows Fax** | Modem connected to the PC running Windows Fax Service |
| **VoIP** | SIP T.38 / T.30 over G.711 — requires pyVoIP and SpanDSP |

---

## Tabs at a glance

| Tab | What it shows |
|-----|---------------|
| **Fax Inbox** | Received faxes from `WINMAIL_RECEIVED` with built-in PDF viewer and OCR → eRx button |
| **Inbound** | Live log of files copied from the fax folder to WinRx; Start/Stop watching; Scan Now |
| **WinRx Outgoing** | Live log of outbound fax jobs processed from the WinRx jobs folder |
| **Send Fax** | Manual outbound fax — enter a number, attach a PDF, send directly |
| **Send Log** | History of sent faxes from `WINMAIL_SENDLOG` |
| **Settings** | All configuration |

---

## Troubleshooting

### Fax Inbox shows "No faxes found"

- Check that FaxBridge can reach SQL Server: verify the **SQL Server** and **Database** fields in Settings.
- Make sure ODBC Driver 17 for SQL Server is installed.
- Check `%APPDATA%\FaxBridge\faxbridge.log` for the exact error.

### "Printer '' not found" when sending

- Go to Settings → Outbound → **Fax Printer Name** and enter the exact name of your fax printer (e.g. `Fax`, `Brother MFC-xxxx`).
- Run `Settings → Outbound → Pick…` to choose from installed printers.

### WinRx still shows "Send in Progress"

FaxBridge updates `WINMAIL_SENDLOG` after sending. If it stays stuck:
- Confirm the **Outgoing Fax Jobs Folder** in Settings matches what WinRx writes to.
- Check the log for `update_send_status` warnings.

### Changing the inbound path has no effect

Pull the latest update (v1.2.6+). Earlier versions required a restart after changing the path; this is fixed.

### Multiple FaxBridge windows / tray icons

Pull v1.2.8+. A single-instance lock now prevents this.

### OCR opens a second FaxBridge window

Pull v1.2.8+. The "Install OCR Engine" button in earlier versions accidentally launched the app again when running as a frozen .exe.

---

## Privacy & compliance

FaxBridge is designed for use in BC community pharmacies and is built to comply with the **Personal Information Protection Act (PIPA)** and **BC's Health Information Management guidelines**.

| What stays on your machine | Detail |
|---------------------------|--------|
| **Fax content** | Never transmitted — files are copied locally only |
| **OCR text** | Extracted on-device using `rapidocr-onnxruntime` (bundled in the app) |
| **Prescription fields** | Parsed locally — no cloud AI, no external API |
| **Training data** | Stored in `%APPDATA%\FaxBridge\training\` — local only |
| **Patient information** | Never leaves the pharmacy's machine |

The only outbound network request FaxBridge ever makes is an optional **version check** to the GitHub releases API — no patient data, no prescription content, no PII is included.

> **OCR engine:** `rapidocr-onnxruntime` (from [github.com/rapidai/rapidocr](https://github.com/rapidai/rapidocr)) is bundled directly in `FaxBridge.exe`. All optical character recognition runs on the local CPU with no internet connection required.

---

## Log file

```
%APPDATA%\FaxBridge\faxbridge.log
```

Rotate or delete this file freely — FaxBridge recreates it on next launch.

---

## Version history

See [Releases](https://github.com/BC-Pharmacy-Softwares/faxbridge/releases) for the full changelog.

---

*FaxBridge is developed and maintained by [PharmAid](https://pharmaid.ca) for BC community pharmacies.*
