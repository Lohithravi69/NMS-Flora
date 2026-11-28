# NMS Flora — 24/7 Cloud Server & Host Auto-Start Guide
**Zero Wi-Fi Dependency • Accessible by Any Device Anywhere • 100% Uptime • Zero Data Loss**

---

## Architecture Overview

You have two simple, bulletproof ways to run NMS Flora without depending on local shop Wi-Fi:

```
[Option A: 100% Pure Cloud Server]
  Render / Docker Container (24/7 Always-On)
         ▲
         │ (HTTPS worldwide over 4G/5G or any internet)
         ▼
  [Any Device: Tablets, Owner Phones, Home Laptops]
  (If device goes offline → bills save locally in device flash memory → auto-syncs when online)

-------------------------------------------------------------------------------------

[Option B: Host PC Auto-Start with Cloud Bridge]
  Windows PC Boots Up
         └── Silent Startup (setup_windows_autostart.bat)
                ├── Local Mandi Server (port 8080)
                └── Cloudflare Tunnel (https://*.trycloudflare.com)
                       ▲
                       │ (Worldwide access from any phone/tablet)
                       ▼
                [Any Phone / Tablet on Mobile Data (4G/5G)]
```

---

## Option A: 100% Pure Cloud Hosting (Zero Local PC Needed)

Deploy NMS Flora directly to free cloud hosting. Your database and server run in the cloud 24 hours a day, 365 days a year.

### 1-Click Deploy on Render (Free Tier with Persistent Disk):
1. Create a free account at [render.com](https://render.com).
2. Connect your GitHub repository: `https://github.com/Lohithravi69/NMS-Flora`.
3. In Render, click **New +** $\rightarrow$ **Blueprint** (or **Web Service**).
4. Point to [`cloud/render.yaml`](file:///c:/github-repo/General/NMS-Flora/cloud/render.yaml):
   - **Environment:** Python 3.11 / Docker
   - **Start Command:** `python src/web/app.py`
   - **Persistent Disk:** `nms-flora-data` mounted at `/data` (guarantees SQLite database is never lost on restart).
5. Render gives you an instant worldwide HTTPS address, for example:
   ```
   https://nms-flora.onrender.com
   ```
6. **Use on Any Device:** Bookmark this URL on all tablets, owner phones, and home laptops. Any device on 4G/5G mobile data or any internet accesses live bills in real-time. No local Wi-Fi required!

---

## Option B: Host PC Auto-Start (Server Starts Automatically on Boot)

If you prefer keeping your Counter PC as the host machine, you can configure it so the server starts **automatically when the PC turns on** without touching any keyboard or mouse.

### How to Configure 1-Click Auto-Start:
1. Open the repository folder on your Windows PC.
2. Go to the `scripts/` directory.
3. Double-click [`scripts/setup_windows_autostart.bat`](file:///c:/github-repo/General/NMS-Flora/scripts/setup_windows_autostart.bat).

### What This Does:
- **Zero Clicks on Boot:** Generates a silent VBScript background launcher (`NMS_Flora_AutoServer.vbs`) in your Windows Startup directory (`shell:startup`).
- **Hidden Window Mode:** The server runs completely hidden in the background—no black terminal windows stay open, so operators cannot close it accidentally.
- **Desktop Shortcuts Created:** Adds "NMS Flora - Billing Counter" and "NMS Flora - Owner Console" shortcuts to your Windows desktop.

### Connecting to Cloud Automatically from Host PC:
To make the host PC accessible to outside phones/tablets over 4G/5G without Wi-Fi:
1. Download `cloudflared.exe` from [Cloudflare Releases](https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe).
2. Rename it to `cloudflared.exe` and place it directly in `c:\github-repo\General\NMS-Flora`.
3. When Windows boots, `setup_windows_autostart.bat` automatically launches the Cloudflare tunnel in the background alongside the server!
4. The generated link is recorded in `backups/tunnel.log` and shown in the web app's **"📱 Connect Other Devices"** menu.

---

## What Happens When Server Is Lost or Devices Go Offline?

1. **Continuous Local CRUD Operations:**
   - Tablets and phones continue operating normally in **Offline Mode**.
   - Operators can enter flower sales, calculate 10-kg block reductions, and write weights with the stylus pen.
   - All bills are stored safely in the device's persistent browser storage (`localStorage` & IndexedDB).
2. **Zero Data Loss Guarantee:**
   - Nothing is erased. Even if the tablet is turned off or runs out of battery, all entered bills remain intact in local flash storage.
3. **Print Lock Gate:**
   - Protects cycle invoices from printing while offline so no mismatched bills are issued to dealers.
4. **Automatic Reconnection & Sync:**
   - As soon as network connectivity is restored (or server restarts):
     - The device pushes its queued offline bills to `POST /api/sync/push`.
     - The server's **pre-storage deduplication guard** checks offline IDs and signatures to ensure zero duplicate rows are created in the database.
     - All other devices receive the updated bills and refresh their screens within 1.5 seconds.
