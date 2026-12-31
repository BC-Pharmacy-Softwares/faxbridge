# FaxBridge

**Inbound & outbound fax management for WinRx pharmacies.**  
Built by [PharmAid](https://pharmaid.ca) · [Releases](https://github.com/BC-Pharmacy-Softwares/faxbridge/releases)

---

## What it does

FaxBridge sits between your fax source (fax copier, Windows Fax modem, SRFax cloud, VoIP, RingCentral/TELUS) and WinRx, handling both directions automatically:

| Direction | Flow |
|-----------|------|
| **Inbound** | Watches your fax receive folder → copies PDFs/TIFs into WinRx's fax folder → inserts a row in `WINMAIL_RECEIVED` so the fax appears in the WinRx Fax Inbox |
| **Outbound** | Watches WinRx's outgoing fax jobs folder → reads each XML job → sends the fax → updates the job's status in `WINMAIL_SENDLOG` |
| **OCR → eRx** | Reads inbound prescription faxes on the local machine → pre-fills electronic prescription fields → pharmacist reviews and confirms |

---

## Installation

### Requirements

- Windows 10 / 11, on a PC that can reach the WinRx SQL Server
- WinRx installed and running
- A Microsoft SQL Server ODBC driver. FaxBridge uses the newest one it finds (Driver 18, 17, 13, Native Client 11, or the built-in `SQL Server` driver). If none is installed, get **ODBC Driver 18 for SQL Server** from Microsoft: [aka.ms/odbc18](https://aka.ms/odbc18)
- To run from source only: Python 3.11+

### Install the .exe (recommended)

1. Download the latest installer or `FaxBridge.exe` from [Releases](https://github.com/BC-Pharmacy-Softwares/faxbridge/releases).
2. Install or copy it anywhere (for example `C:\Program Files\PharmAid\FaxBridge\`).
3. Launch FaxBridge. It runs in the system tray; closing the window keeps it running.
4. Open the **Settings** tab and follow [First-time setup](#first-time-setup) below.

FaxBridge checks GitHub for new versions on startup and shows a yellow banner when an update is available.

### Run from source

```bash
pip install -r requirements.txt
python main.py
```

---

## First-time setup

Work through the Settings tab top to bottom, then click **Save Settings**. Settings are stored in `%APPDATA%\FaxBridge\config.json`.

### 1. WinRx database connection

| Field | What to enter |
|-------|---------------|
| **SQL Server** | The WinRx SQL Server instance, written as `COMPUTERNAME\SQLEXPRESS`. Use `localhost\SQLEXPRESS` if SQL Server runs on this PC. |
| **Database** | Usually `winrxdata` |
| **SQL Username / Password** | Leave both blank to sign in with the current Windows user. Fill them in to use a SQL Server login instead. |

Click **Test Connection**. The result appears next to the button:

| Result | Meaning |
|--------|---------|
| **✓ Connected (driver name)** | Working. The driver FaxBridge chose is shown in brackets. |
| **No SQL Server ODBC driver installed** | Install ODBC Driver 18 for SQL Server (see Requirements). |
| **Login failed** | Wrong SQL username/password, or the Windows user has no access to the database. |
| **Server not found / timeout** | Check the server name. On the SQL Server machine, make sure the **SQL Server Browser** service is running and the firewall allows SQL Server. |

### 2. Inbound faxes

| Field | What to enter |
|-------|---------------|
| **Inbound Fax Folder** | Where your fax machine, copier or Windows Fax drops received faxes (e.g. `D:\Inbound_Fax\Inbox`) |
| **WinRx Fax Folder** | WinRx's inbound fax folder, where WinRx expects received faxes (e.g. `Z:\FAXES\Inbound fax`) |
| **Save Format** | `original` keeps files as-is; `pdf` converts TIFs to PDF; `tif` converts PDFs to TIF |
| **Auto-copy on startup** | Start watching automatically when FaxBridge launches |

On the **Inbound** tab, click **Start Watching** (a green dot confirms it is running). **Scan Now** processes files already in the folder.

**Windows Fax Service as the source:** Windows saves received faxes as multi-page TIFs. In **Windows Fax and Scan → Tools → Fax Settings**, note the folder received faxes are saved to (default `C:\Users\<user>\Documents\Fax\Personal Faxes`) and enter it as the **Inbound Fax Folder**.

### 3. Outbound faxes from WinRx

| Field | What to enter |
|-------|---------------|
| **Outgoing Fax Jobs Folder** | Where WinRx writes outgoing fax jobs (an `.xml` plus a `.pdf` per fax), e.g. `D:\WinRX\pdf\FAXES\Outgoing Fax` |
| **Auto-start monitoring on launch** | Start watching this folder automatically |

FaxBridge checks the folder every 20 seconds. After each send it moves the job files into `Sent\<date>\` or `Failed\` and updates the status WinRx shows under **Sent Faxes**.

With **Windows Fax**, the job waits in `InProgress\` while Windows dials and retries (busy, no answer). The **WinRx Outgoing** tab shows it as *Sending*, *Retrying* or *Waiting*. FaxBridge files it as Sent only once Windows confirms delivery, and as Failed only after Windows' last retry. This tracking carries on after FaxBridge restarts. Failed jobs get a **Retry** button that puts them back in the queue.

> **Only one program should send WinRx's faxes.** If the WinRxFax companion app is also running on the same jobs folder, close it, or both programs will try to send the same faxes.

### 4. Send method

| Method | When to use | Extra settings |
|--------|-------------|----------------|
| **Printer** | A fax printer driver (copier PC-FAX, Windows "Fax" printer) | **Fax Printer Name**: use **Pick…** to choose from installed printers |
| **Windows Fax** | A fax modem on this PC using Windows Fax Service | **Modem Device** (use **Detect…**), **Dial Prefix** |
| **SRFax** | Cloud fax via srfax.com | Access ID, Password, Caller ID. Leave blank to read them from WinRx's SRFax settings. |
| **VoIP** | SIP fax (T.30 over G.711) through a provider such as VoIP.ms | SIP server, port, username, password, from number. Use **Check Dependencies**. |
| **RingCentral/TELUS** | TELUS Business Connect or RingCentral | Client ID, Client Secret, JWT. See [below](#ringcentral--telus-business-connect). |

**Dial Prefix (Windows Fax):** digits dialled before every fax number. Choose to match your phone line:

| Option | Use when |
|--------|----------|
| **None** (default) | The line dials numbers as-is |
| **1** | Long distance needs a leading 1 |
| **9** | You must dial 9 for an outside line |
| **9,1** | Outside line, then long distance |

#### RingCentral / TELUS Business Connect

FaxBridge sends and receives through the RingCentral API. Get the three keys once, signed in as **the user whose extension owns the fax number**:

1. Sign in at [developers.ringcentral.com](https://developers.ringcentral.com) and choose **Apps → Create App → REST API App**.
2. Choose **JWT auth flow**, add the scopes **Faxes** and **ReadMessages**, keep the app **Private**, and create it. Copy the **Client ID** and **Client Secret**.
3. Click your name → **Credentials → Create JWT**, limit it to that Client ID, and copy the JWT.

If **Create App** is greyed out, ask TELUS to enable developer access.

In FaxBridge, open **Settings → Outbound**, set **Send Method** to **RingCentral/TELUS**, paste the three keys and click **Test Connection**. Faxes are sent from the number set in that user's outbound fax settings in the TELUS / RingCentral portal.

**Receiving:** tick **Download received faxes into the Inbound Fax Folder**, and keep that folder set and **watching** (see [Inbound faxes](#2-inbound-faxes)). FaxBridge checks every minute. The first time, it also fetches faxes from the previous 24 hours. Turn this on for **one PC only**, or each fax arrives twice. Nothing is deleted or marked as read at RingCentral. If faxes can't be downloaded, a red warning appears on **WinRx Inbound**.

WinRx jobs stay **Send in Progress** until RingCentral reports Sent or Failed. If an upload times out, the job is marked Failed: check the sent faxes in the TELUS app before clicking **Retry**, because it may have gone through.

The keys are stored unencrypted in `config.json`. Anyone who copies them can read your faxes, so if that file or PC is exposed, delete the JWT in the developer console and create a new one.

### 5. Company details (cover page)

Fill in **Company Name, Address, Phone, Fax**, and optionally a logo and sender name. These print on every cover page FaxBridge generates. The **Fax** number also appears in a "Please reply by fax to" box so clinics know where to send authorizations back. The cover page is drawn in solid black so it stays sharp on black-and-white fax machines.

### 6. OCR / eRx (optional)

| Setting | Purpose |
|---------|---------|
| **Enable 'OCR → eRx' button** | Shows the OCR button in the Fax Inbox tab |
| **Auto-run OCR on every incoming fax** | Opens the eRx review dialog automatically for each new fax (off by default) |

PDFs with a text layer are read instantly. Image-only PDFs and TIFs need the OCR engine: **Settings → OCR / eRx → Install OCR Engine**. This installs `rapidocr-onnxruntime` (about 30 MB, CPU only). If the button reports that Python is missing, install Python 3.12 from [python.org](https://www.python.org/downloads/) with **"Add Python to PATH"** ticked, restart FaxBridge, and click the button again.

---

## Daily use

| Tab | What it's for |
|-----|---------------|
| **Fax Inbox** | Received faxes from WinRx, with a built-in viewer, mark-as-read, and the **OCR → eRx** button |
| **Inbound** | Log of files copied into WinRx; Start/Stop watching; Scan Now |
| **WinRx Outgoing** | Log of fax jobs sent from WinRx's outgoing folder |
| **Send Fax** | Send a fax manually: number, optional cover page, attachment |
| **Send Log** | WinRx's sent-fax history (emails are hidden) with each fax's WinRx status. **Clear Log** hides the current entries without deleting anything from WinRx; **Show All** brings them back. |
| **Settings** | All configuration |

### Training the OCR

Corrections teach FaxBridge your prescribers' forms, and the data never leaves the PC.

1. Open a fax in **Fax Inbox** and click **OCR → eRx**.
2. Correct any wrong fields in the review dialog.
3. Click **Save as Training Sample**.

After 3–5 corrections for a clinic's form, FaxBridge pre-fills that form automatically. Use **Settings → OCR Training Data → Test OCR on a File** to practise on any existing PDF or TIF.

Training data lives in `%APPDATA%\FaxBridge\training\` and survives upgrades. To move it to another PC, use **Export Training Data** (creates a .zip) and **Import Training Data** on the new machine.

---

## Troubleshooting

Start with the log file: `%APPDATA%\FaxBridge\faxbridge.log`

### Test Connection fails, or Fax Inbox / Send Log are empty

All WinRx features need the database connection. Run **Settings → Test Connection** and follow the result table in [WinRx database connection](#1-winrx-database-connection).

### WinRx still shows "Send in Progress"

- Make sure **Test Connection** succeeds: FaxBridge can't update the status without the database.
- Confirm the **Outgoing Fax Jobs Folder** matches where WinRx writes jobs.
- Search the log for `update_send_status`. "no row matched" means FaxBridge couldn't match the job to a `WINMAIL_SENDLOG` row; include that log line when reporting the issue.

### Faxes fail to dial on Windows Fax

Check **Dial Prefix**. Most "no answer" or "invalid number" failures on a modem come from a missing 1 or 9.

### "Printer '' not found" when sending

Set **Settings → Outbound → Fax Printer Name**, or click **Pick…** to choose an installed printer.

### Multiple FaxBridge windows or tray icons

Update to the latest release; FaxBridge allows only one running copy.

---

## Privacy & compliance

FaxBridge is designed for BC community pharmacies and built to comply with the **Personal Information Protection Act (PIPA)**.

| Data | Where it goes |
|------|---------------|
| **Fax files** | Copied between local and network folders only |
| **OCR text and prescription fields** | Extracted and parsed on the local CPU; no cloud AI |
| **Training data** | `%APPDATA%\FaxBridge\training\`, local only |
| **Outgoing fax documents** | Sent through the method you choose. With **SRFax**, **VoIP** or **RingCentral/TELUS**, documents go to that provider, as they would with any cloud or VoIP fax service. Printer and Windows Fax send over your own phone line. |

The only other network request is the startup **version check** to the GitHub releases API, which contains no patient data.

---

## Files

| Path | Contents |
|------|----------|
| `%APPDATA%\FaxBridge\config.json` | Settings |
| `%APPDATA%\FaxBridge\faxbridge.log` | Log (safe to delete; recreated on launch) |
| `%APPDATA%\FaxBridge\training\` | OCR training samples |

---

## Version history

See [Releases](https://github.com/BC-Pharmacy-Softwares/faxbridge/releases) for the full changelog.

---

*FaxBridge is developed and maintained by [PharmAid](https://pharmaid.ca) for BC community pharmacies.*
