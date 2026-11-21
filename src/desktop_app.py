"""
NMS Flora - Native Desktop Application Launcher
Starts the embedded lightweight Mandi Billing server and launches a dedicated desktop app window.
"""

import sys
import os
import webbrowser
import threading
import time

# Ensure src is in sys.path
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from web.app import run_server, PORT

def open_browser():
    time.sleep(1.2)
    url = f"http://localhost:{PORT}"
    print(f"[*] Opening NMS Flora Desktop Interface: {url}")
    # Open in app mode or default browser
    webbrowser.open(url)

if __name__ == '__main__':
    print("==========================================================")
    print("🌸 NMS Flora — Flower Mandi Billing Desktop App")
    print("==========================================================")
    browser_thread = threading.Thread(target=open_browser, daemon=True)
    browser_thread.start()
    
    # Run server on main thread
    run_server()
