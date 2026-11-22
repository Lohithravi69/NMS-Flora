import os
import sys
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / 'src'))

class TestDeviceDeployment(unittest.TestCase):
    def test_qr_svg_generation(self):
        from core.qr_svg import generate_qr_svg, make_qr_matrix
        url = "http://192.168.1.100:8080"
        matrix = make_qr_matrix(url)
        self.assertGreaterEqual(len(matrix), 21)
        self.assertEqual(len(matrix), len(matrix[0]))
        # Top-left finder pattern check
        self.assertEqual(matrix[0][0], 1)
        self.assertEqual(matrix[0][6], 1)
        self.assertEqual(matrix[6][0], 1)
        self.assertEqual(matrix[6][6], 1)
        self.assertEqual(matrix[3][3], 1) # center of finder
        self.assertEqual(matrix[1][1], 0) # white ring

        svg = generate_qr_svg(url)
        self.assertTrue(svg.startswith('<svg'))
        self.assertTrue(svg.endswith('</svg>'))
        self.assertIn('<rect', svg)
        self.assertIn('<path d="', svg)

    def test_windows_launcher(self):
        bat_file = ROOT_DIR / "Run_NMS_Flora.bat"
        self.assertTrue(bat_file.exists(), "Run_NMS_Flora.bat should exist in project root")
        content = bat_file.read_text(encoding='utf-8')
        self.assertIn("start http://localhost:8080", content)
        self.assertIn("src\\web\\app.py", content)

    def test_linux_desktop_launcher(self):
        desktop_file = ROOT_DIR / "NMS-Flora.desktop"
        self.assertTrue(desktop_file.exists(), "NMS-Flora.desktop should exist in project root")
        content = desktop_file.read_text(encoding='utf-8')
        self.assertIn("[Desktop Entry]", content)
        self.assertIn("Exec=xdg-open http://localhost:8080", content)
        self.assertIn("Type=Application", content)

        installer = ROOT_DIR / "scripts" / "install_desktop_icon.sh"
        self.assertTrue(installer.exists(), "install_desktop_icon.sh should exist")
        self.assertTrue(os.access(installer, os.X_OK), "install_desktop_icon.sh must be executable")

    def test_pwa_assets_and_manifest(self):
        manifest_file = ROOT_DIR / "src" / "web" / "static" / "manifest.json"
        self.assertTrue(manifest_file.exists())
        import json
        manifest = json.loads(manifest_file.read_text(encoding='utf-8'))
        self.assertEqual(manifest.get('display'), 'standalone')
        icon_srcs = [i['src'] for i in manifest.get('icons', [])]
        self.assertIn('/img/icon-192.png', icon_srcs)
        self.assertIn('/img/icon-512.png', icon_srcs)
        self.assertIn('/img/lagumamma_devi_official.png', icon_srcs)

        # Check physical image files exist
        img_dir = ROOT_DIR / "src" / "web" / "static" / "img"
        self.assertTrue((img_dir / "icon-192.png").exists())
        self.assertTrue((img_dir / "icon-512.png").exists())
        self.assertTrue((img_dir / "lagumamma_devi_official.png").exists())

    def test_service_worker_asset_caching(self):
        sw_file = ROOT_DIR / "src" / "web" / "static" / "sw.js"
        self.assertTrue(sw_file.exists())
        content = sw_file.read_text(encoding='utf-8')
        self.assertIn("lagumamma_devi_official.png", content)
        self.assertIn("icon-192.png", content)
        self.assertIn("icon-512.png", content)

    def test_owner_app_launchers(self):
        owner_bat = ROOT_DIR / "Run_Owner_App.bat"
        self.assertTrue(owner_bat.exists(), "Run_Owner_App.bat should exist in root")
        bat_content = owner_bat.read_text(encoding='utf-8')
        self.assertIn("http://localhost:8080/#owner", bat_content)

        owner_desktop = ROOT_DIR / "NMS-Flora-Owner.desktop"
        self.assertTrue(owner_desktop.exists(), "NMS-Flora-Owner.desktop should exist in root")
        desktop_content = owner_desktop.read_text(encoding='utf-8')
        self.assertIn("Exec=xdg-open http://localhost:8080/#owner", desktop_content)

        owner_installer = ROOT_DIR / "scripts" / "install_owner_desktop_icon.sh"
        self.assertTrue(owner_installer.exists(), "install_owner_desktop_icon.sh should exist")

        manifest_file = ROOT_DIR / "src" / "web" / "static" / "manifest.json"
        manifest_text = manifest_file.read_text(encoding='utf-8')
        self.assertIn("/#owner", manifest_text)

        index_file = ROOT_DIR / "src" / "web" / "static" / "index.html"
        index_text = index_file.read_text(encoding='utf-8')
        self.assertIn("tab-owner", index_text)

    def test_offline_crud_and_print_lock_gate(self):
        index_file = ROOT_DIR / "src" / "web" / "static" / "index.html"
        content = index_file.read_text(encoding='utf-8')
        # Offline Queue & Storage
        self.assertIn("nms_offline_sync_queue_v1", content)
        self.assertIn("saveDealerDataLocallyOffline", content)
        self.assertIn("saveRowEditLocallyOffline", content)
        self.assertIn("voidDailyRecordLocallyOffline", content)
        self.assertIn("localCalculateLineItem", content)
        # Automatic DB Sync
        self.assertIn("/api/sync/push", content)
        self.assertIn("syncOfflineQueueWithDatabase", content)
        self.assertIn("pullAuthoritativeDataToLocalStorage", content)
        # Print Access Lock Gate
        self.assertIn("canAccessPrint", content)
        self.assertIn("showPrintBlockedModal", content)
        self.assertIn("print-sync-audit-banner", content)
        self.assertIn("print-access-badge", content)


if __name__ == '__main__':
    unittest.main()
