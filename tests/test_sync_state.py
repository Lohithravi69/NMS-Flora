import os
import sys
import unittest
import tempfile
import shutil
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / 'src'))
sys.path.insert(0, str(ROOT_DIR))

try:
    from storage.database import DatabaseManager
except ImportError:
    from src.storage.database import DatabaseManager

class TestMultiDeviceSyncState(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmp_dir, "test_sync.db")
        self.local_dir = os.path.join(self.tmp_dir, "local_data")
        self.db = DatabaseManager(self.db_path, local_dir=self.local_dir)

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_sync_state_initial_structure(self):
        state = self.db.get_sync_state("2026-11-21")
        self.assertIn('version', state)
        self.assertIn('audit_id', state)
        self.assertIn('tx_count', state)
        self.assertIn('dealer_count', state)
        self.assertIn('flower_count', state)
        self.assertIn('next_serial', state)
        self.assertIn('date', state)
        self.assertIn('server_time', state)
        self.assertEqual(state['date'], "2026-11-21")
        self.assertEqual(state['next_serial'], 1)

    def test_sync_state_increments_on_transaction_commit(self):
        init_state = self.db.get_sync_state("2026-11-21")
        init_ver = init_state['version']

        # Add transaction
        self.db.record_direct_transaction(
            party_type="DEALER",
            dealer_name="KAVIN FLOWERS",
            tx_date="2026-11-21",
            flower_name="BUTTON ROSE",
            print_code="BR",
            quantity_input=50.0,
            rate=120.0,
            operator="OPERATOR"
        )

        after_state = self.db.get_sync_state("2026-11-21")
        self.assertGreater(after_state['version'], init_ver)
        self.assertEqual(after_state['tx_count'], 1)
        self.assertEqual(after_state['next_serial'], 2)

    def test_sync_state_increments_on_row_edit_and_void(self):
        res = self.db.record_direct_transaction(
            party_type="DEALER",
            dealer_name="KAVIN FLOWERS",
            tx_date="2026-11-21",
            flower_name="BUTTON ROSE",
            print_code="BR",
            quantity_input=50.0,
            rate=120.0,
            operator="OPERATOR"
        )
        tx_id = res['transaction_id']
        state1 = self.db.get_sync_state("2026-11-21")

        # Edit row
        self.db.update_transaction_entry(
            transaction_id=tx_id,
            quantity=60.0,
            reason="Weight correction",
            operator="OPERATOR"
        )
        state2 = self.db.get_sync_state("2026-11-21")
        self.assertGreater(state2['version'], state1['version'])

        # Void row
        self.db.void_transaction(tx_id, reason="Customer cancelled sale", operator="OPERATOR")
        state3 = self.db.get_sync_state("2026-11-21")
        self.assertGreater(state3['version'], state2['version'])

if __name__ == '__main__':
    unittest.main()
