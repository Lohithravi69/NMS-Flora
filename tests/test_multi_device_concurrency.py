"""
NMS Flora - Multi-Device Concurrency & Conflict-Free Viewing Test Suite
Verifies that:
1. Multiple devices can simultaneously view, poll, and update bills without database locking conflicts.
2. High-concurrency operations (concurrent writers, polling sync state, reading batches) execute cleanly.
3. Multiple offline devices pushing batch sync queues do not collide and maintain zero data loss.
"""

import os
import sys
import time
import shutil
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

# Setup paths
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / 'src'))
sys.path.insert(0, str(ROOT_DIR))

try:
    from storage.database import DatabaseManager
    from core.clock import today_str
except ImportError:
    from src.storage.database import DatabaseManager
    from src.core.clock import today_str


class TestMultiDeviceConcurrency(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="nms_flora_concurrency_test_")
        self.db_path = os.path.join(self.temp_dir, "nms_flora_concurrent.db")
        self.local_dir = os.path.join(self.temp_dir, "local_data", "nms_flora_concurrent")
        self.db = DatabaseManager(self.db_path, local_dir=self.local_dir)
        self.today = today_str()

    def tearDown(self):
        try:
            shutil.rmtree(self.temp_dir, ignore_errors=True)
        except Exception:
            pass

    def test_concurrent_multi_device_viewing_and_updating(self):
        """Simulate multiple devices (Counter PC, Laptops, Owner Phones) simultaneously
        writing bills, polling sync state, reading daily batches, and editing rates.
        Verifies 0 database locking errors and 0 data conflicts."""
        num_writers = 4
        num_readers = 6
        items_per_writer = 5
        errors = []
        created_tx_ids = []
        lock = threading.Lock()

        def writer_task(writer_id):
            try:
                for i in range(items_per_writer):
                    dealer_name = f"DEALER_{writer_id}"
                    flower = "Button Yellow" if i % 2 == 0 else "Button White"
                    pcode = "Y" if i % 2 == 0 else "W"
                    qty = f"{20 + i*5}"
                    rate = 100.0 + i*10

                    res = self.db.record_direct_transaction(
                        party_type="DEALER",
                        tx_date=self.today,
                        quantity_input=qty,
                        rate=rate,
                        serial_no=None, # auto-increment
                        dealer_name=dealer_name,
                        flower_name=flower,
                        print_code=pcode,
                        apply_reduction=True,
                        operator=f"DEV_WRITER_{writer_id}"
                    )
                    if not res.get('transaction_id'):
                        with lock:
                            errors.append(f"Writer {writer_id} item {i} failed: {res}")
                    else:
                        with lock:
                            created_tx_ids.append(res['transaction_id'])
                    time.sleep(0.01)
            except Exception as e:
                with lock:
                    errors.append(f"Writer {writer_id} exception: {str(e)}")

        def reader_sync_task(reader_id):
            try:
                for _ in range(15):
                    # Simulates client polling /api/sync/state
                    state = self.db.get_sync_state(self.today)
                    if not state or 'version' not in state:
                        with lock:
                            errors.append(f"Reader {reader_id} got invalid sync state: {state}")
                    time.sleep(0.005)
            except Exception as e:
                with lock:
                    errors.append(f"Reader {reader_id} exception: {str(e)}")

        def reader_batch_task(reader_id):
            try:
                for _ in range(10):
                    # Simulates client reading /api/daily-batch and /api/registers
                    sections = self.db.get_daily_dealer_sections(self.today)
                    records = self.db.get_daily_dealer_records(self.today)
                    reg = self.db.get_register('DEALER', tx_date=self.today)
                    time.sleep(0.01)
            except Exception as e:
                with lock:
                    errors.append(f"Batch reader {reader_id} exception: {str(e)}")

        threads = []
        # Launch writers
        for w in range(num_writers):
            t = threading.Thread(target=writer_task, args=(w,))
            threads.append(t)
        # Launch sync poll readers
        for r in range(num_readers // 2):
            t = threading.Thread(target=reader_sync_task, args=(r,))
            threads.append(t)
        # Launch batch readers
        for b in range(num_readers // 2):
            t = threading.Thread(target=reader_batch_task, args=(b,))
            threads.append(t)

        # Start all threads simultaneously
        for t in threads:
            t.start()

        # Wait for all to finish
        for t in threads:
            t.join(timeout=30.0)

        # Assert no exceptions or database lock errors
        self.assertEqual(len(errors), 0, f"Errors occurred during concurrent execution: {errors}")

        # Assert all items were written
        expected_total = num_writers * items_per_writer
        self.assertEqual(len(created_tx_ids), expected_total)

        # Verify database consistency
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*), COUNT(DISTINCT transaction_number) FROM transactions WHERE transaction_date = ?", (self.today,))
            cnt, distinct_tx = cursor.fetchone()
            self.assertEqual(cnt, expected_total)
            self.assertEqual(distinct_tx, expected_total, "Every transaction must have a unique transaction number!")

        # Verify sync state version increased properly
        final_sync = self.db.get_sync_state(self.today)
        self.assertGreaterEqual(final_sync['version'], expected_total)

    def test_multi_device_batch_sync_no_conflicts(self):
        """Simulate two independent offline devices pushing queued operations
        at the same time. Verify zero conflicts, accurate ID mapping, and zero data loss."""
        # Device 1: Creates 3 bills offline
        dev1_ops = [
            {
                'action': 'CREATE',
                'temp_id': f'off_dev1_{i}',
                'payload': {
                    'party_type': 'DEALER',
                    'date': self.today,
                    'dealer_name': 'DEALER_DEV1',
                    'flower_name': 'Rose',
                    'print_code': 'R',
                    'quantity': '20',
                    'rate': 120.0,
                    'serial_no': 100 + i,
                }
            }
            for i in range(3)
        ]

        # Device 2: Creates 3 bills offline
        dev2_ops = [
            {
                'action': 'CREATE',
                'temp_id': f'off_dev2_{i}',
                'payload': {
                    'party_type': 'DEALER',
                    'date': self.today,
                    'dealer_name': 'DEALER_DEV2',
                    'flower_name': 'Jasmine',
                    'print_code': 'J',
                    'quantity': '15',
                    'rate': 300.0,
                    'serial_no': 200 + i,
                }
            }
            for i in range(3)
        ]

        # Process batches concurrently
        results = {}
        def push_batch(dev_id, ops):
            id_map = {}
            for op in ops:
                action = op['action']
                p = op['payload']
                temp_id = op['temp_id']
                res = self.db.record_direct_transaction(
                    party_type=p['party_type'],
                    tx_date=p['date'],
                    quantity_input=p['quantity'],
                    rate=p['rate'],
                    serial_no=p['serial_no'],
                    dealer_name=p['dealer_name'],
                    flower_name=p['flower_name'],
                    print_code=p['print_code'],
                    apply_reduction=True,
                    operator=f"SYNC:{dev_id}"
                )
                if temp_id and res.get('transaction_id'):
                    id_map[temp_id] = res['transaction_id']
            results[dev_id] = id_map

        t1 = threading.Thread(target=push_batch, args=("device_1", dev1_ops))
        t2 = threading.Thread(target=push_batch, args=("device_2", dev2_ops))
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        # Both devices got real IDs mapped
        self.assertEqual(len(results['device_1']), 3)
        self.assertEqual(len(results['device_2']), 3)

        # Verify all 6 transactions exist in database
        all_real_ids = list(results['device_1'].values()) + list(results['device_2'].values())
        self.assertEqual(len(set(all_real_ids)), 6, "All 6 transaction IDs must be unique!")

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM transactions WHERE transaction_id IN ({})".format(
                ','.join('?' for _ in all_real_ids)
            ), all_real_ids)
            found_count = cursor.fetchone()[0]
            self.assertEqual(found_count, 6)


if __name__ == '__main__':
    unittest.main()
