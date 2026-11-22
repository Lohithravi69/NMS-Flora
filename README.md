# NMS Flora

> **Flower Transaction and Billing-Record Management System**  
> Digitizing handwritten daily customer and dealer bill books while preserving owner-controlled changes and protected billing-cycle archives.  
> **100% Offline Capable · Multi-Device Real-Time Sync · Zero Data Loss**

---

## 📥 Download & Install for Any OS (Online & Offline Ready)

Download the ready-to-run application package for your preferred operating system. NMS Flora runs fully **offline without internet** on local counters and automatically synchronizes across all devices in real-time when connected to Wi-Fi/LAN.

| Platform | Download / Install Link | Quick Launch | Key Features |
| :--- | :--- | :--- | :--- |
| **🪟 Windows**<br>*(Win 10 / 11)* | [**⬇️ Download Windows Package (.zip)**](https://github.com/Lohithravi69/NMS-Flora/archive/refs/heads/main.zip) | Double-click [`Run_NMS_Flora.bat`](Run_NMS_Flora.bat) for Billing Counter<br>Double-click [`Run_Owner_App.bat`](Run_Owner_App.bat) for Owner Console | Dedicated Edge/Chrome desktop window, offline `localStorage` mirror, Brother DCP-T535DW print engine, optional standalone `.exe` |
| **🐧 Linux**<br>*(Ubuntu, Debian, Mint)* | [**⬇️ Download Linux Package (.tar.gz / .zip)**](https://github.com/Lohithravi69/NMS-Flora/archive/refs/heads/main.zip) | Run `./scripts/install_desktop_icon.sh`<br>Run `./scripts/install_owner_desktop_icon.sh` | Mandi desktop icon, background `systemd` daemon (`./scripts/install_service.sh`), portable `.tar.gz` distribution |
| **📱 Android**<br>*(Phones & Tablets)* | [**📲 1-Tap PWA Installation Guide**](#-android-app-installation-phone--tablet)<br>or build APK from [`android/`](android/) | Open `http://<SERVER_LAN_IP>:8080` in Chrome and tap **"Install App"** / **"Add to Home Screen"** | Full-screen app mode, offline Service Worker, mobile dealer card view, live WhatsApp cycle bill dispatch |

### 🚀 Quick Start (Under 30 Seconds)
```bash
# 1. Clone or download the repository
git clone https://github.com/Lohithravi69/NMS-Flora.git
cd NMS-Flora

# 2. Launch on Windows
Run_NMS_Flora.bat        # Billing Counter
Run_Owner_App.bat        # Owner Executive Console

# 2. Launch on Linux / Mac
./start_server.sh        # or: python3 src/web/app.py
```

---

## ⚡ Online vs. Offline Operation

| Feature | 📴 Offline Mode (0 Internet Required) | 🌐 Online Mode (Multi-Device Connected) |
| :--- | :--- | :--- |
| **Connectivity** | Completely standalone; runs on device without internet or Wi-Fi | Devices connect to host computer over Wi-Fi, Hotspot, or LAN |
| **Billing CRUD** | Full Create, Read, Update, Void in `localStorage` with 0ms response | Instant write to SQLite database with WAL and journal sync |
| **Calculations** | Pure JavaScript calculation: Whole 10-kg block reduction & bag weights | Backend calculation engine verifies math to 3 decimal places |
| **Multi-Device** | Local queue records transactions as `⏳ Local (Offline)` | Real-time 1.5s sync pulse; changes instantly propagate to all devices |
| **Printing** | 🔒 **PRINT LOCKED**: Gated by audit rules until synced to central DB | 🟢 **PRINT READY**: 2-bills-per-A4 Brother DCP slips & PDFs enabled |
| **Data Safety** | Queued in local browser memory + fsynced append-only `journal.jsonl` | Dual persistence: SQLite WAL + `local_data/` + automatic backups |
| **Reconnection** | Automatic batch push (`POST /api/sync/push`) upon network recovery | Instant silent refresh across other devices without interrupting active inputs |

---

## 📌 Master Project Specification
The comprehensive, production-ready specification has been compiled and is maintained directly in this repository:
- **Markdown Specification**: [`PROJECT_SPECIFICATION.md`](PROJECT_SPECIFICATION.md)
- **Original Word Document**: [`NMS_Flora_Complete_Development_Specification.docx`](NMS_Flora_Complete_Development_Specification.docx)

---

## 🌸 Business Workflow & Confirmed Rules

1. **First-Letter Autocomplete for Dealers**:
   - Typing just the first letter (e.g. `V` for Vinod, `L` for Lalit, `M` for Madhu Lalit) instantly reveals matching dealers in a drop-down list. Pressing `Enter` or clicking selects the dealer immediately.
2. **Multi-Variety Dealer Lock Mode**:
   - Once a dealer is selected and the first variety is added, the **dealer name and serial number remain locked**.
   - The operator records all varieties for that dealer in rapid sequence: Variety $\rightarrow$ Quantity $\rightarrow$ Rate $\rightarrow$ Add Line.
   - When all varieties for that dealer are done, clicking **"Next Dealer"** (or pressing `Alt+N`) unlocks the form, advances the serial number, and focuses on the dealer input for the next buyer.
3. **Flower Varieties & Printed Short Letter Code**:
   - Each flower variety has an official **print letter / abbreviation** (e.g. `W` for Button White, `Y` for Button Yellow, `K` for Kakada, `AR` for Arali Red, `R` for Rose, `M` for Marigold).
   - In on-screen lists, both the full name and code badge appear.
   - On the **printed bills and paper slips**, only the **specific letter / short code** prints in the item column, matching Hosur market paper bill standards.
4. **Automated Calculations (Quantity, Less, Net, Amount)**:
   - Supports bag weight expressions (e.g. `32+35`).
   - Automatically computes:
     - Gross Quantity (kg)
     - Lessed Quantity: `floor(Gross / 10)` (whole 10-kg block reduction)
     - Net Billable Quantity: `Gross - Less`
     - Total Amount: `Net Qty * Rate`
5. **Server-Authoritative Date & Time**:
   - The host server clock in **Asia/Kolkata (IST, +05:30)** is authoritative for every connected phone, tablet, and laptop.
   - Devices with a wrong clock cannot select the wrong day or write a wrong timestamp on a bill. The current date defaults automatically from the server.
6. **Save Daily Record & Separated Dealer Sections**:
   - When morning sales are completed, the operator clicks **"💾 Save & Finalize Day's Record"**.
   - All entries for the date are automatically split and grouped into **Separated Dealer Sections/Cards**:
     - Each dealer gets an individual card with their serial number, all flower varieties bought, gross weight, less, net weight, and total amount.
     - Individual slips can be previewed or printed on-demand.
7. **Owner Authentication & Dealer Reassignment**:
   - Once saved, daily records require **Owner Authentication**:
     - Status transitions from `SAVED` to `AUTHENTICATED` upon Owner verification.
     - Records are locked against casual tampering.
   - **Flower Reassignment**: If another dealer takes the flower lot, the Owner can reassign the transaction line to the correct dealer with an audit log.
8. **Standard A4 Dual-Slip Printing**:
   - 2 dealer bills per standard A4 sheet with duplex continuation on reverse side if lines exceed half a page.
9. **15-Day Cycle CSV Archives**:
   - Generates SHA-256 tamper-proof CSV snapshots for 1st–15th and 16th–month-end cycles.
10. **Multi-Device Responsive Experience**:
   - Optimized for laptop (rapid keyboard entry with `Enter` and `Alt+N`), tablet counter touch, and mobile screens.
   - **Mobile**: Responsive card view with quick-action buttons.

---

## 📴 Offline, Multi-Device & Dual Storage

The app runs completely offline. One owner device acts as the **host**; the owner's phones, tablets, and other laptops open the same ledger over local WiFi or a phone hotspot. No internet connection is needed and there is no login/authentication step by design.

### Run on the host device
```bash
cd NMS-Flora
./scripts/start_lan.sh        # or: python3 src/web/app.py
```
The server prints the address to open on the other devices, for example:
```
NMS Flora Web Server running on http://localhost:8080
Open on phones/tablets on the same WiFi/hotspot:
  http://192.168.1.42:8080
```
Open that `http://<host-ip>:8080` address on the other devices. Keep the host awake and connected to the same WiFi/hotspot. If the host firewall asks, allow Python/local port `8080`.

> A browser service worker cannot run over plain LAN HTTP (it requires HTTPS or localhost), so other devices use the live host server. This is intentional: it guarantees every device reads and writes the **same** ledger instead of a stale per-device copy. On the host itself, the app is installable as a PWA.

### Where the data is stored (two independent places)
| Location | Contents | Purpose |
| :--- | :--- | :--- |
| `nms_flora.db` (SQLite, WAL) | Live transactional ledger, revisions, audit hash chain | Working database |
| `local_data/journal.jsonl` | Append-only, fsynced event log (one JSON line per committed event) | Portable, human-readable history |
| `local_data/nms_flora_snapshot.db` | Atomically replaced SQLite copy via SQLite's online backup API | Portable snapshot that opens in any SQLite tool |
| `local_data/snapshots/nms_flora_YYYY-MM-DD.db` | One rolling portable copy per business day | Easy day-by-day recovery |
| `archive/` | Versioned SHA-256 CSV cycle exports (`_v001`, `_v002`, ...) | Tamper-evident settlement records |

Every committed write is mirrored to the journal and snapshot automatically. The journal is **append-only** and the snapshot is replaced atomically, so a power cut cannot leave a half-written copy. Copy the whole `local_data` folder to another device as a portable backup. The UI header shows a live **Local mirror** badge and the host **server time**.

### Environment variables (all optional)
| Variable | Default | Meaning |
| :--- | :--- | :--- |
| `PORT` | `8080` | HTTP port |
| `NMS_FLORA_DB` | `./nms_flora.db` | Live SQLite database path |
| `NMS_FLORA_LOCAL_DIR` | `./local_data` | Journal + portable snapshot folder |
| `NMS_FLORA_ARCHIVE` | `./archive` | CSV archive folder |
| `NMS_FLORA_TZ` | `Asia/Kolkata` | Business timezone (fixed IST fallback) |
| `NMS_FLORA_WHATSAPP_TOKEN` | _(unset)_ | WhatsApp Cloud API permanent access token |
| `NMS_FLORA_WHATSAPP_PHONE_ID` | _(unset)_ | WhatsApp Business phone-number ID |
| `NMS_FLORA_WHATSAPP_API_VERSION` | `v21.0` | Meta Graph API version |
| `NMS_FLORA_WHATSAPP_ENABLED` | `1` | Set to `0` to disable WhatsApp sending |
| `NMS_FLORA_AUTO_DISPATCH` | `1` | Automatic freeze/send at each cycle end |
| `NMS_FLORA_DISPATCH_GRACE_MINUTES` | `5` | Wait after the last day before freezing |
| `NMS_FLORA_DISPATCH_INTERVAL` | `60` | Scheduler poll interval (seconds) |
| `NMS_FLORA_DISPATCH_MAX_ATTEMPTS` | `5` | Automatic attempts per bill |
| `NMS_FLORA_PDF_ENGINE` | `auto` | `auto` uses headless Chromium when usable; `builtin` forces the bundled PDF writer |
| `NMS_FLORA_PDF_BROWSER_TIMEOUT` | `20` | Seconds before falling back to the built-in PDF writer |

> **Setting WhatsApp credentials on the host:** create a drop-in with
> `sudo systemctl edit nms-flora` and add, for example:
> ```ini
> [Service]
> Environment=NMS_FLORA_WHATSAPP_TOKEN=EAAG...
> Environment=NMS_FLORA_WHATSAPP_PHONE_ID=1234567890
> ```
> then `sudo systemctl restart nms-flora`. Tokens are read only by the host process and are never sent to the browser.

> **Data safety:** committed rows are never physically deleted. Editing a bill writes a full before/after revision, and "deleting" an entry merely marks it `CANCELLED` while retaining the row, its revisions, and its audit events. The retention/purge endpoint is permanently disabled.

### Automatic cycle bill PDFs to dealer WhatsApp
At the end of every 15-day cycle (1st–15th = `H1`, 16th–month end = `H2`) the host:

1. **Freezes** each dealer's bill from the committed ledger into an immutable payload (`payload_sha256`).
2. **Renders** that payload to a printable A4 **PDF** and stores it in `local_data/cycle_bills/<cycle_key>/` with its own `pdf_sha256`.
3. **Sends** the PDF automatically to the dealer's WhatsApp mobile number through the official **WhatsApp Cloud API**.

The bill is rendered only from the frozen payload. Later ledger corrections are kept in the permanent revision history and **never change an issued cycle bill**. Before sending, the stored PDF's SHA-256 is re-checked; a mismatch blocks that send.

**Offline behaviour:** PDF generation works fully offline. WhatsApp itself needs internet and Meta credentials. If they are not configured, the bill is still frozen and the PDF saved; its status becomes `PENDING_CONFIG`, and the owner can download/print it or retry from **Tab → 📲 Cycle WhatsApp Bills**. Dealers without a saved number show `MISSING_PHONE` — add the number in that tab and retry; the bill is never lost.

The scheduler only auto-dispatches the **latest completed cycle**. Older missed cycles can still be frozen/sent manually from the same tab. Business-initiated WhatsApp messages outside Meta's 24-hour customer-service window need an approved message template; Meta's error is shown in the tab without exposing the token.

#### Cycle dispatch API
| Method & path | Purpose |
| :--- | :--- |
| `GET /api/cycle/status` | WhatsApp config, timezone, current/latest cycle, bills folder |
| `GET /api/cycle/dispatches?cycle_key=YYYY-MM-H1` | Frozen bills and delivery status |
| `GET /api/cycle/dispatch/<dispatch_id>` | One frozen bill's metadata |
| `GET /api/cycle/dispatch/<dispatch_id>/pdf` | Download the immutable PDF |
| `POST /api/cycle/dispatch` | Freeze (and optionally send) a cycle: `{"cycle_key":"2026-10-H1","send":true}` |
| `POST /api/cycle/retry` | Retry one bill `{"dispatch_id":"…"}` or a cycle `{"cycle_key":"…"}` |
| `POST /api/dealers/update` | Save a dealer's WhatsApp number `{"dealer_id":"…","phone":"+91…"}` |

---

## 🏗️ Architecture & Technology Stack

| Layer | Technology | Purpose |
| :--- | :--- | :--- |
| **Frontend** | HTML + CSS + vanilla JavaScript (PWA manifest + service worker) | Responsive operator, owner, print, and mobile interface |
| **Styling** | Vanilla CSS / Tailored Design System | Clean, high-contrast, paper-bill inspired UI |
| **Backend** | Python standard library `http.server` (`ThreadingHTTPServer`) | Offline REST API, static file serving, LAN access |
| **Database** | SQLite (WAL mode) | Transactional ledger, revision history, audit hash chain |
| **Persistence** | Append-only `journal.jsonl` + atomic portable SQLite snapshots | Second independent on-disk copy per commit |
| **Archival** | Versioned CSV snapshots with SHA-256 hashes | Tamper-evident 15-day cycle settlement records |

No external Python packages or cloud service are required. The ledger and PDF generation stay fully offline; only the optional WhatsApp Cloud API delivery needs internet.

### Run as a background service (optional, Linux)
```bash
sudo ./scripts/install_service.sh
```
This resolves the `nms-flora.service` template for your project path/user, creates `local_data/`, `archive/`, and `backups/`, enables auto-restart, and schedules the watchdog plus a nightly backup.

---

## 🖨️ Printing & Paper Strategy

1. **Standard A4 Paper (Universal & Economical)**:
   - Prints on standard **A4 paper** (no need to buy custom-cut sizes).
   - **2 Dealers per A4 Sheet**: Each A4 page is split horizontally into two half-sheet bills (Top = Dealer 1, Bottom = Dealer 2).
   - **Duplex / Backside Continuation**: If a dealer's entries exceed the half-page, it continues printing on the backside (duplex) to avoid wasting sheets.
2. **Specific Dealer Print Center**:
   - Operators can select any specific dealer from autocomplete, filter by date range/cycle, preview items, and print on-demand.
3. **Digital-First Daily Workflow**:
   - Daily transactions are not printed automatically every morning; they are logged digitally and monitored live on screen. Printing is on-demand when dealers request statements or during 15-day settlement.
4. **Printer Compatibility**:
   - Any standard A4 printer (e.g., **Epson EcoTank L3210/L3250**, **Brother DCP-T520W**, or monochrome laser) handles standard A4 paper at the lowest running cost.
