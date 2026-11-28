# NMS Flora — Multi-Platform App Deployment Guide

> **Production Deployment Manual for Windows, Linux, and Android Devices**  
> Flower Transaction and Billing-Record Management System | Hosur Mandi Standards

---

## 📋 Overview

NMS Flora is engineered to run seamlessly across all hardware used in flower market operations:
- **Windows Billing Counter PCs & Laptops** (Windows 10/11)
- **Linux Mandi Servers & POS Terminals** (Ubuntu, Debian, Mint)
- **Android Phones & Tablets** (Android 8.0 to Android 14+)

---

## 👑 0. Owner Executive Console (All Devices)

The **Owner Console** provides business proprietors with complete executive control on any device (Windows Laptop, Linux PC, Android Phone, or Tablet) — allowing the owner to monitor the mandi floor, verify daily batches, approve changes, and dispatch cycle bills without interfering with counter billing operators.

| Device | How to Launch Owner Console | Capabilities |
| :--- | :--- | :--- |
| **Windows** | Double-click [`Run_Owner_App.bat`](Run_Owner_App.bat) or create desktop shortcut via [`scripts/create_owner_shortcut.vbs`](scripts/create_owner_shortcut.vbs) | Dedicated Executive Window (`http://localhost:8080/#owner`) with full batch lock & approval controls |
| **Linux** | Run [`./scripts/install_owner_desktop_icon.sh`](scripts/install_owner_desktop_icon.sh) to install [`NMS-Flora-Owner.desktop`](NMS-Flora-Owner.desktop) | 1-click launcher from Desktop & Application Menu |
| **Android Phone / Tablet** | 1. Open app, tap top menu **"👑 Owner Console"**<br>2. Or long-press Android Home Screen PWA icon & select **"👑 Owner Console"** | Mobile-responsive executive deck: live sales pulse, 1-tap batch verify, WhatsApp batch dispatch, change approvals |

---

## 🪟 1. Windows App Deployment

### Option 0: Turnkey Auto-Start on Windows Boot (Recommended for Counter PC)
Run the auto-start installer once:
```cmd
scripts\setup_windows_autostart.bat
```
This automatically:
- Installs a silent background launcher into your Windows Startup folder.
- **The Mandi Server starts automatically whenever the Windows computer boots up** (completely hidden, zero command windows).
- Creates Desktop icons for **"NMS Flora - Billing Counter"** and **"NMS Flora - Owner Console"**.
- To disable auto-start anytime, run `scripts\remove_windows_autostart.bat`.

### Option A: Direct 1-Click Launcher (Mandi Counters)
1. Double-click [`Run_NMS_Flora.bat`](Run_NMS_Flora.bat) in the project root.
2. The launcher automatically:
   - Detects the Python 3 runtime.
   - Starts the background HTTP server on port `8080` (WAL SQLite + dual local mirror).
   - Launches the user's default browser (or Edge App Mode) directly to `http://localhost:8080`.

### Option B: Windows Desktop Shortcut with Mandi Emblem Icon
Double-click [`scripts/create_windows_shortcut.vbs`](scripts/create_windows_shortcut.vbs) to create a dedicated **"NMS Flora"** desktop icon on your Windows Desktop pointing directly to the application.

### Option C: Standalone `.exe` Compilation (PyInstaller)
To package NMS Flora into a completely standalone executable (`dist/nms-flora.exe`) that runs without any terminal windows:
```cmd
scripts\build_windows_exe.bat
```
The compiled single-file binary will be placed in `dist\nms-flora.exe`.

---

## 🐧 2. Linux App Deployment

### Option A: 1-Click Desktop Icon
Run the desktop installer script:
```bash
chmod +x scripts/install_desktop_icon.sh
./scripts/install_desktop_icon.sh
```
This adds **NMS Flora** with the official flower emblem to:
- Your Linux Desktop (`~/Desktop/NMS-Flora.desktop`)
- Your Application Menu (`~/.local/share/applications/nms-flora.desktop`)

### Option B: Systemd Auto-Start Service (Background Mandi Server)
To run NMS Flora as a resilient background service that starts automatically on system boot:
```bash
sudo bash scripts/install_service.sh
```
Service management:
```bash
sudo systemctl status nms-flora    # Check health
sudo systemctl restart nms-flora   # Restart server
sudo journalctl -u nms-flora -f    # Live log stream
```

### Option C: Portable Tarball Distribution Package
To create a portable `.tar.gz` archive for distributing to other Linux computers:
```bash
bash scripts/package_linux.sh
```
The package is generated in `dist/linux/nms-flora-linux-<DATE>.tar.gz`.

---

## 📱 3. Android App Deployment (Phones & Tablets)

Mandi operators and floor assistants can operate NMS Flora directly on Android devices through two production-ready options:

### Option A: 1-Tap PWA Installation (Instant Native App)
NMS Flora is a full **Progressive Web App (PWA)** with offline caching:
1. Ensure the Windows or Linux server PC is running and connected to your Mandi Wi-Fi router.
2. On any Android phone or tablet on the same Wi-Fi, open Google Chrome and navigate to:  
   `http://<SERVER_LAN_IP>:8080` (or tap **"All Devices"** on the counter PC and scan the QR code).
3. Chrome will automatically prompt **"Install NMS Flora App"** (or tap `⋮` Menu > **"Install App"** / **"Add to Home Screen"**).
4. An app icon appears on your Android Home Screen and App Drawer. Tapping it opens NMS Flora full-screen without any browser address bar.

### Option B: Native Android APK (Android Studio Project)
The repository includes a complete native Android Studio wrapper project under [`android/`](android/):
- **Native Wireless Printing**: Direct integration with Android `PrintManager` for printing to **Brother DCP-T535DW** or **Epson EcoTank** over Wi-Fi / Bluetooth.
- **Configurable Server Address**: Tapping the server menu lets you switch the target Mandi counter IP address anytime.
- **File Downloads**: Handles CSV cycle exports and PDF invoices via Android `DownloadManager`.

#### Building the APK:
```bash
cd android
./gradlew assembleRelease
```
The output APK is generated at:
`android/app/build/outputs/apk/release/app-release-unsigned.apk`

---

## 🧪 4. Complete Test Verification

Run the comprehensive master test runner:
```bash
python tests/run_all_tests.py
```
**Verification Status**:  
- **Total Test Suites**: 15 Modules (Calculation, Lot Allocation, Billing Cycle, Storage/Audit, Local Mirror, CSV Archive, Approvals, REST APIs, Production Simulation, WhatsApp Dispatch, PDF Rendering, Multi-Device Deployment, Multi-Device Sync State, Dealer Bill Persistence in DB & Local Folder, Multi-Device Concurrency & Conflict-Free Viewing)
- **Total Tests**: 78 Tests
- **Success Rate**: 100% Passed (0 Failures, 0 Errors)

---

## ⚡ 5. Real-Time Cross-Device Synchronization

NMS Flora is architected so that **every change or update to a bill or rate is instantly mirrored across all connected devices (Counter PC, Laptop, Owner Phone, POS terminal)**:

1. **Lightweight Global Sync Pulse (`/api/sync/state`)**:
   - Every transaction creation, line modification, rate revision, approval, or batch confirmation increments a sub-millisecond database audit sequence counter:
     ```sql
     SELECT COALESCE(MAX(rowid), 0) AS version, MAX(created_at) AS last_modified FROM audit_events;
     ```
   - Connected clients (web browsers, PWA, Android app) poll `/api/sync/state` every 2.5 seconds.
2. **Instant Silent Refresh**:
   - When a bill is added, edited, or approved on one device (e.g. Counter PC), other devices (e.g. Owner Android phone or secondary laptop) detect the version difference and silently refresh their tables and summary widgets without interrupting active input forms.
3. **Cross-Device Editable Workflow**:
   - Any authorized device can view, request rate revisions, or void bills. The change immediately updates the central database and cascades out to all other clients.

---

## 💾 6. Local Device Storage & Zero-Data-Loss Guarantee

Under Mandi operational guidelines, **no data can ever be lost or erased under any circumstances**:

### A. Dual Local Device Mirroring (Every Client & Server)
- **Client-Side Offline Mirror (`localStorage`)**:
  - Every connected client mirrors daily transaction batches, dealer directories, flower varieties, and section summaries into client-side `localStorage`.
  - Even if the Mandi Wi-Fi drops momentarily or the counter computer restarts, cached data renders in 0ms with complete offline viewing capability.
- **Server Dual Storage (`local_data/journal.jsonl`)**:
  - In addition to SQLite in WAL (Write-Ahead Logging) mode, every transaction is immediately committed to an append-only JSONL journal (`local_data/journal.jsonl`).
  - Read-repair and automatic recovery reconstruct SQLite tables from the journal if any file corruption occurs.

### B. Absolute Zero-Data-Loss Rules
1. **Never Physically Erase**:
   - `DatabaseManager.delete_transaction()` enforces a strict void-only policy: records are marked as `CANCELLED`, preserving the full original line items, timestamps, and operator IDs.
2. **Immutable Revision Trail**:
   - All rate or quantity modifications write a before-and-after audit snapshot to `transaction_revisions` and `audit_events`.
3. **Purge Protection**:
   - `DatabaseManager.purge_old_data()` explicitly raises an unbypassable `ValueError`, guaranteeing that old mandi history is never deleted.
4. **Permanent Cycle Snapshotting**:
   - 10-day cycle bills are frozen with SHA-256 cryptographic hashes (`bill_freezes`). Even if a previous transaction has an approved adjustment later, the issued bill snapshot remains mathematically immutable.

---

## 📴 7. Offline Local CRUD, Print Access Guard & Cross-Device Replication

When a device (phone, laptop, tablet) loses network connectivity in the mandi:

### A. Full Local Offline CRUD Operations
- **CREATE**: New bills are calculated instantly in pure JavaScript (`localCalculateLineItem`: Gross $\rightarrow$ 10-kg block reduction $\rightarrow$ Net $\times$ Rate). Records receive a temporary offline ID (`tx_off_...`) and sequential serial number, and are queued in `nms_offline_sync_queue_v1`. Daily tables, dealer lock bars, and summary totals update immediately with the `⏳ Offline Local` indicator.
- **READ**: All daily records, dealer lists, flower varieties, and separated dealer sections render directly from local device storage without network requests.
- **UPDATE**: Edits to rates, weights, or varieties are saved locally in the client cache, recalculating totals and queuing an `UPDATE` action.
- **VOID / DELETE**: Cancellation is saved locally with void reason and marked `CANCELLED` (never erased), queuing a `VOID` action.

### B. Print Access Lock Guard (Audit Gating)
- **Zero-Print Rule**: Under Mandi financial audit regulations, **no paper bill can be printed while the device is offline or while local device data has un-synced changes**.
- `canAccessPrint()` verifies that:
  1. The device is connected to the network and central server.
  2. The offline pending queue is completely empty (`queue.length === 0`).
  3. The local client version exactly matches the database version.
- If these conditions are not met, all print triggers (`printActiveCycleBills`, `printAllDealersCycle`, `printAllFromSections`, `printSingleDealer`, and `window.print()`) are **strictly blocked**, displaying a prominent warning modal and visual lock banner (`🔒 Print Locked`).

### C. Automatic Database Sync on Reconnection (Deduplication Guard)
- When the device comes back online (via `window.addEventListener('online')` or during the 1.5s sync pulse), `syncOfflineQueueWithDatabase()` automatically pushes all queued operations to `POST /api/sync/push`.
- **Pre-Storage Verification (Deduplication Guard)**: Before writing, the server checks if the record was already stored in the database (via offline ID audit tag or matching date/dealer/flower/quantity/rate/serial signature).
  - **If already stored**: maps the existing transaction ID and skips creating a duplicate.
  - **If not stored**: writes the new transaction directly to the SQLite database.
- The central server records transactions, updates, and voids inside atomic database transactions, logs audit events, increments the global audit version, and returns the real transaction IDs.
- The client receives the response, clears the offline queue, and unlocks printing (`🟢 Print Ready`).

### D. Multi-Device Local Propagation
- As soon as the central database commits the newly synced bills, its audit sequence version increments.
- All other connected devices (counter PC, owner phone, secondary laptop) detect the version change via their 2.5s pulse.
- They immediately invoke `pullAuthoritativeDataToLocalStorage()`, pulling the new bills and saving them into *their own* local device storage (`localStorage`).
- Every device maintains a complete, identical offline local copy of all mandi records at all times.

---

## 🌍 8. Option 2: 24/7 Remote & Night Access Setup (Cloudflare Tunnel & Tailscale)

To access your mandi billing system **from home at night or while traveling over 4G/5G mobile data** without touching router port-forwarding:

### A. Cloudflare Tunnel (Recommended — Free & Works on any Phone/Tablet)
1. **Linux Server**:
   ```bash
   sudo ./scripts/setup_cloudflare_tunnel.sh
   ```
   - Automatically installs `cloudflared` and registers `nms-flora-tunnel.service` into systemd.
   - Generates a secure, encrypted HTTPS URL (e.g. `https://xxxx.trycloudflare.com`).
   - Runs 24/7 in the background alongside the main server.

2. **Windows PC**:
   - Double-click [`scripts/start_tunnel_windows.bat`](scripts/start_tunnel_windows.bat).

3. **Connecting Devices at Night**:
   - Tap **"📱 All Devices"** in the top bar header.
   - Select **"🌍 24/7 Remote / Night Access (4G/5G)"**.
   - Scan the QR code or copy the HTTPS link into your phone's browser.
   - Any bill entered from home at night updates the central database in real time.

### B. Tailscale Private Mesh VPN & Tailscale Funnel (Fixed Hostname)
For a 100% private encrypted peer-to-peer connection:
```bash
sudo ./scripts/setup_tailscale.sh
sudo tailscale up
```
Install Tailscale on your mobile devices and connect using `http://<machine-name>:8080`.

To expose a **fixed HTTPS hostname** (`https://<machine>.<tailnet>.ts.net`) for webhooks, PWA install, and mobile access without opening router ports:
```bash
sudo tailscale funnel --bg 8080
export NMS_FLORA_PUBLIC_URL="https://<machine>.<tailnet>.ts.net"
```

### C. Cloudflare Named Tunnel (Fixed Custom Hostname)
Instead of temporary `trycloudflare.com` URLs, configure a **permanent Cloudflare Named Tunnel** with your own fixed domain (e.g. `https://mandi.yourdomain.com`):
```bash
cloudflared tunnel login
cloudflared tunnel create nms-flora
cloudflared tunnel route dns nms-flora mandi.yourdomain.com
cloudflared tunnel run --url http://127.0.0.1:8080 nms-flora
# Set canonical URL so QR codes, manifest scope, and sw.js cache keys match:
export NMS_FLORA_PUBLIC_URL="https://mandi.yourdomain.com"
```

---

## 🐳 9. Docker & Cloud App Deployment (`cloud/Dockerfile`, `cloud/render.yaml`)
Run the non-root `python:3.12-slim` container with persistent `/data` volume:
```bash
docker build -f cloud/Dockerfile -t nms-flora .
docker run -d --name nms-flora -p 8080:8080 \
  -v nms_flora_data:/data \
  -e NMS_FLORA_PUBLIC_URL="https://mandi.yourdomain.com" \
  nms-flora
```
The container runs as non-root user `nmsflora`, maps `NMS_FLORA_DB`, `NMS_FLORA_LOCAL_DIR`, and `NMS_FLORA_ARCHIVE` onto `/data`, and defines a built-in `HEALTHCHECK` against `/api/health`. For Render deployments, [`cloud/render.yaml`](cloud/render.yaml) mounts a persistent `/data` disk.




