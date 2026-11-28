"""
NMS Flora - Phase E Tests: Canonical Public URL, Connection Health & Sync Queue Guard
Covers:
13. NMS_FLORA_PUBLIC_URL drives QR codes, /manifest.json scope/start_url,
    /sw.js cache key, and /api/system/network. Connection health chip
    (ONLINE/OFFLINE/STALE-SYNC) with last sync timestamp in header.
14. Sync queue UI badge count and destructive-action blocking when offline
    with non-empty sync queue.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / 'src'))

from storage.database import DatabaseManager
from web.app import NMSFloraHandler


class _DummyServer:
    def __init__(self, db):
        self.db = db
        self.archive = None
        self.approvals = None
        self.dispatch = None


class TestMultiDeviceUrlAndSyncUI(unittest.TestCase):

    def setUp(self):
        self._old_pub = os.environ.get('NMS_FLORA_PUBLIC_URL')
        self.tmpdir = tempfile.mkdtemp(prefix="nms_flora_phase_e_")
        self.db = DatabaseManager(
            os.path.join(self.tmpdir, "ledger.db"),
            local_dir=os.path.join(self.tmpdir, "local_data"),
        )

    def tearDown(self):
        if self._old_pub is None:
            os.environ.pop('NMS_FLORA_PUBLIC_URL', None)
        else:
            os.environ['NMS_FLORA_PUBLIC_URL'] = self._old_pub
        try:
            with self.db.get_connection() as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception:
            pass
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _call(self, path: str):
        handler = NMSFloraHandler.__new__(NMSFloraHandler)
        handler.server = _DummyServer(self.db)
        handler.client_address = ('127.0.0.1', 12345)
        handler.command = 'GET'
        handler.db = self.db
        handler.archive = None
        handler.approvals = None
        handler.dispatch = None
        handler.path = path
        handler.headers = {'Host': 'localhost:8080'}
        statuses = []
        headers = {}
        body = BytesIO()
        handler.send_response = lambda s, m=None: statuses.append(s)
        handler.send_header = lambda k, v: headers.__setitem__(k, v)
        handler.end_headers = lambda: None
        handler.wfile = body
        handler.rfile = BytesIO(b'')
        handler.do_GET()
        return statuses[0] if statuses else 200, body.getvalue().decode('utf-8'), headers

    def test_canonical_public_url_drives_qr_manifest_and_sw(self):
        os.environ['NMS_FLORA_PUBLIC_URL'] = 'https://mandi.nmsflora.in/app'

        st_net, net_raw, _ = self._call('/api/system/network')
        self.assertEqual(st_net, 200)
        net = json.loads(net_raw)
        self.assertEqual(net['public_url'], 'https://mandi.nmsflora.in/app')
        self.assertEqual(net['canonical_base_url'], 'https://mandi.nmsflora.in/app')
        self.assertEqual(net['urls'], ['https://mandi.nmsflora.in/app'])

        st_man, man_raw, _ = self._call('/manifest.json')
        self.assertEqual(st_man, 200)
        manifest = json.loads(man_raw)
        self.assertEqual(manifest['scope'], '/app/')
        self.assertEqual(manifest['start_url'], '/app/')
        self.assertEqual(manifest['id'], 'https://mandi.nmsflora.in/app/')

        st_sw1, sw1, _ = self._call('/sw.js')
        self.assertEqual(st_sw1, 200)
        self.assertIn("nms-flora-cache-", sw1)

        # Changing NMS_FLORA_PUBLIC_URL produces a different sw.js cache key
        os.environ['NMS_FLORA_PUBLIC_URL'] = 'https://other.nmsflora.in'
        _, sw2, _ = self._call('/sw.js')
        self.assertNotEqual(sw1, sw2)

        st_qr, qr_svg, hdrs = self._call('/api/system/qrcode')
        self.assertEqual(st_qr, 200)
        self.assertIn('image/svg+xml', hdrs.get('Content-Type', ''))
        self.assertTrue(qr_svg.startswith('<svg'))

    def test_header_health_chip_and_destructive_guard_in_ui(self):
        html = (ROOT_DIR / "src" / "web" / "static" / "index.html").read_text(encoding='utf-8')
        self.assertIn("connection-health-chip", html)
        self.assertIn("STALE-SYNC", html)
        self.assertIn("sync-queue-badge", html)
        self.assertIn("sync-queue-count", html)
        self.assertIn("canPerformDestructiveAction", html)
        self.assertIn("showDestructiveBlockedModal", html)


if __name__ == '__main__':
    unittest.main()
