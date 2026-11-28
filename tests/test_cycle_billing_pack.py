"""
NMS Flora - Phase B Tests: Cycle Billing, Owner 'cycle_ready' Notification & Print Pack
Covers:
4. At cycle close / freeze, 'cycle_ready' notification row is created listing
   dealers whose PDF is not yet printed/sent.
5. GET /api/cycle/print-pack?cycle_key=... returns ONE merged A4 PDF (all dealer
   bills, duplex-safe even page count, page-per-dealer pair).
6. print_status ('NOT_PRINTED', 'PRINTED') stored per dispatch, exposed in
   /api/cycle/dispatches, and updated on print pack / mark-printed.
"""

import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime

src_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '../src'))
if src_path not in sys.path:
    sys.path.insert(0, src_path)

from core.clock import get_timezone
from core.cycle_dispatch import CycleDispatchManager, PRINT_STATUS_NOT_PRINTED, PRINT_STATUS_PRINTED
from core.pdf_render import render_cycle_print_pack_pdf
from storage.database import DatabaseManager


class _NoopSender:
    configured = False
    provider = 'noop'


class TestCycleBillingPrintPack(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="nms_flora_phase_b_")
        self.db_path = os.path.join(self.tmpdir, "ledger.db")
        self.local_dir = os.path.join(self.tmpdir, "local_data")
        self.bills_dir = os.path.join(self.tmpdir, "cycle_bills")
        self.db = DatabaseManager(self.db_path, local_dir=self.local_dir)
        self.dispatch = CycleDispatchManager(self.db, bills_dir=self.bills_dir, sender=_NoopSender())

        self.d1 = self.db.create_dealer("Anand Flowers", "Hosur", "9894233617")
        self.d2 = self.db.create_dealer("Bala Traders", "Hosur", "")
        self.d3 = self.db.create_dealer("Chitra Florist", "Hosur", "9944271913")
        self.f1 = self.db.create_flower("Button White", "kg", 120.0, print_code="W")

        for did, qty in [(self.d1, "20"), (self.d2, "30"), (self.d3, "40")]:
            self.db.record_direct_transaction(
                party_type="DEALER",
                party_id=did,
                tx_date="2026-10-10",
                flower_id=self.f1,
                quantity_input=qty,
                rate=100.0,
            )

    def tearDown(self):
        try:
            with self.db.get_connection() as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception:
            pass
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_cycle_ready_notification_and_print_status_lifecycle(self):
        old_env = os.environ.get('NMS_FLORA_PDF_ENGINE')
        os.environ['NMS_FLORA_PDF_ENGINE'] = 'builtin'
        try:
            closed_moment = datetime(2026, 10, 16, 0, 10, tzinfo=get_timezone())
            self.dispatch.auto_dispatch_due(now=closed_moment)

            # All 3 dealers default to NOT_PRINTED
            listed = self.dispatch.list_dispatches("2026-10-H1")
            self.assertEqual(len(listed['dispatches']), 3)
            for d in listed['dispatches']:
                self.assertEqual(d['print_status'], PRINT_STATUS_NOT_PRINTED)

            # 'cycle_ready' notification exists and lists all 3 unprinted/unsent dealers
            notifs = self.dispatch.list_owner_notifications()
            self.assertEqual(notifs['unread_count'], 1)
            n = notifs['notifications'][0]
            self.assertEqual(n['notification_type'], 'cycle_ready')
            self.assertEqual(n['cycle_key'], '2026-10-H1')
            self.assertEqual(n['pending_count'], 3)
            names = [p['dealer_name'] for p in n['pending_dealers']]
            self.assertEqual(names, ['Anand Flowers', 'Bala Traders', 'Chitra Florist'])

            # Print pack merges all 3 dealers into ONE duplex-safe A4 PDF (even page count)
            pdf_bytes, filename, count, renderer = self.dispatch.build_print_pack_pdf("2026-10-H1", mark_printed=True)
            self.assertTrue(pdf_bytes.startswith(b'%PDF-'))
            self.assertEqual(count, 3)
            self.assertIn('2026-10-H1', filename)
            # 3 dealers -> 2 pairs -> at least 4 pages (even number for duplex safety)
            page_matches = re.findall(rb'/Type /Page\b', pdf_bytes)
            self.assertGreaterEqual(len(page_matches), 4)
            self.assertEqual(len(page_matches) % 2, 0)

            # All 3 dispatches are now PRINTED and cycle_ready pending list is cleared
            listed_after = self.dispatch.list_dispatches("2026-10-H1")
            for d in listed_after['dispatches']:
                self.assertEqual(d['print_status'], PRINT_STATUS_PRINTED)
                self.assertTrue(d['printed_at'])

            notifs_after = self.dispatch.list_owner_notifications()
            self.assertEqual(notifs_after['unread_count'], 0)
            self.assertEqual(notifs_after['notifications'][0]['pending_count'], 0)
        finally:
            if old_env is None:
                os.environ.pop('NMS_FLORA_PDF_ENGINE', None)
            else:
                os.environ['NMS_FLORA_PDF_ENGINE'] = old_env

    def test_print_pack_duplex_padding_for_multipage_dealer_pair(self):
        long_items = [
            {
                'date': '2026-10-05', 'code': 'W', 'flower': 'Button White',
                'gross': 15.0, 'less': 1.0, 'net': 14.0, 'rate': 100.0, 'amount': 1400.0,
            }
            for _ in range(30)  # > 24 rows/page -> 2 pages
        ]
        p1 = {
            'cycle_key': '2026-10-H1', 'bill_no': '101',
            'dealer': {'dealer_name': 'Alpha'}, 'items': long_items,
            'totals': {'net': 420.0, 'amount': 42000.0}, 'payload_sha256': 'a' * 64,
        }
        p2 = {
            'cycle_key': '2026-10-H1', 'bill_no': '102',
            'dealer': {'dealer_name': 'Beta'}, 'items': long_items[:5],
            'totals': {'net': 70.0, 'amount': 7000.0}, 'payload_sha256': 'b' * 64,
        }
        pdf_bytes, _ = render_cycle_print_pack_pdf([p1, p2])
        pages = re.findall(rb'/Type /Page\b', pdf_bytes)
        self.assertEqual(len(pages), 2)  # already even, no extra blank needed

    def test_print_status_migration_is_idempotent(self):
        legacy_db = os.path.join(self.tmpdir, "legacy_dispatch.db")
        conn = sqlite3.connect(legacy_db)
        conn.execute("""
            CREATE TABLE cycle_dispatches (
                dispatch_id TEXT PRIMARY KEY, cycle_key TEXT NOT NULL,
                period_start TEXT NOT NULL, period_end TEXT NOT NULL,
                dealer_id TEXT NOT NULL, dealer_name TEXT NOT NULL,
                dealer_phone TEXT, recipient TEXT, bill_no TEXT NOT NULL,
                frozen_at TEXT NOT NULL, frozen_by TEXT NOT NULL,
                payload_json TEXT NOT NULL, payload_sha256 TEXT NOT NULL,
                pdf_path TEXT NOT NULL, pdf_sha256 TEXT NOT NULL,
                pdf_bytes INTEGER NOT NULL DEFAULT 0, channel TEXT NOT NULL DEFAULT 'WHATSAPP',
                provider TEXT, status TEXT NOT NULL DEFAULT 'QUEUED',
                attempts INTEGER NOT NULL DEFAULT 0, last_attempt_at TEXT,
                sent_at TEXT, last_error TEXT, created_at TEXT NOT NULL
            )
        """)
        conn.commit()
        conn.close()

        DatabaseManager(legacy_db, local_dir=os.path.join(self.tmpdir, "legacy_m"))
        db2 = DatabaseManager(legacy_db, local_dir=os.path.join(self.tmpdir, "legacy_m"))
        with db2.get_connection() as c:
            cols = [r[1] for r in c.execute("PRAGMA table_info(cycle_dispatches)").fetchall()]
        self.assertIn('print_status', cols)
        self.assertIn('printed_at', cols)


if __name__ == '__main__':
    unittest.main()
