"""
NMS Flora - End-of-Cycle Dealer Bill Dispatch Tests

Verifies that:
- the correct latest completed cycle is selected around month boundaries,
- each dealer's bill is frozen into an immutable payload + signed PDF,
- later ledger edits never change an issued bill,
- WhatsApp sending is idempotent, retryable and blocked if the PDF is tampered,
- offline/missing credentials or phone numbers never lose the bill,
- the automatic scheduler freezes only the latest completed cycle.
"""

import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from io import BytesIO

src_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '../src'))
if src_path not in sys.path:
    sys.path.insert(0, src_path)

from storage.database import DatabaseManager
from core.clock import get_timezone
from core.cycle_dispatch import (
    CycleDispatchManager,
    latest_completed_cycle,
    parse_cycle_key,
    payload_digest,
    STATUS_FAILED,
    STATUS_MISSING_PHONE,
    STATUS_PENDING_CONFIG,
    STATUS_SENT,
)
from web.app import NMSFloraHandler


class DummyServer:
    def __init__(self, db, dispatch):
        self.db = db
        self.archive = None
        self.approvals = None
        self.dispatch = dispatch


class FakeSender:
    provider = 'fake_whatsapp'

    def __init__(self, configured=True):
        self.configured = configured
        self.sent = []
        self.counter = 0

    def status(self):
        return {
            'channel': 'WHATSAPP',
            'provider': self.provider,
            'configured': self.configured,
            'enabled': True,
        }

    def send_document(self, recipient, pdf_bytes, filename, caption=''):
        if not self.configured:
            raise AssertionError("send_document must not run when unconfigured")
        self.counter += 1
        self.sent.append({
            'recipient': recipient,
            'pdf_bytes': pdf_bytes,
            'filename': filename,
            'caption': caption,
        })
        return {'message_id': f'fake-message-{self.counter}'}


class TestCycleDispatch(unittest.TestCase):

    def setUp(self):
        self._old_engine = os.environ.get('NMS_FLORA_PDF_ENGINE')
        os.environ['NMS_FLORA_PDF_ENGINE'] = 'builtin'
        self.tmpdir = tempfile.mkdtemp(prefix='nms_flora_dispatch_')
        self.db_path = os.path.join(self.tmpdir, 'dispatch.db')
        self.bills_dir = os.path.join(self.tmpdir, 'cycle_bills')
        self.db = DatabaseManager(self.db_path)
        self.sender = FakeSender(configured=True)
        self.manager = CycleDispatchManager(
            self.db, bills_dir=self.bills_dir, sender=self.sender
        )

        self.dealer_a = self.db.create_dealer(
            'Dealer Alpha', 'Hosur Market', '+91 99442 71913'
        )
        self.dealer_b = self.db.create_dealer(
            'Dealer Beta', 'Hosur Market', '9894233617'
        )
        self.flower = self.db.create_flower('Button White', 'kg', 120.0, print_code='W')

        self.tx_a = self.db.record_direct_transaction(
            party_type='DEALER', party_id=self.dealer_a,
            tx_date='2026-09-03', flower_id=self.flower,
            quantity_input='25', rate=100, dealer_serial_no=1,
        )['transaction_id']
        self.tx_b = self.db.record_direct_transaction(
            party_type='DEALER', party_id=self.dealer_b,
            tx_date='2026-09-04', flower_id=self.flower,
            quantity_input='35', rate=100, dealer_serial_no=2,
        )['transaction_id']

    def tearDown(self):
        try:
            with self.db.get_connection() as conn:
                conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        except Exception:
            pass
        shutil.rmtree(self.tmpdir, ignore_errors=True)
        if self._old_engine is None:
            os.environ.pop('NMS_FLORA_PDF_ENGINE', None)
        else:
            os.environ['NMS_FLORA_PDF_ENGINE'] = self._old_engine

    # --------------------------------------------------------------- cycle math
    def test_latest_completed_cycle_respects_boundaries_and_grace(self):
        tz = get_timezone()

        # 00:02 on the 16th: H1 ended, but the 5-minute grace is still running.
        still_grace = datetime(2026, 9, 16, 0, 2, tzinfo=tz)
        self.assertIsNone(latest_completed_cycle(now=still_grace, grace_minutes=5))

        after_grace = datetime(2026, 9, 16, 0, 6, tzinfo=tz)
        self.assertEqual(
            latest_completed_cycle(now=after_grace, grace_minutes=5)['cycle_key'],
            '2026-09-H1',
        )

        # 1st of a month: the previous month's second half is the latest.
        first_day = datetime(2026, 10, 1, 0, 10, tzinfo=tz)
        self.assertEqual(
            latest_completed_cycle(now=first_day, grace_minutes=5)['cycle_key'],
            '2026-09-H2',
        )

        # Mid-second-half: no new cycle has closed yet.
        mid_h2 = datetime(2026, 9, 20, 12, 0, tzinfo=tz)
        self.assertEqual(
            latest_completed_cycle(now=mid_h2, grace_minutes=5)['cycle_key'],
            '2026-09-H1',
        )

        info = parse_cycle_key('2026-02-H2')
        self.assertEqual(info['period_start'], '2026-02-16')
        self.assertEqual(info['period_end'], '2026-02-28')

    # ---------------------------------------------------------------- freezing
    def test_freeze_stores_payload_and_pdf_with_hashes(self):
        result = self.manager.freeze_cycle('2026-09-H1', dispatch=False)
        self.assertEqual(result['status'], 'COMPLETED')
        self.assertEqual(result['dealer_count'], 2)

        listing = self.manager.list_dispatches('2026-09-H1')
        self.assertEqual(len(listing['dispatches']), 2)

        for row in listing['dispatches']:
            self.assertTrue(os.path.isfile(row['pdf_path']))
            with open(row['pdf_path'], 'rb') as handle:
                data = handle.read()
            self.assertTrue(data.startswith(b'%PDF'))
            self.assertEqual(hashlib.sha256(data).hexdigest(), row['pdf_sha256'])
            self.assertEqual(len(data), row['pdf_bytes'])

            detailed = self.manager.get_dispatch(row['dispatch_id'])
            self.assertEqual(detailed['payload_sha256'], row['payload_sha256'])

        # The frozen payload is complete and uses the real committed values.
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT payload_json, dealer_name FROM cycle_dispatches "
                "WHERE cycle_key = '2026-09-H1' AND dealer_id = ?",
                (self.dealer_a,),
            )
            payload = json.loads(cursor.fetchone()['payload_json'])
        self.assertEqual(payload['dealer']['dealer_name'], 'Dealer Alpha')
        self.assertEqual(payload['totals']['gross'], 25.0)
        self.assertEqual(payload['totals']['less'], 2.0)
        self.assertEqual(payload['totals']['net'], 23.0)
        self.assertEqual(payload['totals']['amount'], 2300.0)
        self.assertEqual(payload['payload_sha256'], payload_digest(payload))

    def test_later_ledger_edits_never_change_an_issued_bill(self):
        self.manager.freeze_cycle('2026-09-H1', dispatch=False)
        before = {
            r['dealer_id']: r
            for r in self.manager.list_dispatches('2026-09-H1')['dispatches']
        }

        # Correct the live ledger after the bill was issued.
        self.db.update_transaction_entry(
            self.tx_a, quantity='40', rate=150,
            operator='OWNER', reason='Late correction test',
        )

        # Re-running the freeze must not rewrite the issued bill.
        self.manager.freeze_cycle('2026-09-H1', dispatch=False)
        after = {
            r['dealer_id']: r
            for r in self.manager.list_dispatches('2026-09-H1')['dispatches']
        }

        self.assertEqual(
            before[self.dealer_a]['payload_sha256'],
            after[self.dealer_a]['payload_sha256'],
        )
        self.assertEqual(
            before[self.dealer_a]['pdf_sha256'],
            after[self.dealer_a]['pdf_sha256'],
        )
        with open(after[self.dealer_a]['pdf_path'], 'rb') as handle:
            self.assertEqual(
                hashlib.sha256(handle.read()).hexdigest(),
                before[self.dealer_a]['pdf_sha256'],
            )

        # The correction *is* preserved in the permanent revision history.
        revisions = self.db.get_transaction_revisions(self.tx_a)
        self.assertTrue(any(
            (r.get('action') or '').upper() in ('UPDATE', 'EDIT', 'CORRECTION')
            for r in revisions
        ))

    # --------------------------------------------------------------- dispatching
    def test_dispatch_sends_each_bill_once(self):
        self.manager.freeze_cycle('2026-09-H1', dispatch=False)
        result = self.manager.dispatch_pending('2026-09-H1')
        self.assertEqual(result['sent'], 2)
        self.assertEqual(result['failed'], 0)
        self.assertEqual(len(self.sender.sent), 2)

        rows = self.manager.list_dispatches('2026-09-H1')['dispatches']
        self.assertTrue(all(r['status'] == STATUS_SENT for r in rows))
        self.assertTrue(all(r['sent_at'] for r in rows))
        self.assertTrue(all(r['provider_message_id'] for r in rows))
        self.assertTrue(all(r['recipient'].startswith('91') for r in rows))
        self.assertTrue(all(r['pdf_bytes'] > 0 for r in rows))

        # A second pass must not send anything again.
        again = self.manager.dispatch_pending('2026-09-H1')
        self.assertEqual(again['sent'], 0)
        self.assertEqual(len(self.sender.sent), 2)

    def test_claim_is_atomic_so_a_bill_cannot_be_sent_twice(self):
        self.manager.freeze_cycle('2026-09-H1', dispatch=False)
        target = self.manager.list_dispatches('2026-09-H1')['dispatches'][0]
        self.assertTrue(self.manager._claim(target['dispatch_id']))
        self.assertFalse(self.manager._claim(target['dispatch_id']))

    def test_unconfigured_whatsapp_keeps_pdf_for_retry(self):
        sender = FakeSender(configured=False)
        manager = CycleDispatchManager(
            self.db, bills_dir=self.bills_dir, sender=sender
        )
        manager.freeze_cycle('2026-09-H1', dispatch=True)

        rows = manager.list_dispatches('2026-09-H1')['dispatches']
        self.assertTrue(all(r['status'] == STATUS_PENDING_CONFIG for r in rows))
        for row in rows:
            self.assertTrue(os.path.isfile(row['pdf_path']))

        # Credentials are configured later; retry sends the stored PDFs.
        sender.configured = True
        manager.dispatch_pending('2026-09-H1')
        rows = manager.list_dispatches('2026-09-H1')['dispatches']
        self.assertTrue(all(r['status'] == STATUS_SENT for r in rows))
        self.assertEqual(len(sender.sent), 2)

    def test_missing_phone_is_recorded_not_lost(self):
        self.db.update_dealer_phone(self.dealer_a, '')
        self.manager.freeze_cycle('2026-09-H1', dispatch=True)

        rows = {
            r['dealer_id']: r
            for r in self.manager.list_dispatches('2026-09-H1')['dispatches']
        }
        self.assertEqual(rows[self.dealer_a]['status'], STATUS_MISSING_PHONE)
        self.assertIn('missing', (rows[self.dealer_a]['last_error'] or '').lower())
        self.assertTrue(os.path.isfile(rows[self.dealer_a]['pdf_path']))
        self.assertEqual(rows[self.dealer_b]['status'], STATUS_SENT)

    def test_tampered_pdf_is_never_sent(self):
        self.manager.freeze_cycle('2026-09-H1', dispatch=False)
        target = self.manager.list_dispatches('2026-09-H1')['dispatches'][0]
        with open(target['pdf_path'], 'ab') as handle:
            handle.write(b'\nTAMPERED')

        result = self.manager.dispatch_pending(
            dispatch_ids=[target['dispatch_id']], force=True
        )
        self.assertEqual(result['sent'], 0)
        self.assertEqual(result['failed'], 1)
        self.assertEqual(len(self.sender.sent), 0)

        row = self.manager.get_dispatch(target['dispatch_id'])
        self.assertEqual(row['status'], STATUS_FAILED)
        self.assertIn('integrity', (row['last_error'] or '').lower())

    def test_retry_single_dispatch_requeues_and_sends(self):
        self.manager.freeze_cycle('2026-09-H1', dispatch=False)
        target = self.manager.list_dispatches('2026-09-H1')['dispatches'][0]
        # Simulate a transport failure recorded by an earlier attempt.
        self.manager._mark(
            target['dispatch_id'], STATUS_FAILED, 'Temporary network error'
        )
        result = self.manager.retry_dispatch(target['dispatch_id'])
        self.assertEqual(result['sent'], 1)
        row = self.manager.get_dispatch(target['dispatch_id'])
        self.assertEqual(row['status'], STATUS_SENT)
        self.assertIsNone(row['last_error'])

    # ----------------------------------------------------------------- API wiring
    def _call_handler(self, method, path, body=None):
        handler = NMSFloraHandler.__new__(NMSFloraHandler)
        handler.server = DummyServer(self.db, self.manager)
        handler.client_address = ('127.0.0.1', 12345)
        handler.command = method
        handler.db = self.db
        handler.archive = None
        handler.approvals = None
        handler.dispatch = self.manager
        handler.path = path
        handler.headers = {
            'Content-Length': str(len(json.dumps(body))) if body else '0'
        }
        statuses = []
        headers = {}
        output = BytesIO()

        handler.send_response = lambda status, message=None: statuses.append(status)
        handler.send_header = lambda key, value: headers.__setitem__(key, value)
        handler.end_headers = lambda: None
        handler.wfile = output
        handler.rfile = BytesIO(json.dumps(body).encode('utf-8')) if body else BytesIO(b'')

        getattr(handler, f'do_{method}')()
        raw = output.getvalue()
        try:
            decoded = json.loads(raw.decode('utf-8')) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            decoded = raw
        return statuses[0] if statuses else 200, decoded, headers

    def test_api_endpoints_freeze_list_download_and_retry(self):
        status, body, _ = self._call_handler('GET', '/api/cycle/status')
        self.assertEqual(status, 200)
        self.assertTrue(body['whatsapp']['configured'])
        self.assertIn('latest_completed_cycle', body)

        status, body, _ = self._call_handler(
            'POST', '/api/dealers/update',
            {'dealer_id': self.dealer_b, 'phone': '+91 90000 00002'},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body['dealer']['phone'], '+91 90000 00002')

        status, body, _ = self._call_handler(
            'POST', '/api/cycle/dispatch',
            {'cycle_key': '2026-09-H1', 'send': True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body['result']['status'], 'COMPLETED')
        self.assertEqual(body['result']['status_counts'].get(STATUS_SENT), 2)

        status, listing, _ = self._call_handler(
            'GET', '/api/cycle/dispatches?cycle_key=2026-09-H1'
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(listing['dispatches']), 2)
        target = listing['dispatches'][0]

        status, detail, _ = self._call_handler(
            'GET', f"/api/cycle/dispatch/{target['dispatch_id']}"
        )
        self.assertEqual(status, 200)
        self.assertEqual(detail['dispatch_id'], target['dispatch_id'])

        status, pdf, headers = self._call_handler(
            'GET', f"/api/cycle/dispatch/{target['dispatch_id']}/pdf"
        )
        self.assertEqual(status, 200)
        self.assertTrue(pdf.startswith(b'%PDF'))
        self.assertEqual(headers.get('Content-Type'), 'application/pdf')

        status, body, _ = self._call_handler(
            'POST', '/api/cycle/retry',
            {'dispatch_id': target['dispatch_id']},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body['result']['sent'], 0)  # already sent, never duplicated

    def test_api_enter_mobile_workflow_and_batch_send(self):
        """Entering mobile number starts immediate dispatch; send-all batches ready dealers."""
        dealer_c = self.db.create_dealer('Dealer Gamma', 'Hosur Market', '')
        self.db.record_direct_transaction(
            party_type='DEALER', party_id=dealer_c,
            tx_date='2026-09-05', flower_id=self.flower,
            quantity_input='40', rate=120, dealer_serial_no=3,
        )

        # Freeze cycle without sending
        status, freeze_data, _ = self._call_handler(
            'POST', '/api/cycle/dispatch',
            {'cycle_key': '2026-09-H1', 'send': False},
        )
        self.assertEqual(status, 200)

        # Query dispatches: Gamma should be MISSING_PHONE
        status, listing, _ = self._call_handler(
            'GET', '/api/cycle/dispatches?cycle_key=2026-09-H1'
        )
        self.assertEqual(status, 200)
        gamma_row = next(r for r in listing['dispatches'] if r['dealer_id'] == dealer_c)
        self.assertEqual(gamma_row['status'], STATUS_MISSING_PHONE)
        # Verify payload and totals are included
        self.assertIsNotNone(gamma_row.get('payload'))
        self.assertEqual(gamma_row['payload']['totals']['gross'], 40.0)

        # Entering mobile number with send: True triggers instant dispatch!
        status, update_res, _ = self._call_handler(
            'POST', '/api/dealers/update',
            {
                'dealer_id': dealer_c,
                'phone': '9840123456',
                'send': True,
                'cycle_key': '2026-09-H1',
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(update_res['success'])
        self.assertEqual(update_res['dealer']['phone'], '9840123456')
        self.assertIsNotNone(update_res.get('dispatch'))
        self.assertEqual(update_res['dispatch']['sent'], 1)

        # Gamma is now SENT
        status, listing2, _ = self._call_handler(
            'GET', '/api/cycle/dispatches?cycle_key=2026-09-H1'
        )
        gamma_row2 = next(r for r in listing2['dispatches'] if r['dealer_id'] == dealer_c)
        self.assertEqual(gamma_row2['status'], STATUS_SENT)
        self.assertEqual(gamma_row2['recipient'], '919840123456')

        # Batch send-all dispatches all remaining ready bills
        status, send_all_res, _ = self._call_handler(
            'POST', '/api/cycle/send-all',
            {'cycle_key': '2026-09-H1'},
        )
        self.assertEqual(status, 200)
        self.assertTrue(send_all_res['success'])
        self.assertIn('dispatches', send_all_res)

    # ---------------------------------------------------------------- scheduler
    def test_auto_dispatch_freezes_latest_completed_cycle_only(self):
        now = datetime(2026, 9, 16, 0, 10, tzinfo=get_timezone())
        result = self.manager.auto_dispatch_due(now=now)
        self.assertTrue(result['auto'])
        self.assertEqual(result['cycle_key'], '2026-09-H1')
        self.assertEqual(result['dealer_count'], 2)
        self.assertEqual(len(self.sender.sent), 2)

        # Older cycles are not auto-dispatched afterwards.
        listing = self.manager.list_dispatches()
        self.assertEqual(listing['run']['cycle_key'], '2026-09-H1')

    def test_status_reports_config_and_latest_cycle(self):
        status = self.manager.status()
        self.assertTrue(status['whatsapp']['configured'])
        self.assertIn('current_cycle', status)
        self.assertIn('latest_completed_cycle', status)
        self.assertEqual(status['timezone'], 'Asia/Kolkata')


if __name__ == '__main__':
    unittest.main(verbosity=2)
