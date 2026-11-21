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

### Option A: Direct 1-Click Launcher (Recommended for Mandi Counters)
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
- **Total Test Suites**: 12 Modules (Calculation, Lot Allocation, Billing Cycle, Storage/Audit, Local Mirror, CSV Archive, Approvals, REST APIs, Production Simulation, WhatsApp Dispatch, PDF Rendering, Multi-Device Deployment)
- **Total Tests**: 67
- **Success Rate**: 100% Passed (0 Failures, 0 Errors)
