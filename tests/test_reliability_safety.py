"""
NMS Flora - Phase A Tests: Reliability & Data Safety
Covers:
1. Optimistic concurrency (row_version on transactions & transaction_lines,
   idempotent migration, HTTP 409 stale response on PUT/PATCH/sync-push).
2. Nightly backup job (plain thread, rclone copy of local_data/ + archive/,
   PRAGMA integrity_check on snapshot, WhatsApp failure alert).
3. Startup self-heal (integrity_check, audit chain verification, journal.jsonl
   tail replay on divergence, STARTUP_SELF_HEAL logged in audit_events).
"""

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from io import BytesIO
from types import SimpleNamespace

src_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '../src'))
if src_path not in sys.path:
    sys.path.insert(0, src_path)

from core.approvals import ApprovalManager
from core.backup import NightlyBackupManager, verify_sqlite_integrity
from storage.archive import ArchiveManager
from storage.database import DatabaseManager, StaleRowError
from web.app import NMSFloraHandler


class _DummyServer:
    def __init__(self, db, archive, approvals, backup=None):
        self.db = db
        self.archive = archive
        self.approvals = approvals
        self.backup = backup


class _StubWhatsAppSender:
    configured = True
    provider = 'stub_whatsapp'

    def __init__(self, should_fail=False):
        self.should_fail = should_fail
        self.sent_texts = []

    def send_text(self, recipient, body):
        if self.should_fail:
            raise RuntimeError("WhatsApp send failure")
        self.sent_texts.append((recipient, body))
        return {'provider': self.provider, 'recipient': recipient, 'message_id': 'wamid.alert1'}


class TestReliabilityAndSafety(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="nms_flora_phase_a_")
        self.db_path = os.path.join(self.tmpdir, "ledger.db")
        self.local_dir = os.path.join(self.tmpdir, "local_data")
        self.archive_dir = os.path.join(self.tmpdir, "archive")
        os.makedirs(self.archive_dir, exist_ok=True)
        self.db = DatabaseManager(self.db_path, local_dir=self.local_dir)
        self.archive = ArchiveManager(self.db, archive_dir=self.archive_dir)
        self.approvals = ApprovalManager(self.db)
        self.backup = NightlyBackupManager(
            self.db, archive_dir=self.archive_dir, remote="gdrive:nms-test", owner_phone="9944271913"
        )
        self.server = _DummyServer(self.db, self.archive, self.approvals, self.backup)
        self.did = self.db.create_dealer("Vinod Flowers", "Hosur")
        self.fid = self.db.create_flower("Button White", "kg", 120.0, print_code="W")

    def tearDown(self):
        try:
            with self.db.get_connection() as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception:
            pass
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _call(self, method: str, path: str, body: dict = None):
        handler = NMSFloraHandler.__new__(NMSFloraHandler)
        handler.server = self.server
        handler.client_address = ('127.0.0.1', 12345)
        handler.command = method
        handler.db = self.db
        handler.archive = self.archive
        handler.approvals = self.approvals
        handler.dispatch = None
        handler.backup = self.backup
        handler.path = path
        raw = json.dumps(body).encode('utf-8') if body is not None else b''
        handler.headers = {'Content-Length': str(len(raw))}
        sent_status = []
        sent_headers = {}
        sent_body = BytesIO()
        handler.send_response = lambda s, m=None: sent_status.append(s)
        handler.send_header = lambda k, v: sent_headers.__setitem__(k, v)
        handler.end_headers = lambda: None
        handler.wfile = sent_body
        handler.rfile = BytesIO(raw)
        getattr(handler, f"do_{method}")()
        parsed = json.loads(sent_body.getvalue().decode('utf-8')) if sent_body.getvalue() else {}
        return sent_status[0], parsed

    def test_optimistic_concurrency_put_patch_and_sync_push(self):
        tx = self.db.record_direct_transaction(
            party_type="DEALER",
            party_id=self.did,
            tx_date="2026-11-28",
            flower_id=self.fid,
            quantity_input="40",
            rate=100.0,
        )
        tx_id = tx['transaction_id']
        self.assertEqual(tx['row_version'], 1)
        self.assertEqual(tx['line_row_version'], 1)

        # Valid PUT with row_version=1 increments to 2
        st, res = self._call('PUT', f'/api/transactions/{tx_id}', {
            'quantity': '45',
            'rate': 110.0,
            'reason': 'First edit',
            'row_version': 1,
        })
        self.assertEqual(st, 200)
        self.assertEqual(res['transaction']['row_version'], 2)
        self.assertEqual(res['transaction']['line_row_version'], 2)

        # Stale PUT with row_version=1 returns HTTP 409 {error: "stale", server_row}
        st_stale, res_stale = self._call('PUT', f'/api/transactions/{tx_id}', {
            'quantity': '50',
            'rate': 120.0,
            'reason': 'Stale edit',
            'row_version': 1,
        })
        self.assertEqual(st_stale, 409)
        self.assertEqual(res_stale['error'], 'stale')
        self.assertEqual(res_stale['server_row']['transaction']['row_version'], 2)

        # Stale PATCH acknowledge returns HTTP 409
        st_patch_stale, res_patch_stale = self._call('PATCH', f'/api/transactions/{tx_id}/acknowledge', {
            'acknowledged_by': 'DEALER',
            'row_version': 1,
        })
        self.assertEqual(st_patch_stale, 409)
        self.assertEqual(res_patch_stale['error'], 'stale')

        # Valid PATCH with row_version=2 succeeds and increments to 3
        st_patch_ok, _ = self._call('PATCH', f'/api/transactions/{tx_id}/acknowledge', {
            'acknowledged_by': 'DEALER',
            'row_version': 2,
        })
        self.assertEqual(st_patch_ok, 200)

        # Stale sync-push UPDATE returns HTTP 409
        st_push_stale, res_push_stale = self._call('POST', '/api/sync/push', {
            'client_id': 'tablet_2',
            'operations': [{
                'action': 'UPDATE',
                'transaction_id': tx_id,
                'row_version': 2,
                'payload': {'quantity': '60', 'rate': 130.0, 'reason': 'Offline stale'},
            }],
        })
        self.assertEqual(st_push_stale, 409)
        self.assertEqual(res_push_stale['error'], 'stale')
        self.assertEqual(res_push_stale['server_row']['transaction']['row_version'], 3)

    def test_row_version_migration_is_idempotent(self):
        legacy_db = os.path.join(self.tmpdir, "legacy.db")
        conn = sqlite3.connect(legacy_db)
        conn.execute("""
            CREATE TABLE transactions (
                transaction_id TEXT PRIMARY KEY, transaction_number INTEGER UNIQUE,
                transaction_date TEXT NOT NULL, party_type TEXT NOT NULL,
                customer_id TEXT, dealer_id TEXT, party_name_snapshot TEXT NOT NULL,
                billing_period_id TEXT NOT NULL, payment_type TEXT NOT NULL DEFAULT 'CREDIT',
                bill_status TEXT NOT NULL DEFAULT 'PENDING', total_amount REAL NOT NULL,
                acknowledged_at TEXT, acknowledged_by TEXT, settled_at TEXT,
                created_by TEXT NOT NULL DEFAULT 'OPERATOR', created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE transaction_lines (
                line_id TEXT PRIMARY KEY, transaction_id TEXT NOT NULL,
                flower_id TEXT NOT NULL, flower_name_snapshot TEXT NOT NULL,
                unit_snapshot TEXT NOT NULL DEFAULT 'kg',
                original_quantity REAL NOT NULL, reduction_quantity REAL NOT NULL,
                billable_quantity REAL NOT NULL, rate_per_unit REAL NOT NULL,
                amount REAL NOT NULL, calculation_policy TEXT NOT NULL
            )
        """)
        conn.commit()
        conn.close()

        mgr1 = DatabaseManager(legacy_db, local_dir=os.path.join(self.tmpdir, "legacy_mirror"))
        mgr2 = DatabaseManager(legacy_db, local_dir=os.path.join(self.tmpdir, "legacy_mirror"))
        with mgr2.get_connection() as c:
            tx_cols = [r[1] for r in c.execute("PRAGMA table_info(transactions)").fetchall()]
            tl_cols = [r[1] for r in c.execute("PRAGMA table_info(transaction_lines)").fetchall()]
        self.assertIn('row_version', tx_cols)
        self.assertIn('row_version', tl_cols)

    def test_nightly_backup_rclone_integrity_and_whatsapp_alert(self):
        self.db.record_direct_transaction(
            party_type="DEALER", party_id=self.did, tx_date="2026-11-28",
            flower_id=self.fid, quantity_input="30", rate=100.0,
        )
        self.archive.export_cycle("2026-11-28", operator="OWNER")

        rclone_calls = []
        def ok_runner(cmd, **kwargs):
            rclone_calls.append(cmd)
            return SimpleNamespace(returncode=0, stdout="ok", stderr="")

        sender = _StubWhatsAppSender()
        mgr_ok = NightlyBackupManager(
            self.db, archive_dir=self.archive_dir, remote="gdrive:nms-flora",
            owner_phone="9944271913", runner=ok_runner, sender=sender,
        )
        res_ok = mgr_ok.run_backup_once()
        self.assertTrue(res_ok['ok'])
        self.assertTrue(res_ok['integrity']['ok'])
        self.assertEqual(len(rclone_calls), 2)
        self.assertEqual(rclone_calls[0][0:2], ['rclone', 'copy'])
        self.assertIn('local_data', rclone_calls[0][3])
        self.assertIn('archive', rclone_calls[1][3])
        self.assertEqual(len(sender.sent_texts), 0)

        # Failure triggers WhatsApp alert to owner
        def fail_runner(cmd, **kwargs):
            return SimpleNamespace(returncode=1, stdout="", stderr="remote unreachable")

        mgr_fail = NightlyBackupManager(
            self.db, archive_dir=self.archive_dir, remote="gdrive:nms-flora",
            owner_phone="9944271913", runner=fail_runner, sender=sender,
        )
        res_fail = mgr_fail.run_backup_once()
        self.assertFalse(res_fail['ok'])
        self.assertEqual(len(sender.sent_texts), 1)
        self.assertEqual(sender.sent_texts[0][0], '919944271913')
        self.assertIn('Backup Alert', sender.sent_texts[0][1])

        # PRAGMA integrity_check fails on corrupt file
        bad_file = os.path.join(self.tmpdir, "corrupt.db")
        with open(bad_file, "wb") as f:
            f.write(b"not a valid sqlite file")
        bad_check = verify_sqlite_integrity(bad_file)
        self.assertFalse(bad_check['ok'])

    def test_startup_self_heal_replays_diverged_journal_tail(self):
        tx = self.db.record_direct_transaction(
            party_type="DEALER", party_id=self.did, tx_date="2026-11-28",
            flower_id=self.fid, quantity_input="55", rate=150.0,
        )
        tx_id = tx['transaction_id']
        # Simulate SQLite losing the committed tail row while journal.jsonl kept it
        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("DELETE FROM transaction_lines WHERE transaction_id = ?", (tx_id,))
        conn.execute("DELETE FROM transactions WHERE transaction_id = ?", (tx_id,))
        conn.commit()
        conn.close()

        reopened = DatabaseManager(self.db_path, local_dir=self.local_dir)
        self.assertTrue(reopened.startup_health['integrity_ok'])
        self.assertTrue(reopened.startup_health['audit_chain_valid'])
        self.assertTrue(reopened.startup_health['divergence_detected'])
        self.assertEqual(reopened.startup_health['replayed_count'], 1)

        with reopened.get_connection() as c:
            restored = c.execute(
                "SELECT total_amount, row_version FROM transactions WHERE transaction_id = ?",
                (tx_id,),
            ).fetchone()
            self.assertIsNotNone(restored)
            self.assertAlmostEqual(float(restored['total_amount']), 50.0 * 150.0)
            heal_event = c.execute(
                "SELECT details FROM audit_events WHERE event_type = 'STARTUP_SELF_HEAL' ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
            self.assertIsNotNone(heal_event)
            self.assertIn('"replayed_count": 1', heal_event['details'])
        self.assertTrue(reopened.verify_audit_chain()['valid'])


if __name__ == '__main__':
    unittest.main()
