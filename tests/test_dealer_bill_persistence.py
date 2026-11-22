"""
NMS Flora - Dealer Bill Persistence Test Suite
Verifies that dealer bill details are properly saved in both:
1. SQLite Relational Database (transactions, transaction_lines, dealer_records, daily_batches, audit_events)
2. Local Storage Folder (local_data/journal.jsonl, nms_flora_snapshot.db, rolling daily snapshots)
with zero data erasure on edit or void.
"""

import os
import sys
import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

# Setup paths
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / 'src'))
sys.path.insert(0, str(ROOT_DIR))

try:
    from storage.database import DatabaseManager
    from storage.local_mirror import LocalMirror
    from core.clock import today_str, now_iso
except ImportError:
    from src.storage.database import DatabaseManager
    from src.storage.local_mirror import LocalMirror
    from src.core.clock import today_str, now_iso


class TestDealerBillPersistence(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="nms_flora_dealer_test_")
        self.db_path = os.path.join(self.temp_dir, "nms_flora_test.db")
        self.local_dir = os.path.join(self.temp_dir, "local_data", "nms_flora_test")
        self.db = DatabaseManager(self.db_path, local_dir=self.local_dir)
        self.today = today_str()

    def tearDown(self):
        try:
            shutil.rmtree(self.temp_dir, ignore_errors=True)
        except Exception:
            pass

    def test_dealer_bill_saves_in_db_and_local_folder(self):
        """Verify dealer bill details, whole 10-kg block reduction, and snapshots
        are properly saved in both SQLite DB and local storage folder."""
        # 1. Create a dealer transaction (e.g. Vinod, Button Yellow 45 kg @ Rs 130)
        # Gross = 45 kg -> Less = 4 kg (floor(45/10)) -> Net = 41 kg -> Amount = 41 * 130 = Rs 5,330
        res = self.db.record_direct_transaction(
            party_type="DEALER",
            party_id=None,
            tx_date=self.today,
            flower_id=None,
            quantity_input="45",
            rate=130.0,
            payment_type="CREDIT",
            serial_no=1,
            dealer_name="VINOD",
            flower_name="Button Yellow",
            print_code="Y",
            apply_reduction=True,
            operator="TEST_OPERATOR"
        )

        self.assertIsNotNone(res.get('transaction_id'))
        tx_id = res['transaction_id']

        # -------------------------------------------------------------
        # VERIFY SQLITE DATABASE
        # -------------------------------------------------------------
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM transactions WHERE transaction_id = ?", (tx_id,))
            header = dict(cursor.fetchone())
            cursor.execute("SELECT * FROM transaction_lines WHERE transaction_id = ?", (tx_id,))
            line = dict(cursor.fetchone())

        # Header check
        self.assertEqual(header['party_name_snapshot'], "VINOD")
        self.assertEqual(header['dealer_serial_no'], 1)
        self.assertIn(header['bill_status'], ('PENDING', 'COMMITTED', 'SAVED'))
        self.assertEqual(float(header['total_amount']), 5330.0)

        # Line check (10-kg block reduction)
        self.assertEqual(line['flower_name_snapshot'], "Button Yellow")
        self.assertEqual(line['print_code_snapshot'], "Y")
        self.assertEqual(float(line['original_quantity']), 45.0)
        self.assertEqual(float(line['reduction_quantity']), 4.0)
        self.assertEqual(float(line['billable_quantity']), 41.0)
        self.assertEqual(float(line['rate_per_unit']), 130.0)
        self.assertEqual(float(line['amount']), 5330.0)

        # Check daily dealer records helper
        records = self.db.get_daily_dealer_records(self.today)
        self.assertEqual(len(records), 1)
        rec = records[0]
        self.assertEqual(rec['party_name_snapshot'], "VINOD")
        self.assertEqual(rec['flower_name_snapshot'], "Button Yellow")
        self.assertEqual(float(rec['amount']), 5330.0)

        # Check dealer separated sections
        sections = self.db.get_daily_dealer_sections(self.today)
        self.assertEqual(len(sections), 1)
        sec = sections[0]
        self.assertEqual(sec['dealer_name'], "VINOD")
        self.assertEqual(float(sec['total_gross']), 45.0)
        self.assertEqual(float(sec['total_less']), 4.0)
        self.assertEqual(float(sec['total_net']), 41.0)
        self.assertEqual(float(sec['total_amount']), 5330.0)
        self.assertEqual(len(sec['items']), 1)

        # Check audit event was logged
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM audit_events WHERE entity_id = ?", (tx_id,))
            audit_row = cursor.fetchone()
            self.assertIsNotNone(audit_row)
            self.assertEqual(audit_row['entity_type'], 'TRANSACTION')

        # -------------------------------------------------------------
        # VERIFY LOCAL STORAGE FOLDER (local_data/)
        # -------------------------------------------------------------
        journal_path = os.path.join(self.local_dir, "journal.jsonl")
        self.assertTrue(os.path.exists(journal_path), f"Journal file must exist at {journal_path}")
        self.assertGreater(os.path.getsize(journal_path), 0, "Journal file must not be empty")

        # Read journal lines
        journal_lines = []
        with open(journal_path, 'r', encoding='utf-8') as f:
            for line in f:
                if line.strip():
                    journal_lines.append(json.loads(line))

        self.assertGreaterEqual(len(journal_lines), 1)
        # Find the transaction commit event
        tx_events = [e for e in journal_lines if e.get('entity_id') == tx_id and e.get('entity_type') == 'TRANSACTION']
        self.assertGreaterEqual(len(tx_events), 1)
        evt = tx_events[0]
        self.assertEqual(evt['entity_id'], tx_id)
        self.assertIn('record_hash', evt)
        self.assertIsNotNone(evt.get('transaction'))
        snap = evt['transaction']
        self.assertEqual(snap['transaction']['party_name_snapshot'], "VINOD")
        self.assertEqual(len(snap['lines']), 1)
        self.assertEqual(float(snap['lines'][0]['amount']), 5330.0)

        # Verify atomic snapshot database
        snapshot_db_path = os.path.join(self.local_dir, "nms_flora_snapshot.db")
        self.assertTrue(os.path.exists(snapshot_db_path), f"Snapshot DB must exist at {snapshot_db_path}")

        # Connect directly to the snapshot DB and verify dealer record is identical
        snap_conn = sqlite3.connect(snapshot_db_path)
        snap_conn.row_factory = sqlite3.Row
        try:
            snap_cur = snap_conn.cursor()
            snap_cur.execute("SELECT * FROM transactions WHERE transaction_id = ?", (tx_id,))
            snap_header = dict(snap_cur.fetchone())
            self.assertEqual(snap_header['party_name_snapshot'], "VINOD")
            self.assertEqual(float(snap_header['total_amount']), 5330.0)
        finally:
            snap_conn.close()

        # Verify daily rolling snapshot
        daily_snap_path = os.path.join(self.local_dir, "snapshots", f"nms_flora_{self.today}.db")
        self.assertTrue(os.path.exists(daily_snap_path), f"Daily snapshot must exist at {daily_snap_path}")

    def test_multi_variety_dealer_lock_persistence(self):
        """Verify adding multiple flower varieties under one dealer retains
        single dealer grouping, sequential serial numbering, and proper totals in DB & local folder."""
        dealer_name = "MADHU LALIT"
        serial_no = 2

        # Line 1: Button White 30+20 (50kg) @ Rs 140 -> Less 5kg -> Net 45kg * 140 = Rs 6300
        res1 = self.db.record_direct_transaction(
            party_type="DEALER",
            tx_date=self.today,
            quantity_input="30+20",
            rate=140.0,
            serial_no=serial_no,
            dealer_name=dealer_name,
            flower_name="Button White",
            print_code="W",
            apply_reduction=True,
            operator="OP_LOHITH"
        )
        self.assertIsNotNone(res1.get('transaction_id'))

        # Line 2: Kakada 25kg @ Rs 220 -> Less 2kg -> Net 23kg * 220 = Rs 5060
        res2 = self.db.record_direct_transaction(
            party_type="DEALER",
            tx_date=self.today,
            quantity_input="25",
            rate=220.0,
            serial_no=serial_no,
            dealer_name=dealer_name,
            flower_name="Kakada",
            print_code="K",
            apply_reduction=True,
            operator="OP_LOHITH"
        )
        self.assertIsNotNone(res2.get('transaction_id'))

        # Query dealer sections in DB
        sections = self.db.get_daily_dealer_sections(self.today)
        self.assertEqual(len(sections), 1)
        sec = sections[0]
        self.assertEqual(sec['dealer_name'], dealer_name)
        self.assertEqual(sec['serial_no'], serial_no)
        self.assertEqual(len(sec['items']), 2)
        self.assertEqual(float(sec['total_gross']), 75.0)  # 50 + 25
        self.assertEqual(float(sec['total_less']), 7.0)    # 5 + 2
        self.assertEqual(float(sec['total_net']), 68.0)    # 45 + 23
        self.assertEqual(float(sec['total_amount']), 11360.0) # 6300 + 5060

        # Save and finalize day record
        batch_res = self.db.save_daily_batch(self.today, operator="OP_LOHITH")
        self.assertEqual(batch_res['status'], 'SAVED')

        # Authenticate day record by Owner
        auth_res = self.db.authenticate_daily_batch(self.today, owner="OWNER")
        self.assertEqual(auth_res['status'], 'AUTHENTICATED')
        batch_info = self.db.get_daily_batch(self.today)
        self.assertEqual(batch_info['status'], 'AUTHENTICATED')

        # Check local folder journal has entries
        journal_path = os.path.join(self.local_dir, "journal.jsonl")
        events = []
        with open(journal_path, 'r', encoding='utf-8') as f:
            for l in f:
                if l.strip():
                    events.append(json.loads(l))

        entity_types = [e.get('entity_type') for e in events]
        self.assertIn('TRANSACTION', entity_types)
        self.assertIn('DAILY_BATCH', entity_types)

    def test_void_and_edit_preserves_zero_erasure_in_db_and_local_folder(self):
        """Verify that editing or voiding a dealer bill never erases the row,
        updates both DB and local journal, and retains complete immutable audit history."""
        # 1. Create bill
        res = self.db.record_direct_transaction(
            party_type="DEALER",
            tx_date=self.today,
            quantity_input="40",
            rate=100.0,
            serial_no=3,
            dealer_name="LALIT",
            flower_name="Arali Red",
            print_code="AR",
            apply_reduction=True,
            operator="OP_1"
        )
        tx_id = res['transaction_id']

        # 2. Update line item (Rate corrected from 100 to 110)
        # 40kg -> Less 4kg -> Net 36kg * 110 = Rs 3960
        upd_res = self.db.update_transaction_entry(
            transaction_id=tx_id,
            quantity="40",
            rate=110.0,
            dealer_name="LALIT",
            flower_name="Arali Red",
            print_code="AR",
            reason="Rate corrected per owner morning call",
            operator="OWNER"
        )
        self.assertEqual(upd_res['transaction_id'], tx_id)

        # Verify update in DB
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT total_amount FROM transactions WHERE transaction_id = ?", (tx_id,))
            total_amt = cursor.fetchone()[0]
            cursor.execute("SELECT rate_per_unit, amount FROM transaction_lines WHERE transaction_id = ?", (tx_id,))
            rate_val, line_amt = cursor.fetchone()
        self.assertEqual(float(rate_val), 110.0)
        self.assertEqual(float(line_amt), 3960.0)
        self.assertEqual(float(total_amt), 3960.0)

        # Verify revision history in DB
        revisions = self.db.get_transaction_revisions(tx_id)
        self.assertGreaterEqual(len(revisions), 2)
        reasons = [r['reason'] for r in revisions]
        self.assertIn("Rate corrected per owner morning call", reasons)

        # 3. Void entry
        void_res = self.db.void_transaction(
            transaction_id=tx_id,
            reason="Duplicate entry entered by mistake",
            operator="OWNER"
        )
        self.assertTrue(void_res)

        # ZERO DATA LOSS CHECK: Row MUST still exist in database!
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT bill_status FROM transactions WHERE transaction_id = ?", (tx_id,))
            void_row = cursor.fetchone()
            self.assertIsNotNone(void_row, "Voided row must NOT be deleted from database!")
            self.assertEqual(void_row['bill_status'], 'CANCELLED')

        # Check local storage folder journal contains the transaction events
        journal_path = os.path.join(self.local_dir, "journal.jsonl")
        events = []
        with open(journal_path, 'r', encoding='utf-8') as f:
            for l in f:
                if l.strip():
                    events.append(json.loads(l))

        tx_events = [e for e in events if e.get('entity_id') == tx_id]
        self.assertGreaterEqual(len(tx_events), 2)  # Commit, Update, Void

        # Snapshot DB also retains the voided transaction as CANCELLED
        snap_conn = sqlite3.connect(os.path.join(self.local_dir, "nms_flora_snapshot.db"))
        snap_conn.row_factory = sqlite3.Row
        try:
            cur = snap_conn.cursor()
            cur.execute("SELECT bill_status FROM transactions WHERE transaction_id = ?", (tx_id,))
            snap_row = cur.fetchone()
            self.assertIsNotNone(snap_row)
            self.assertEqual(snap_row['bill_status'], 'CANCELLED')
        finally:
            snap_conn.close()


if __name__ == '__main__':
    unittest.main()
