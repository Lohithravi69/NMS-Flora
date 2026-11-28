"""
NMS Flora - Phase D Tests: Daily Owner Notifications (Server, Android & PWA)
Covers:
10. Server scheduler: if IST 10:00 passes and daily batch != SAVED, send owner
    WhatsApp template 'daily_entry_reminder'; again at 20:00 if still unsaved;
    skipped once SAVED or AUTHENTICATED, and idempotent per slot/date.
11. Android MainActivity + DailyReminderReceiver + AndroidManifest checks
    (setExactAndAllowWhileIdle, #tab-daily, POST_NOTIFICATIONS, "NMS Flora Daily").
12. PWA install-state banner explaining iOS Web Push limitation.
"""

import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / 'src'))

from core.clock import get_timezone
from core.daily_reminder import DailyReminderManager
from storage.database import DatabaseManager


class _StubTemplateSender:
    configured = True
    provider = 'stub_whatsapp'

    def __init__(self):
        self.templates = []

    def send_template(self, recipient, template_name, language_code='en', components=None):
        self.templates.append({
            'recipient': recipient,
            'template_name': template_name,
            'language_code': language_code,
            'components': components,
        })
        return {'message_id': f'wamid.rem.{len(self.templates)}'}


class TestDailyNotifications(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="nms_flora_phase_d_")
        self.db_path = os.path.join(self.tmpdir, "ledger.db")
        self.db = DatabaseManager(self.db_path, local_dir=os.path.join(self.tmpdir, "local_data"))
        self.sender = _StubTemplateSender()
        self.mgr = DailyReminderManager(self.db, sender=self.sender, owner_phone="9944271913")

    def tearDown(self):
        try:
            with self.db.get_connection() as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception:
            pass
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_10am_and_8pm_ist_daily_entry_reminder_lifecycle(self):
        tz = get_timezone()

        # Before 10:00 IST -> no reminder
        res_9am = self.mgr.check_and_send(now=datetime(2026, 11, 28, 9, 45, tzinfo=tz))
        self.assertEqual(res_9am['sent'], [])
        self.assertEqual(len(self.sender.templates), 0)

        # At 10:05 IST, batch is DRAFT -> sends 'daily_entry_reminder' once
        res_10am = self.mgr.check_and_send(now=datetime(2026, 11, 28, 10, 5, tzinfo=tz))
        self.assertEqual(len(res_10am['sent']), 1)
        self.assertEqual(res_10am['sent'][0]['slot'], '10:00')
        self.assertEqual(res_10am['sent'][0]['status'], 'SENT')
        self.assertEqual(self.sender.templates[0]['template_name'], 'daily_entry_reminder')
        self.assertEqual(self.sender.templates[0]['recipient'], '919944271913')

        # Re-checking at 11:00 IST does NOT duplicate 10:00 reminder
        res_11am = self.mgr.check_and_send(now=datetime(2026, 11, 28, 11, 0, tzinfo=tz))
        self.assertEqual(res_11am['sent'], [])
        self.assertEqual(len(self.sender.templates), 1)

        # At 20:05 IST, still DRAFT -> sends 'daily_entry_reminder' again for 20:00
        res_8pm = self.mgr.check_and_send(now=datetime(2026, 11, 28, 20, 5, tzinfo=tz))
        self.assertEqual(len(res_8pm['sent']), 1)
        self.assertEqual(res_8pm['sent'][0]['slot'], '20:00')
        self.assertEqual(len(self.sender.templates), 2)

        # Next day: if batch is SAVED before 10:00 IST, no reminders sent
        self.db.save_daily_batch("2026-11-29", operator="LOHITH")
        res_next_10 = self.mgr.check_and_send(now=datetime(2026, 11, 29, 10, 15, tzinfo=tz))
        self.assertEqual(res_next_10['sent'], [])
        self.assertEqual(res_next_10['batch_status'], 'SAVED')
        self.assertEqual(len(self.sender.templates), 2)

    def test_android_alarm_notification_and_pwa_ios_banner_artifacts(self):
        manifest_xml = (ROOT_DIR / "android" / "app" / "src" / "main" / "AndroidManifest.xml").read_text(encoding='utf-8')
        self.assertIn("android.permission.POST_NOTIFICATIONS", manifest_xml)
        self.assertIn("android.permission.SCHEDULE_EXACT_ALARM", manifest_xml)
        self.assertIn("DailyReminderReceiver", manifest_xml)

        receiver_java = (
            ROOT_DIR / "android" / "app" / "src" / "main" / "java" / "com" / "nmsflora" / "mandi" / "DailyReminderReceiver.java"
        ).read_text(encoding='utf-8')
        self.assertIn("setExactAndAllowWhileIdle", receiver_java)
        self.assertIn("NMS Flora Daily", receiver_java)
        self.assertIn("#tab-daily", receiver_java)

        main_java = (
            ROOT_DIR / "android" / "app" / "src" / "main" / "java" / "com" / "nmsflora" / "mandi" / "MainActivity.java"
        ).read_text(encoding='utf-8')
        self.assertIn("POST_NOTIFICATIONS", main_java)
        self.assertIn("scheduleDailyExactAlarm", main_java)

        index_html = (ROOT_DIR / "src" / "web" / "static" / "index.html").read_text(encoding='utf-8')
        self.assertIn("pwa-install-push-banner", index_html)
        self.assertIn("iOS Safari", index_html)
        self.assertIn("hash === '#tab-daily'", index_html)


if __name__ == '__main__':
    unittest.main()
