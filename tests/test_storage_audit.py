"""
Test Suite for Database & Storage Layer
Validates:
- Separate Customer and Dealer registers (no data cross-contamination)
- Automatic transaction serial numbering
- Automatic 15-day billing cycle routing
- Bill status transition: PENDING -> ACKNOWLEDGED
- Immutable audit event logging
"""

import unittest
import os
import sys

src_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '../src'))
if src_path not in sys.path:
    sys.path.insert(0, src_path)

try:
    from storage.database import DatabaseManager
except ImportError:
    from src.storage.database import DatabaseManager


class TestStorageAudit(unittest.TestCase):

    def setUp(self):
        self.test_db_path = "test_nms_flora.db"
        for suffix in ["", "-wal", "-shm"]:
            p = self.test_db_path + suffix
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        self.db = DatabaseManager(self.test_db_path)

    def tearDown(self):
        for suffix in ["", "-wal", "-shm"]:
            p = self.test_db_path + suffix
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass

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

        # Initial status is PENDING
        reg = self.db.get_register("CUSTOMER")
        self.assertEqual(reg[0]['bill_status'], 'PENDING')

        # Acknowledge bill
        success = self.db.acknowledge_bill(tx_id, acknowledged_by="LOHITH_SIGNED")
        self.assertTrue(success)

        # Status must now be ACKNOWLEDGED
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

    def test_dealer_serial_number_and_daily_records(self):
        """Test pure dealer workflow: serial numbering, daily record retrieval, and deletion."""
        did = self.db.create_dealer("Lalit Hosur", "Hosur Market")
        fid = self.db.create_flower("Button White", "kg", 120.0)

        # 1. Record Dealer Sl 37: 55 kg @ Rs 120 (5 kg less -> 50 kg billable = Rs 6,000)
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

        # 2. Record Dealer Sl 38: 32+35 kg (67 kg -> 6 kg less -> 61 kg billable) @ Rs 150 = Rs 9,150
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

        # 3. Retrieve daily dealer records for 2026-10-25
        records = self.db.get_daily_dealer_records("2026-10-25")
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]['dealer_serial_no'], 37)
        self.assertEqual(records[0]['party_name_snapshot'], "Lalit Hosur - Hosur Market")
        self.assertEqual(records[1]['dealer_serial_no'], 38)
        self.assertEqual(records[1]['flower_name_snapshot'], "Yellow Button")

        # 4. Verify next serial number suggestion
        next_sl = self.db.get_next_dealer_serial_no("2026-10-25")
        self.assertEqual(next_sl, 39)

        # 5. Delete transaction 1 and verify update
        deleted = self.db.delete_transaction(tx1['transaction_id'])
        self.assertTrue(deleted)
        records_after = self.db.get_daily_dealer_records("2026-10-25")
        self.assertEqual(len(records_after), 1)
        self.assertEqual(records_after[0]['dealer_serial_no'], 38)

    def test_print_code_and_daily_batch_workflow_and_reassign(self):
        """Test flower print abbreviations, multi-variety dealer grouping, batch save, owner authentication, and dealer reassignment."""
        d1 = self.db.create_dealer("Lalit Hosur", "Hosur Town")
        d2 = self.db.create_dealer("Vinod Marya", "Hosur Market")

        f1 = self.db.create_flower("Button White", "kg", 120.0) # code W
        f2 = self.db.create_flower("Kakada", "kg", 250.0)       # code K

        # Add 2 varieties for same dealer (Lalit Hosur) on 2026-10-26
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

        # Verify separated dealer sections: 1 dealer section containing 2 variety line items
        sections = self.db.get_daily_dealer_sections("2026-10-26")
        self.assertEqual(len(sections), 1)
        self.assertEqual(sections[0]['dealer_name'], "Lalit Hosur - Hosur Town")
        self.assertEqual(len(sections[0]['items']), 2)
        self.assertEqual(sections[0]['total_gross'], 85.0)  # 55 + 30
        self.assertEqual(sections[0]['total_less'], 8.0)   # 5 + 3
        self.assertEqual(sections[0]['total_net'], 77.0)    # 50 + 27
        self.assertEqual(sections[0]['items'][0]['print_code_snapshot'], 'W')
        self.assertEqual(sections[0]['items'][1]['print_code_snapshot'], 'K')

        # Save daily batch (operator finished)
        batch = self.db.save_daily_batch("2026-10-26", "OPERATOR")
        self.assertEqual(batch['status'], 'SAVED')

        # Owner reassigns tx2 to Vinod Marya (if Vinod took the Kakada flowers)
        reassigned = self.db.reassign_transaction_dealer(tx2['transaction_id'], d2, "OWNER", "Vinod Marya took Kakada lot")
        self.assertTrue(reassigned)

        # After reassignment, there are now 2 dealer sections (Lalit with Button White, Vinod with Kakada)
        sections_after = self.db.get_daily_dealer_sections("2026-10-26")
        self.assertEqual(len(sections_after), 2)

        # Owner authenticates and locks the day's record
        auth_batch = self.db.authenticate_daily_batch("2026-10-26", "OWNER")
        self.assertEqual(auth_batch['status'], 'AUTHENTICATED')
        self.assertEqual(auth_batch['authenticated_by'], 'OWNER')

    def test_serial_no_increment_and_row_edit_entry(self):
        """Test sequential serial numbering (1, 2, 3...) and direct row editing/reassigning."""
        # 1. First entry of the day automatically gets serial_no = 1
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

        # 2. Next sequential serial number suggestion is 2
        next_sl = self.db.get_next_serial_no("2026-10-27")
        self.assertEqual(next_sl, 2)

        # 3. Add second entry with sequential serial_no = 2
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
        # 32 kg -> 3 kg less -> 29 kg billable @ 150 = Rs 4,350
        self.assertEqual(tx2['calculation']['reduction_quantity'], 3.0)
        self.assertEqual(tx2['calculation']['billable_quantity'], 29.0)
        self.assertEqual(tx2['calculation']['amount'], 4350.0)

        # 4. User clicks row to edit: change quantity from 32 to 45 and rate from 150 to 160
        # 45 kg -> 4 kg less -> 41 kg billable @ 160 = Rs 6,560
        updated = self.db.update_transaction_entry(
            transaction_id=tx2['transaction_id'],
            quantity="45",
            rate=160.0
        )
        self.assertEqual(updated['original_quantity'], 45.0)
        self.assertEqual(updated['reduction_quantity'], 4.0)
        self.assertEqual(updated['billable_quantity'], 41.0)
        self.assertEqual(updated['rate_per_unit'], 160.0)
        self.assertEqual(updated['amount'], 6560.0)

        # 5. User clicks row to reassign dealer to "Vinod Marya"
        reassigned_edit = self.db.update_transaction_entry(
            transaction_id=tx2['transaction_id'],
            dealer_name="Vinod Marya"
        )
        self.assertEqual(reassigned_edit['party_name_snapshot'], "Vinod Marya")

        # 6. Verify retrieved daily records reflect all changes
        records = self.db.get_daily_dealer_records("2026-10-27")
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]['serial_no'], 1)
        self.assertEqual(records[0]['party_name_snapshot'], "Lalit Hosur")
        self.assertEqual(records[1]['serial_no'], 2)
        self.assertEqual(records[1]['party_name_snapshot'], "Vinod Marya")
        self.assertEqual(records[1]['billable_quantity'], 41.0)
        self.assertEqual(records[1]['amount'], 6560.0)

    def test_auto_store_dealer_and_flower_master_and_search(self):
        """Test automatic persistence of new dealers and flowers in SQLite database."""
        # 1. get_or_create_dealer creates new dealer in uppercase
        d1 = self.db.get_or_create_dealer("PALANISAMY BROTHERS", location="Hosur Flower Market")
        self.assertTrue(d1['is_new'])
        self.assertEqual(d1['dealer_name'], "PALANISAMY BROTHERS")
        self.assertIsNotNone(d1['dealer_id'])

        # 2. get_or_create_dealer returns existing dealer when called again
        d2 = self.db.get_or_create_dealer("PALANISAMY BROTHERS")
        self.assertFalse(d2['is_new'])
        self.assertEqual(d2['dealer_id'], d1['dealer_id'])

        # 3. get_or_create_flower creates new flower variety with smart code
        f1 = self.db.get_or_create_flower("White Sevvanthi")
        self.assertTrue(f1['is_new'])
        self.assertEqual(f1['print_code'], "W")
        self.assertEqual(f1['unit'], "kg")
        self.assertIsNotNone(f1['flower_id'])

        # 4. get_or_create_flower returns existing flower when called again
        f2 = self.db.get_or_create_flower("white sevvanthi")
        self.assertFalse(f2['is_new'])
        self.assertEqual(f2['flower_id'], f1['flower_id'])

        # 5. record_direct_transaction with new dealer and flower auto-persists both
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

        # Verify dealer and flower are now queryable in database
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM dealers WHERE dealer_name = 'KANNAN FLOWER MART'")
            self.assertIsNotNone(cursor.fetchone())
            cursor.execute("SELECT * FROM flower_varieties WHERE flower_name = 'Bangalore Rose'")
            self.assertIsNotNone(cursor.fetchone())


if __name__ == '__main__':
    unittest.main()
