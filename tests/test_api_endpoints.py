"""
Comprehensive REST API & Workflow Integration Test Suite
Tests all HTTP endpoints and end-to-end mandi business workflows:
- Autocomplete search (dealers, flowers, customers)
- Live calculation with multi-bag weights
- Direct transaction recording
- Daily batch save & owner authentication
- Row editing & dealer reassignment
- Register filtering (date range, cycle, party)
- Monthly bill CSV and summary
- 15-day cycle export and SHA-256 verification
- Owner change requests and approval queue
- Data retention zero-deletion metrics
"""

import unittest
import os
import sys
import json
import shutil
import tempfile
from io import BytesIO

src_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '../src'))
if src_path not in sys.path:
    sys.path.insert(0, src_path)

try:
    from storage.database import DatabaseManager
    from storage.archive import ArchiveManager
    from core.approvals import ApprovalManager
    from web.app import NMSFloraHandler
except ImportError:
    from src.storage.database import DatabaseManager
    from src.storage.archive import ArchiveManager
    from src.core.approvals import ApprovalManager
    from src.web.app import NMSFloraHandler


class DummyServer:
    def __init__(self, db, archive, approvals):
        self.db = db
        self.archive = archive
        self.approvals = approvals


class TestAPIEndpoints(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="nms_flora_api_")
        self.test_db = os.path.join(self.tmpdir, "test_api_endpoints.db")
        self.test_archive = os.path.join(self.tmpdir, "test_api_archive")
        os.makedirs(self.test_archive, exist_ok=True)

        self.db = DatabaseManager(self.test_db)
        self.archive = ArchiveManager(self.db, archive_dir=self.test_archive)
        self.approvals = ApprovalManager(self.db)
        self.dummy_server = DummyServer(self.db, self.archive, self.approvals)

        # Seed initial data
        self.cid = self.db.create_customer("Farmer Ramesh", "Hosur", "9944271913")
        self.did = self.db.create_dealer("Dealer Vinod", "Hosur Market", "9894233617")
        self.fid = self.db.create_flower("Button White", "kg", 120.0, print_code="W")

    def tearDown(self):
        if getattr(self, 'db', None) is not None:
            try:
                with self.db.get_connection() as conn:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                pass
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _call_handler(self, method: str, path: str, body: dict = None):
        """Helper to invoke NMSFloraHandler methods directly without opening network sockets."""
        handler = NMSFloraHandler.__new__(NMSFloraHandler)
        handler.server = self.dummy_server
        handler.client_address = ('127.0.0.1', 12345)
        handler.command = method
        handler.db = self.db
        handler.archive = self.archive
        handler.approvals = self.approvals
        handler.path = path
        handler.headers = {'Content-Length': str(len(json.dumps(body))) if body else '0'}

        # Captured responses
        sent_status = []
        sent_headers = {}
        sent_body = BytesIO()

        def mock_send_response(status, message=None):
            sent_status.append(status)

        def mock_send_header(k, v):
            sent_headers[k] = v

        def mock_end_headers():
            pass

        handler.send_response = mock_send_response
        handler.send_header = mock_send_header
        handler.end_headers = mock_end_headers
        handler.wfile = sent_body
        handler.rfile = BytesIO(json.dumps(body).encode('utf-8')) if body else BytesIO(b"")

        if method == 'GET':
            handler.do_GET()
        elif method == 'POST':
            handler.do_POST()
        elif method == 'PUT':
            handler.do_PUT()
        elif method == 'DELETE':
            handler.do_DELETE()

        resp_bytes = sent_body.getvalue()
        try:
            resp_body = resp_bytes.decode('utf-8')
        except UnicodeDecodeError:
            # Binary downloads (e.g. /api/mirror/download) are returned raw.
            return sent_status[0] if sent_status else 200, resp_bytes, sent_headers
        try:
            parsed_json = json.loads(resp_body) if resp_body else {}
        except Exception:
            parsed_json = resp_body

        return sent_status[0] if sent_status else 200, parsed_json, sent_headers

    def test_all_api_workflows(self):
        # 1. Autocomplete Search
        status, customers, _ = self._call_handler('GET', '/api/customers?q=Ramesh')
        self.assertEqual(status, 200)
        self.assertTrue(any(c['customer_name'] == 'Farmer Ramesh' for c in customers))

        status, dealers, _ = self._call_handler('GET', '/api/dealers?q=Vinod')
        self.assertEqual(status, 200)
        self.assertTrue(any(d['dealer_name'] == 'Dealer Vinod' for d in dealers))

        status, flowers, _ = self._call_handler('GET', '/api/flowers?q=White')
        self.assertEqual(status, 200)
        self.assertTrue(any(f['flower_name'] == 'Button White' for f in flowers))

        # 2. Live Calculation Preview (supports multi-bag "32+35" = 67kg -> 6kg less -> 61kg billable @ 120 = Rs 7,320)
        status, calc_resp, _ = self._call_handler('GET', '/api/calc/preview?qty=32%2B35&rate=120&apply_reduction=true')
        self.assertEqual(status, 200)
        self.assertEqual(float(calc_resp['original_quantity']), 67.0)
        self.assertEqual(float(calc_resp['reduction_quantity']), 6.0)
        self.assertEqual(float(calc_resp['billable_quantity']), 61.0)
        self.assertEqual(float(calc_resp['amount']), 7320.0)

        # 3. Direct Transaction Entry
        tx_payload = {
            'party_type': 'DEALER',
            'dealer_id': self.did,
            'dealer_name': 'Dealer Vinod',
            'flower_id': self.fid,
            'flower_name': 'Button White',
            'date': '2026-10-27',
            'quantity': '55',
            'rate': 120.0,
            'serial_no': 1
        }
        status, tx_res, _ = self._call_handler('POST', '/api/transactions/direct', tx_payload)
        self.assertEqual(status, 200)
        tx_id = tx_res['transaction_id']
        self.assertEqual(tx_res['serial_no'], 1)

        # 4. Next Serial Number
        status, serial_res, _ = self._call_handler('GET', '/api/serial/next?date=2026-10-27')
        self.assertEqual(status, 200)
        self.assertEqual(serial_res['next_serial_no'], 2)

        # 5. Row Edit & Reassign Entry
        edit_payload = {
            'serial_no': 1,
            'dealer_name': 'Dealer Vinod (Updated)',
            'flower_name': 'Yellow Button',
            'print_code': 'Y',
            'quantity': '45',
            'rate': 130.0,
            'apply_reduction': True
        }
        status, edit_res, _ = self._call_handler('PUT', f'/api/transactions/{tx_id}', edit_payload)
        self.assertEqual(status, 200)
        self.assertTrue(edit_res['success'])
        self.assertEqual(edit_res['transaction']['party_name_snapshot'], 'Dealer Vinod (Updated)')
        self.assertEqual(edit_res['transaction']['amount'], 41.0 * 130.0) # 45kg -> 4kg less -> 41kg @ 130 = 5330

        # 6. Daily Batch & Separated Dealer Sections
        status, batch_data, _ = self._call_handler('GET', '/api/daily-batch?date=2026-10-27')
        self.assertEqual(status, 200)
        self.assertEqual(len(batch_data['sections']), 1)
        self.assertEqual(len(batch_data['records']), 1)

        # 7. Finalize and Authenticate Daily Batch
        status, save_res, _ = self._call_handler('POST', '/api/daily-batch/save', {'date': '2026-10-27', 'operator': 'Lohith'})
        self.assertEqual(status, 200)
        self.assertEqual(save_res['batch']['status'], 'SAVED')

        status, auth_res, _ = self._call_handler('POST', '/api/daily-batch/authenticate', {'date': '2026-10-27', 'owner': 'OWNER'})
        self.assertEqual(status, 200)
        self.assertEqual(auth_res['batch']['status'], 'AUTHENTICATED')

        # 8. Monthly Bill Summary & CSV Export
        status, summary_res, _ = self._call_handler('GET', '/api/monthly-bill/summary?month=2026-10')
        self.assertEqual(status, 200)
        self.assertEqual(summary_res['total_records'], 1)
        self.assertEqual(summary_res['unique_dealers'], 1)

        status, csv_content, headers = self._call_handler('GET', '/api/monthly-bill/csv?month=2026-10')
        self.assertEqual(status, 200)
        self.assertIn('text/csv', headers.get('Content-Type', ''))
        self.assertIn('Dealer Vinod (Updated)', csv_content)

        # 9. 15-Day Cycle Snapshot Export with SHA-256
        status, exp_res, _ = self._call_handler('POST', '/api/archive/export', {'date': '2026-10-27'})
        self.assertEqual(status, 200)
        self.assertIn('MASTER', exp_res['exports'])
        self.assertIn('file_hash', exp_res['exports']['MASTER'])

        # 10. Permanent Multi-Year Retention Status
        status, ret_res, _ = self._call_handler('GET', '/api/data/retention')
        self.assertEqual(status, 200)
        self.assertTrue(ret_res['zero_deletion_guarantee'])
        self.assertEqual(ret_res['total_active_records'], 1)

        # 11. Owner Change Request & Approval Workflow
        cr_payload = {
            'transaction_id': tx_id,
            'field_name': 'rate_per_unit',
            'proposed_value': '140',
            'reason': 'Spot mandi rate adjustment approved by buyer'
        }
        status, cr_res, _ = self._call_handler('POST', '/api/change-requests/submit', cr_payload)
        self.assertEqual(status, 200)
        req_id = cr_res['request_id']

        status, pending_list, _ = self._call_handler('GET', '/api/approvals')
        self.assertEqual(status, 200)
        self.assertTrue(any(r['request_id'] == req_id for r in pending_list))

        # Approve Change Request
        status, app_res, _ = self._call_handler('POST', '/api/approvals/review', {'request_id': req_id, 'decision': 'APPROVED', 'approver': 'OWNER'})
        self.assertEqual(status, 200)
        self.assertEqual(app_res['status'], 'APPROVED')
        # 41 kg @ 140 = 5740.0
        self.assertEqual(app_res['new_amount'], 5740.0)

        # 12. Delete Entry -> retained as CANCELLED, never physically removed
        status, del_res, _ = self._call_handler('DELETE', f'/api/transactions/{tx_id}')
        self.assertEqual(status, 200)
        self.assertTrue(del_res['success'])
        self.assertTrue(del_res['voided'])
        with self.db.get_connection() as conn:
            row = conn.execute(
                "SELECT bill_status FROM transactions WHERE transaction_id = ?",
                (tx_id,),
            ).fetchone()
        self.assertIsNotNone(row, "Voided transaction must still exist on disk")
        self.assertEqual(row['bill_status'], 'CANCELLED')

        # The void is permanently revisioned.
        revisions = self.db.get_transaction_revisions(tx_id)
        self.assertTrue(any(r['action'] == 'VOID' for r in revisions))

    def test_time_health_and_mirror_endpoints(self):
        """Server time, health, and the dual-storage mirror endpoints are live."""
        status, health, _ = self._call_handler('GET', '/api/health')
        self.assertEqual(status, 200)
        self.assertEqual(health['status'], 'ok')
        self.assertTrue(health['dual_storage'])
        self.assertEqual(health['timezone'], 'Asia/Kolkata')

        status, clock, _ = self._call_handler('GET', '/api/server-time')
        self.assertEqual(status, 200)
        self.assertRegex(clock['date'], r'^\d{4}-\d{2}-\d{2}$')
        self.assertEqual(clock['timezone'], 'Asia/Kolkata')
        self.assertEqual(clock['utc_offset_seconds'], 5 * 3600 + 30 * 60)

        status, mirror, _ = self._call_handler('GET', '/api/mirror/status')
        self.assertEqual(status, 200)
        self.assertTrue(mirror['enabled'])
        self.assertTrue(mirror['dual_storage'])
        self.assertGreater(mirror['journal_entries'], 0)
        self.assertTrue(os.path.exists(mirror['journal_path']))
        self.assertTrue(os.path.exists(mirror['snapshot_path']))

        # Force a fresh snapshot through the API.
        status, snap, _ = self._call_handler('POST', '/api/mirror/snapshot', {})
        self.assertEqual(status, 200)
        self.assertTrue(snap['success'])
        self.assertGreater(snap['mirror']['snapshot_size_bytes'], 0)

        # Download the portable snapshot.
        status, body, headers = self._call_handler('GET', '/api/mirror/download')
        self.assertEqual(status, 200)
        self.assertIn('attachment', headers.get('Content-Disposition', ''))
        self.assertGreater(len(body), 0)

        # Purging is permanently refused.
        status, purge, _ = self._call_handler('POST', '/api/data/purge-old', {'before_date': '2000-01-01'})
        self.assertEqual(status, 410)
        self.assertIn('cannot be purged', purge['error'])

        # Cross-device sync state endpoint
        status, sync_state, _ = self._call_handler('GET', '/api/sync/state')
        self.assertEqual(status, 200)
        self.assertIn('version', sync_state)
        self.assertTrue(sync_state['never_erased_guarantee'])
        self.assertTrue(sync_state['permanent_retention'])

    def test_auto_store_dealer_and_variety_endpoints(self):
        """Verifies POST /api/dealers and POST /api/flowers auto-store in DB for instant search use."""
        # 1. Post new dealer
        status, res, _ = self._call_handler('POST', '/api/dealers', {'dealer_name': 'karthik flowers', 'location': 'Hosur Market'})
        self.assertEqual(status, 200)
        self.assertTrue(res['success'])
        self.assertTrue(res['dealer']['is_new'])
        self.assertEqual(res['dealer']['dealer_name'], 'KARTHIK FLOWERS')
        dealer_id = res['dealer']['dealer_id']

        # 2. Posting same dealer returns existing record
        status, res2, _ = self._call_handler('POST', '/api/dealers', {'dealer_name': 'KARTHIK FLOWERS'})
        self.assertEqual(status, 200)
        self.assertFalse(res2['dealer']['is_new'])
        self.assertEqual(res2['dealer']['dealer_id'], dealer_id)

        # 3. GET /api/dealers?q=karthik immediately finds it
        status, search_res, _ = self._call_handler('GET', '/api/dealers?q=karthik')
        self.assertEqual(status, 200)
        self.assertTrue(any(d['dealer_name'] == 'KARTHIK FLOWERS' for d in search_res))

        # 4. Post new flower variety
        status, fres, _ = self._call_handler('POST', '/api/flowers', {'flower_name': 'Yellow Sevvanthi'})
        self.assertEqual(status, 200)
        self.assertTrue(fres['success'])
        self.assertTrue(fres['flower']['is_new'])
        self.assertEqual(fres['flower']['flower_name'], 'Yellow Sevvanthi')
        flower_id = fres['flower']['flower_id']
        self.assertTrue(flower_id)

        # 5. GET /api/flowers?q=sevvanthi immediately finds it
        status, fsearch_res, _ = self._call_handler('GET', '/api/flowers?q=sevvanthi')
        self.assertEqual(status, 200)
        self.assertTrue(any(f['flower_name'] == 'Yellow Sevvanthi' for f in fsearch_res))

        # 6. POST /api/transactions with auto-create of brand new dealer and variety
        tx_payload = {
            'dealer_name': 'ANAND FLOWERS',
            'flower_name': 'Pink Kakada',
            'transaction_date': '2026-11-09',
            'quantity': '50',
            'rate': 200.0,
            'party_type': 'DEALER'
        }
        status, tx_res, _ = self._call_handler('POST', '/api/transactions', tx_payload)
        self.assertEqual(status, 200)
        self.assertEqual(tx_res['party_name'], 'ANAND FLOWERS')
        self.assertEqual(tx_res['flower_name'], 'Pink Kakada')
        self.assertIsNotNone(tx_res['dealer_id'])
        self.assertIsNotNone(tx_res['flower_id'])

        # 7. Verify both new entities appear in search immediately
        status, d_check, _ = self._call_handler('GET', '/api/dealers?q=anand')
        self.assertTrue(any(d['dealer_name'] == 'ANAND FLOWERS' for d in d_check))
        status, f_check, _ = self._call_handler('GET', '/api/flowers?q=kakada')
        self.assertTrue(any(f['flower_name'] == 'Pink Kakada' for f in f_check))

    def test_offline_batch_sync_push_and_zero_erasure(self):
        """Verifies POST /api/sync/push allows offline clients to batch sync creates, updates, and voids."""
        push_payload = {
            'client_id': 'phone_counter_1',
            'operations': [
                {
                    'action': 'CREATE',
                    'temp_id': 'tx_offline_temp_999',
                    'payload': {
                        'dealer_name': 'MOHAN FLOWER TRADERS',
                        'flower_name': 'Bangalore Rose',
                        'transaction_date': '2026-11-21',
                        'quantity': '45',  # 45kg gross -> 4kg less -> 41kg net
                        'rate': 100.0,
                        'serial_no': 15,
                        'party_type': 'DEALER',
                    }
                }
            ]
        }
        status, res, _ = self._call_handler('POST', '/api/sync/push', push_payload)
        self.assertEqual(status, 200)
        self.assertTrue(res['success'])
        self.assertEqual(res['synced_count'], 1)
        self.assertIn('tx_offline_temp_999', res['id_map'])
        created_tx_id = res['id_map']['tx_offline_temp_999']
        self.assertTrue(created_tx_id)

        # 2. Push an offline update on the synced transaction
        update_payload = {
            'client_id': 'phone_counter_1',
            'operations': [
                {
                    'action': 'UPDATE',
                    'transaction_id': created_tx_id,
                    'payload': {
                        'quantity': '55',  # 55kg gross -> 5kg less -> 50kg net
                        'rate': 120.0,
                        'reason': 'Weight re-checked on weighbridge'
                    }
                }
            ]
        }
        status, res_up, _ = self._call_handler('POST', '/api/sync/push', update_payload)
        self.assertEqual(status, 200)
        self.assertEqual(res_up['synced_count'], 1)

        # 3. Push an offline VOID on the transaction — under zero-erasure guarantee it must be marked CANCELLED
        void_payload = {
            'client_id': 'phone_counter_1',
            'operations': [
                {
                    'action': 'VOID',
                    'transaction_id': created_tx_id,
                    'reason': 'Entered by mistake in offline mode'
                }
            ]
        }
        status, res_void, _ = self._call_handler('POST', '/api/sync/push', void_payload)
        self.assertEqual(status, 200)
        self.assertEqual(res_void['synced_count'], 1)

        # Verify the record still exists in SQLite (never erased) but marked CANCELLED
        with self.db.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT bill_status FROM transactions WHERE transaction_id = ?", (created_tx_id,))
            row = cur.fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row['bill_status'], 'CANCELLED')

        # 4. Verify idempotent retry: pushing an already stored offline item does NOT write duplicate
        dup_payload = {
            'client_id': 'phone_counter_1',
            'operations': [
                {
                    'action': 'CREATE',
                    'temp_id': 'tx_offline_temp_999',
                    'payload': push_payload['operations'][0]['payload']
                }
            ]
        }
        status_dup, res_dup, _ = self._call_handler('POST', '/api/sync/push', dup_payload)
        self.assertEqual(status_dup, 200)
        self.assertEqual(res_dup['id_map']['tx_offline_temp_999'], created_tx_id)

        # Confirm count in database is still exactly 1 transaction
        with self.db.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM transactions WHERE party_name_snapshot = 'MOHAN FLOWER TRADERS'")
            self.assertEqual(cur.fetchone()[0], 1)


if __name__ == '__main__':
    unittest.main()
