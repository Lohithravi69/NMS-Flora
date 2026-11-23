"""
NMS Flora - Native Desktop Application Launcher
Starts the embedded lightweight Mandi Billing server and launches a dedicated desktop app window.
Supports flags:
  --owner : Launches directly into the Owner Console (#owner)
"""

import sys
import os
import webbrowser
import threading
import time

# Ensure src is in sys.path
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from web.app import run_server, PORT


def open_browser(owner_mode: bool = False):
    time.sleep(1.2)
    path = "/#owner" if owner_mode else ""
    url = f"http://localhost:{PORT}{path}"
    mode_label = "👑 Owner Executive Console" if owner_mode else "🌸 Billing Counter"
    print(f"[*] Opening NMS Flora Desktop Interface ({mode_label}): {url}")
    # Open in app mode or default browser
    webbrowser.open(url)


if __name__ == '__main__':
    owner_mode = '--owner' in sys.argv
    print("==========================================================")
    print("🌸 NMS Flora — Flower Mandi Billing Desktop App")
    if owner_mode:
        print("👑 Running in OWNER EXECUTIVE MODE (#owner)")
    print("==========================================================")
    browser_thread = threading.Thread(target=open_browser, args=(owner_mode,), daemon=True)
    browser_thread.start()

    # Run server on main thread
    run_server()
