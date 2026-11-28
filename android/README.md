# NMS Flora - Android Application (APK)

Native Android application wrapper for **NMS Flora Mandi Billing System**, optimized for flower market operators, dealers, and counters using Android phones and tablets.

---

## 📱 Features

1. **Native Mandi Hardware Printing**:
   - Integrated with Android `PrintManager`.
   - Supports wireless printing to **Brother DCP-T535DW / DCP-T520W** and **Epson EcoTank** printers over Wi-Fi, Wi-Fi Direct, or Bluetooth.
2. **Instant Local Mandi LAN Connection**:
   - Configurable server IP/URL dialog with persistent storage.
   - Connects to the billing laptop/server running on the same Wi-Fi router.
3. **Hardware-Accelerated UI**:
   - Fullscreen app experience with zero browser URL bar or clutter.
   - Smooth multi-variety rapid entry with keyboard and touch support.
   - Offline fallback dialog with retry and IP reconfiguration.
4. **Automatic File Downloads**:
   - Integrates with Android `DownloadManager` for 15-day cycle CSVs and PDF bills.

---

## 🛠️ How to Build the APK

### Prerequisites:
- Android Studio Iguana+ (or Android SDK Command Line Tools)
- Java Development Kit (JDK 17 or 21)

### Building via Command Line:
```bash
cd android
# Debug APK
./gradlew assembleDebug

# Release APK
./gradlew assembleRelease

# Release Android App Bundle (.aab)
./gradlew bundleRelease
```
The compiled artifacts will be located at:
- `android/app/build/outputs/apk/debug/app-debug.apk`
- `android/app/build/outputs/apk/release/app-release-unsigned.apk`
- `android/app/build/outputs/bundle/release/app-release.aab`

### Building via Android Studio:
1. Open Android Studio.
2. Select **Open** and browse to `c:/github-repo/General/NMS-Flora/android`.
3. Allow Gradle sync to complete.
4. Click **Build > Build Bundle(s) / APK(s) > Build APK(s)**.
5. Transfer the generated `.apk` to any Android phone or tablet and tap to install!

---

## 📲 Direct PWA Installation (Zero-Build Alternative)

If you don't wish to compile the APK, NMS Flora also runs as a **Progressive Web App (PWA)**:
1. Ensure the Windows/Linux server is running (`Run_NMS_Flora.bat` or `start_server.sh`).
2. On any Android phone or tablet connected to the same Wi-Fi, open Chrome and visit:  
   `http://<SERVER_IP>:8080` (or scan the on-screen QR Code).
3. Tap the **"Install NMS Flora App"** banner or Chrome Menu `⋮` > **"Add to Home Screen"** / **"Install App"**.
4. The app installs as a native Android app icon on the home screen!
