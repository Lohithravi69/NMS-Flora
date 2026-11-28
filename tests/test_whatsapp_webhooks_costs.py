"""
NMS Flora - Phase C Tests: WhatsApp Utility Template, Media Cache, Webhooks & Costs
Covers:
7. UTILITY template 'bill_cycle_statement' carrying dealer name, cycle label
   ("Nov H1"), net amount, and frozen PDF uploaded via POST /media with media_id
   caching per PDF sha256.
8. Meta delivery webhooks (sent/delivered/read/failed) updating
   cycle_dispatches.status + error_code; automatic retry x3 with backoff then
   FAILED_MANUAL + WhatsApp alert to owner.
9. Per-message category + estimated cost logged to messaging_costs table and
   aggregated monthly.
"""

import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

src_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '../src'))
if src_path not in sys.path:
    sys.path.insert(0, src_path)

from core.cycle_dispatch import (
    CycleDispatchManager,
    STATUS_DELIVERED,
    STATUS_FAILED,
    STATUS_FAILED_MANUAL,
    STATUS_READ,
    STATUS_SENT,
)
from core.whatsapp import WhatsAppCloudSender, WhatsAppError, format_cycle_label
from storage.database import DatabaseManager


class _MockTransport:
    def __init__(self, fail_messages=False):
        self.media_calls = []
        self.json_calls = []
        self.fail_messages = fail_messages
        self.counter = 0

    def post_multipart(self, url, headers, fields, file_field, file_name, file_bytes):
        self.media_calls.append({'url': url, 'file_name': file_name, 'size': len(file_bytes)})
        return {'id': f'media-{len(self.media_calls)}'}

    def post_json(self, url, headers, payload):
        self.json_calls.append({'url': url, 'payload': payload})
        if self.fail_messages and payload.get('type') == 'template':
            raise WhatsAppError("Meta rate limit")
        self.counter += 1
        return {'messages': [{'id': f'wamid.msg.{self.counter}'}]}


class TestWhatsAppTemplatesWebhooksCosts(unittest.TestCase):

    def setUp(self):
        self._old_env = {
            k: os.environ.get(k)
            for k in (
                'NMS_FLORA_PDF_ENGINE',
                'NMS_FLORA_WHATSAPP_TOKEN',
                'NMS_FLORA_WHATSAPP_PHONE_ID',
                'NMS_FLORA_OWNER_PHONE',
                'NMS_FLORA_DISPATCH_MAX_ATTEMPTS',
            )
        }
        os.environ['NMS_FLORA_PDF_ENGINE'] = 'builtin'
        os.environ['NMS_FLORA_WHATSAPP_TOKEN'] = 'test_token_123'
        os.environ['NMS_FLORA_WHATSAPP_PHONE_ID'] = '999888777'
        os.environ['NMS_FLORA_OWNER_PHONE'] = '9944271913'
        os.environ['NMS_FLORA_DISPATCH_MAX_ATTEMPTS'] = '3'

        self.tmpdir = tempfile.mkdtemp(prefix="nms_flora_phase_c_")
        self.db_path = os.path.join(self.tmpdir, "ledger.db")
        self.bills_dir = os.path.join(self.tmpdir, "cycle_bills")
        self.db = DatabaseManager(self.db_path, local_dir=os.path.join(self.tmpdir, "local_data"))
        self.did = self.db.create_dealer("Vinod Flowers", "Hosur", "9894233617")
        self.fid = self.db.create_flower("Button White", "kg", 100.0, print_code="W")
        self.db.record_direct_transaction(
            party_type="DEALER", party_id=self.did, tx_date="2026-11-05",
            flower_id=self.fid, quantity_input="35", rate=120.0,
        )

    def tearDown(self):
        try:
            with self.db.get_connection() as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception:
            pass
        shutil.rmtree(self.tmpdir, ignore_errors=True)
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_utility_template_media_upload_and_sha256_cache(self):
        self.assertEqual(format_cycle_label("2026-11-H1"), "Nov H1")
        transport = _MockTransport()
        sender = WhatsAppCloudSender(transport=transport)
        mgr = CycleDispatchManager(self.db, bills_dir=self.bills_dir, sender=sender)

        mgr.freeze_cycle("2026-11-H1", dispatch=True)
        self.assertEqual(len(transport.media_calls), 1)
        self.assertEqual(len(transport.json_calls), 1)

        sent_payload = transport.json_calls[0]['payload']
        self.assertEqual(sent_payload['type'], 'template')
        self.assertEqual(sent_payload['template']['name'], 'bill_cycle_statement')
        header_doc = sent_payload['template']['components'][0]['parameters'][0]['document']
        self.assertEqual(header_doc['id'], 'media-1')
        body_params = [p['text'] for p in sent_payload['template']['components'][1]['parameters']]
        self.assertEqual(body_params[0], 'Vinod Flowers')
        self.assertEqual(body_params[1], 'Nov H1')
        # 35kg -> 3kg less -> 32kg * 120 = 3840.00
        self.assertIn('3,840.00', body_params[2])

        # Re-sending another dispatch with same PDF sha256 reuses cached media_id (no 2nd POST /media)
        row = mgr.list_dispatches("2026-11-H1")['dispatches'][0]
        self.assertEqual(row['media_id'], 'media-1')
        with self.db.get_connection() as conn:
            conn.execute(
                "UPDATE cycle_dispatches SET status = 'QUEUED' WHERE dispatch_id = ?",
                (row['dispatch_id'],),
            )
        mgr.dispatch_pending("2026-11-H1", force=True)
        self.assertEqual(len(transport.media_calls), 1)
        self.assertEqual(len(transport.json_calls), 2)

    def test_webhook_status_transitions_and_messaging_costs(self):
        transport = _MockTransport()
        sender = WhatsAppCloudSender(transport=transport)
        mgr = CycleDispatchManager(self.db, bills_dir=self.bills_dir, sender=sender)
        mgr.freeze_cycle("2026-11-H1", dispatch=True)

        row = mgr.list_dispatches("2026-11-H1")['dispatches'][0]
        msg_id = row['provider_message_id']

        # Delivered webhook with Meta pricing metadata
        wh_delivered = {
            'entry': [{'changes': [{'value': {'statuses': [{
                'id': msg_id,
                'status': 'delivered',
                'recipient_id': '919894233617',
                'pricing': {'billable': True, 'pricing_model': 'PMP', 'category': 'utility'},
            }]}}]}]
        }
        res1 = mgr.ingest_whatsapp_webhook(wh_delivered)
        self.assertEqual(res1['updated'], 1)
        self.assertEqual(res1['costs_logged'], 1)
        self.assertEqual(mgr.get_dispatch(row['dispatch_id'])['status'], STATUS_DELIVERED)

        # Read webhook
        wh_read = {
            'entry': [{'changes': [{'value': {'statuses': [{
                'id': msg_id,
                'status': 'read',
                'recipient_id': '919894233617',
            }]}}]}]
        }
        mgr.ingest_whatsapp_webhook(wh_read)
        self.assertEqual(mgr.get_dispatch(row['dispatch_id'])['status'], STATUS_READ)

        # Monthly cost summary
        costs = mgr.get_monthly_messaging_costs()
        self.assertEqual(costs['total_messages'], 1)
        self.assertGreater(costs['total_cost'], 0)
        self.assertEqual(costs['by_category'][0]['category'], 'utility')

    def test_retry_x3_marks_failed_manual_and_notifies_owner(self):
        transport = _MockTransport(fail_messages=True)
        sender = WhatsAppCloudSender(transport=transport)
        mgr = CycleDispatchManager(self.db, bills_dir=self.bills_dir, sender=sender)
        mgr.freeze_cycle("2026-11-H1", dispatch=False)
        row = mgr.list_dispatches("2026-11-H1")['dispatches'][0]
        did = row['dispatch_id']

        # Attempt 1 & 2 -> FAILED with backoff
        mgr.dispatch_pending(dispatch_ids=[did], force=True)
        self.assertEqual(mgr.get_dispatch(did)['status'], STATUS_FAILED)
        mgr.dispatch_pending(dispatch_ids=[did], force=True)
        self.assertEqual(mgr.get_dispatch(did)['status'], STATUS_FAILED)

        # Attempt 3 (max_attempts=3) -> FAILED_MANUAL + owner WhatsApp text alert
        mgr.dispatch_pending(dispatch_ids=[did], force=True)
        final_row = mgr.get_dispatch(did)
        self.assertEqual(final_row['status'], STATUS_FAILED_MANUAL)
        text_alerts = [c['payload'] for c in transport.json_calls if c['payload'].get('type') == 'text']
        self.assertEqual(len(text_alerts), 1)
        self.assertEqual(text_alerts[0]['to'], '919944271913')
        self.assertIn('FAILED_MANUAL', text_alerts[0]['text']['body'])

    def test_webhook_failure_transition_records_error_code(self):
        transport = _MockTransport()
        sender = WhatsAppCloudSender(transport=transport)
        mgr = CycleDispatchManager(self.db, bills_dir=self.bills_dir, sender=sender)
        mgr.freeze_cycle("2026-11-H1", dispatch=True)
        row = mgr.list_dispatches("2026-11-H1")['dispatches'][0]
        msg_id = row['provider_message_id']

        wh_fail = {
            'entry': [{'changes': [{'value': {'statuses': [{
                'id': msg_id,
                'status': 'failed',
                'errors': [{'code': 131026, 'title': 'Message undeliverable'}],
            }]}}]}]
        }
        mgr.ingest_whatsapp_webhook(wh_fail)
        updated = mgr.get_dispatch(row['dispatch_id'])
        self.assertEqual(updated['status'], STATUS_FAILED)
        self.assertEqual(updated['error_code'], '131026')


if __name__ == '__main__':
    unittest.main()
