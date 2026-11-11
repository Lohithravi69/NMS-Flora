"""
Test Suite for Database & Storage Layer
Validates:
- Separate Customer and Dealer registers (no data cross-contamination)
- Automatic transaction serial numbering
- Automatic 15-day billing cycle routing
- Bill status transition: PENDING -> ACKNOWLEDGED
- Permanent revision history and audit hash chain
- Void retention: nothing is ever physically deleted
- Concurrency-safe transaction numbering
"""

import os
import shutil
import sys
import tempfile
import threading
import unittest

src_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '../src'))
if src_path not in sys.path:
    sys.path.insert(0, src_path)

try:
    from storage.database import DatabaseManager
except ImportError:
    from src.storage.database import DatabaseManager


class TestStorageAudit(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="nms_flora_test_")
        self.test_db_path = os.path.join(self.tmpdir, "test_nms_flora.db")
        self.db = DatabaseManager(self.test_db_path)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_customer_dealer_separation_and_registers(self):
        """Test that customer transactions appear only in customer register and dealer in dealer register."""
        cid = self.db.create_customer("Lohith", "Hosur", "9944271913")
        did = self.db.create_dealer("Vinod Marya", "Hosur Market", "9894233617")
        fid = self.db.create_flower("Small Rose (Red)", "kg", 120.0)

        # 1. Customer Transaction: 55 kg @ Rs 120 (5 kg less -> 50 kg billable = Rs 6,000)
        cust_tx = self.db.record_direct_transaction(
            party_type="CUSTOMER",
            party_id=cid,
            tx_date="2026-10-05",
            flower_id=fid,
            quantity_input="55",
            rate=120.0
        )
        self.assertEqual(cust_tx['billing_period_id'], "2026-10-H1")
        self.assertEqual(cust_tx['calculation']['reduction_quantity'], 5.0)
        self.assertEqual(cust_tx['calculation']['amount'], 6000.0)

        # 2. Dealer Transaction: 18 kg @ Rs 170 (1 kg less -> 17 kg billable = Rs 2,890)
        dealer_tx = self.db.record_direct_transaction(
            party_type="DEALER",
            party_id=did,
            tx_date="2026-10-18",
            flower_id=fid,
            quantity_input="18",
            rate=170.0
        )
        self.assertEqual(dealer_tx['billing_period_id'], "2026-10-H2")
        self.assertEqual(dealer_tx['calculation']['reduction_quantity'], 1.0)
        self.assertEqual(dealer_tx['calculation']['amount'], 2890.0)

        # Verify Customer Register contains only customer entry
        cust_reg = self.db.get_register("CUSTOMER")
        self.assertEqual(len(cust_reg), 1)
        self.assertEqual(cust_reg[0]['transaction_id'], cust_tx['transaction_id'])
        self.assertIn("Lohith", cust_reg[0]['party_name_snapshot'])

        # Verify Dealer Register contains only dealer entry
        dealer_reg = self.db.get_register("DEALER")
        self.assertEqual(len(dealer_reg), 1)
        self.assertEqual(dealer_reg[0]['transaction_id'], dealer_tx['transaction_id'])
        self.assertIn("Vinod Marya", dealer_reg[0]['party_name_snapshot'])

    def test_bill_acknowledgment_workflow(self):
        """Test bill acknowledgment transitions status to ACKNOWLEDGED with timestamp."""
        cid = self.db.create_customer("Lohith", "Hosur")
        fid = self.db.create_flower("Small Rose")

        tx = self.db.record_direct_transaction(
            party_type="CUSTOMER",
            party_id=cid,
            tx_date="2026-10-24",
            flower_id=fid,
            quantity_input="50",
            rate=120.0
        )
        tx_id = tx['transaction_id']

        reg = self.db.get_register("CUSTOMER")
        self.assertEqual(reg[0]['bill_status'], 'PENDING')

        success = self.db.acknowledge_bill(tx_id, acknowledged_by="LOHITH_SIGNED")
        self.assertTrue(success)

        updated_reg = self.db.get_register("CUSTOMER")
        self.assertEqual(updated_reg[0]['bill_status'], 'ACKNOWLEDGED')

    def test_audit_trail_logging(self):
        """Test that every master creation and transaction commit generates an audit event."""
        cid = self.db.create_customer("AuditTestCustomer")
        did = self.db.create_dealer("AuditTestDealer")
        self.assertTrue(cid)
        self.assertTrue(did)

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM audit_events")
            count = cursor.fetchone()[0]
            self.assertGreaterEqual(count, 2)

        chain = self.db.verify_audit_chain()
        self.assertTrue(chain['valid'], chain)

    def test_dealer_serial_number_and_daily_records(self):
        """Dealer workflow: serial numbering and daily retrieval; void retains the row."""
        did = self.db.create_dealer("Lalit Hosur", "Hosur Market")
        fid = self.db.create_flower("Button White", "kg", 120.0)

        tx1 = self.db.record_direct_transaction(
            party_type="DEALER",
            party_id=did,
            tx_date="2026-10-25",
            flower_id=fid,
            quantity_input="55",
            rate=120.0,
            dealer_serial_no=37
        )
        self.assertEqual(tx1['dealer_serial_no'], 37)
        self.assertEqual(tx1['calculation']['reduction_quantity'], 5.0)
        self.assertEqual(tx1['calculation']['billable_quantity'], 50.0)
        self.assertEqual(tx1['calculation']['amount'], 6000.0)

        tx2 = self.db.record_direct_transaction(
            party_type="DEALER",
            dealer_name="Vinod Marya",
            tx_date="2026-10-25",
            flower_name="Yellow Button",
            quantity_input="32+35",
            rate=150.0,
            dealer_serial_no=38
        )
        self.assertEqual(tx2['dealer_serial_no'], 38)
        self.assertEqual(tx2['calculation']['original_quantity'], 67.0)
        self.assertEqual(tx2['calculation']['reduction_quantity'], 6.0)
        self.assertEqual(tx2['calculation']['billable_quantity'], 61.0)
        self.assertEqual(tx2['calculation']['amount'], 9150.0)

        records = self.db.get_daily_dealer_records("2026-10-25")
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]['dealer_serial_no'], 37)
        self.assertEqual(records[0]['party_name_snapshot'], "Lalit Hosur - Hosur Market")
        self.assertEqual(records[1]['dealer_serial_no'], 38)
        self.assertEqual(records[1]['flower_name_snapshot'], "Yellow Button")

        next_sl = self.db.get_next_dealer_serial_no("2026-10-25")
        self.assertEqual(next_sl, 39)

        # Void (never delete): active daily view drops it, the row is retained.
        voided = self.db.void_transaction(tx1['transaction_id'], "OWNER", "Wrong dealer entry")
        self.assertTrue(voided)
        records_after = self.db.get_daily_dealer_records("2026-10-25")
        self.assertEqual(len(records_after), 1)
        self.assertEqual(records_after[0]['dealer_serial_no'], 38)

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT bill_status FROM transactions WHERE transaction_id = ?",
                (tx1['transaction_id'],),
            )
            row = cursor.fetchone()
        self.assertIsNotNone(row, "Voided transaction must NOT be physically deleted")
        self.assertEqual(row['bill_status'], 'CANCELLED')

        # Ledger still shows the voided record for traceability.
        ledger = self.db.get_register("DEALER")
        self.assertTrue(any(r['transaction_id'] == tx1['transaction_id'] for r in ledger))

        # The void itself is permanently revisioned.
        revisions = self.db.get_transaction_revisions(tx1['transaction_id'])
        self.assertTrue(any(r['action'] == 'VOID' for r in revisions))

        # Legacy delete_transaction is an alias for void, never a physical delete.
        self.db.delete_transaction(tx2['transaction_id'], "OWNER")
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT bill_status FROM transactions WHERE transaction_id = ?",
                (tx2['transaction_id'],),
            )
            self.assertEqual(cursor.fetchone()['bill_status'], 'CANCELLED')

    def test_print_code_and_daily_batch_workflow_and_reassign(self):
        """Test flower print abbreviations, multi-variety dealer grouping, batch save, owner authentication, and dealer reassignment."""
        d1 = self.db.create_dealer("Lalit Hosur", "Hosur Town")
        d2 = self.db.create_dealer("Vinod Marya", "Hosur Market")

        f1 = self.db.create_flower("Button White", "kg", 120.0)  # code W
        f2 = self.db.create_flower("Kakada", "kg", 250.0)        # code K

        tx1 = self.db.record_direct_transaction(
            party_type="DEALER",
            party_id=d1,
            tx_date="2026-10-26",
            flower_id=f1,
            quantity_input="55",
            rate=120.0,
            dealer_serial_no=37
        )
        self.assertEqual(tx1['print_code'], 'W')

        tx2 = self.db.record_direct_transaction(
            party_type="DEALER",
            party_id=d1,
            tx_date="2026-10-26",
            flower_id=f2,
            quantity_input="30",
            rate=250.0,
            dealer_serial_no=37
        )
        self.assertEqual(tx2['print_code'], 'K')

        sections = self.db.get_daily_dealer_sections("2026-10-26")
        self.assertEqual(len(sections), 1)
        self.assertEqual(sections[0]['dealer_name'], "Lalit Hosur - Hosur Town")
        self.assertEqual(len(sections[0]['items']), 2)
        self.assertEqual(sections[0]['total_gross'], 85.0)
        self.assertEqual(sections[0]['total_less'], 8.0)
        self.assertEqual(sections[0]['total_net'], 77.0)
        self.assertEqual(sections[0]['items'][0]['print_code_snapshot'], 'W')
        self.assertEqual(sections[0]['items'][1]['print_code_snapshot'], 'K')

        batch = self.db.save_daily_batch("2026-10-26", "OPERATOR")
        self.assertEqual(batch['status'], 'SAVED')

        reassigned = self.db.reassign_transaction_dealer(
            tx2['transaction_id'], d2, "OWNER", "Vinod Marya took Kakada lot"
        )
        self.assertTrue(reassigned)

        sections_after = self.db.get_daily_dealer_sections("2026-10-26")
        self.assertEqual(len(sections_after), 2)

        auth_batch = self.db.authenticate_daily_batch("2026-10-26", "OWNER")
        self.assertEqual(auth_batch['status'], 'AUTHENTICATED')
        self.assertEqual(auth_batch['authenticated_by'], 'OWNER')

    def test_serial_no_increment_and_row_edit_entry(self):
        """Test sequential serial numbering and audited in-place row editing."""
        tx1 = self.db.record_direct_transaction(
            party_type="DEALER",
            dealer_name="Lalit Hosur",
            tx_date="2026-10-27",
            flower_name="Button White",
            quantity_input="55",
            rate=120.0
        )
        self.assertEqual(tx1['serial_no'], 1)
        self.assertEqual(tx1['calculation']['reduction_quantity'], 5.0)
        self.assertEqual(tx1['calculation']['billable_quantity'], 50.0)

        next_sl = self.db.get_next_serial_no("2026-10-27")
        self.assertEqual(next_sl, 2)

        tx2 = self.db.record_direct_transaction(
            party_type="DEALER",
            dealer_name="Lalit Hosur",
            tx_date="2026-10-27",
            flower_name="Yellow Button",
            quantity_input="32",
            rate=150.0,
            serial_no=2
        )
        self.assertEqual(tx2['serial_no'], 2)
        self.assertEqual(tx2['calculation']['reduction_quantity'], 3.0)
        self.assertEqual(tx2['calculation']['billable_quantity'], 29.0)
        self.assertEqual(tx2['calculation']['amount'], 4350.0)

        # Edit quantity and rate with a mandatory correction reason.
        updated = self.db.update_transaction_entry(
            transaction_id=tx2['transaction_id'],
            quantity="45",
            rate=160.0,
            reason="Weight re-weighed at the counter",
        )
        self.assertEqual(updated['original_quantity'], 45.0)
        self.assertEqual(updated['reduction_quantity'], 4.0)
        self.assertEqual(updated['billable_quantity'], 41.0)
        self.assertEqual(updated['rate_per_unit'], 160.0)
        self.assertEqual(updated['amount'], 6560.0)

        reassigned_edit = self.db.update_transaction_entry(
            transaction_id=tx2['transaction_id'],
            dealer_name="Vinod Marya",
            reason="Dealer corrected on the bill",
        )
        self.assertEqual(reassigned_edit['party_name_snapshot'], "Vinod Marya")

        records = self.db.get_daily_dealer_records("2026-10-27")
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]['serial_no'], 1)
        self.assertEqual(records[0]['party_name_snapshot'], "Lalit Hosur")
        self.assertEqual(records[1]['serial_no'], 2)
        self.assertEqual(records[1]['party_name_snapshot'], "Vinod Marya")
        self.assertEqual(records[1]['billable_quantity'], 41.0)
        self.assertEqual(records[1]['amount'], 6560.0)

        # Every edit keeps a full before/after snapshot.
        revisions = self.db.get_transaction_revisions(tx2['transaction_id'])
        actions = [r['action'] for r in revisions]
        self.assertEqual(actions[0], 'CREATE')
        self.assertGreaterEqual(actions.count('UPDATE'), 2)
        update_rev = revisions[1]
        self.assertEqual(update_rev['before']['lines'][0]['original_quantity'], 32.0)
        self.assertEqual(update_rev['after']['lines'][0]['original_quantity'], 45.0)
        self.assertEqual(update_rev['reason'], "Weight re-weighed at the counter")
        self.assertTrue(update_rev['after_hash'])

    def test_auto_store_dealer_and_flower_master_and_search(self):
        """Test automatic persistence of new dealers and flowers in SQLite database."""
        d1 = self.db.get_or_create_dealer("PALANISAMY BROTHERS", location="Hosur Flower Market")
        self.assertTrue(d1['is_new'])
        self.assertEqual(d1['dealer_name'], "PALANISAMY BROTHERS")
        self.assertIsNotNone(d1['dealer_id'])

        d2 = self.db.get_or_create_dealer("PALANISAMY BROTHERS")
        self.assertFalse(d2['is_new'])
        self.assertEqual(d2['dealer_id'], d1['dealer_id'])

        f1 = self.db.get_or_create_flower("White Sevvanthi")
        self.assertTrue(f1['is_new'])
        self.assertEqual(f1['print_code'], "W")
        self.assertEqual(f1['unit'], "kg")
        self.assertIsNotNone(f1['flower_id'])

        f2 = self.db.get_or_create_flower("white sevvanthi")
        self.assertFalse(f2['is_new'])
        self.assertEqual(f2['flower_id'], f1['flower_id'])

        tx = self.db.record_direct_transaction(
            party_type="DEALER",
            dealer_name="KANNAN FLOWER MART",
            flower_name="Bangalore Rose",
            tx_date="2026-11-09",
            quantity_input="40",
            rate=120.0
        )
        self.assertEqual(tx['party_name'], "KANNAN FLOWER MART")
        self.assertEqual(tx['flower_name'], "Bangalore Rose")
        self.assertEqual(tx['print_code'], "R")
        self.assertIsNotNone(tx['dealer_id'])
        self.assertIsNotNone(tx['flower_id'])

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM dealers WHERE dealer_name = 'KANNAN FLOWER MART'")
            self.assertIsNotNone(cursor.fetchone())
            cursor.execute("SELECT * FROM flower_varieties WHERE flower_name = 'Bangalore Rose'")
            self.assertIsNotNone(cursor.fetchone())

    def test_purge_is_disabled(self):
        """Any purge attempt raises instead of erasing committed records."""
        cid = self.db.create_customer("Retention Customer")
        fid = self.db.create_flower("Retention Flower")
        self.db.record_direct_transaction(
            party_type="CUSTOMER", party_id=cid, tx_date="2020-01-10",
            flower_id=fid, quantity_input="20", rate=50.0
        )
        with self.assertRaises(ValueError):
            self.db.purge_old_data(self.tmpdir, "OWNER")
        self.assertEqual(self.db.get_retention_status()['total_active_records'], 1)

    def test_concurrent_writes_do_not_collide(self):
        """Concurrent operators must never create duplicate transaction numbers."""
        did = self.db.create_dealer("CONCURRENT DEALER", "Hosur")
        fid = self.db.create_flower("Concurrent Rose")
        errors = []

        def worker(i):
            try:
                self.db.record_direct_transaction(
                    party_type="DEALER", party_id=did, tx_date="2026-10-30",
                    flower_id=fid, quantity_input="25", rate=100.0,
                )
            except Exception as exc:  # pragma: no cover - failure path
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [], f"Concurrent writes failed: {errors}")
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*), COUNT(DISTINCT transaction_number) FROM transactions")
            total, distinct = cursor.fetchone()
        self.assertEqual(total, 20)
        self.assertEqual(distinct, 20)

    def test_connection_is_released_after_each_call(self):
        """get_connection must close its handle so long runs cannot leak descriptors."""
        for _ in range(50):
            with self.db.get_connection() as conn:
                conn.execute("SELECT 1")
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM dealers")
            cursor.fetchone()


if __name__ == '__main__':
    unittest.main()
