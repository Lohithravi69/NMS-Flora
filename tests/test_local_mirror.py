"""
Test Suite for the Portable Local Mirror & Business Clock
Validates the dual-storage guarantee and the server-authoritative time:

- The append-only journal grows with every committed write and never rewrites
  earlier lines.
- The portable SQLite snapshot is a valid, openable database containing the
  same committed ledger rows.
- A journal belonging to a different database is preserved (archived) rather
  than mixed into the new database's journal.
- The business clock is Asia/Kolkata (+05:30) and independent of the device.
"""

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

src_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '../src'))
if src_path not in sys.path:
    sys.path.insert(0, src_path)

try:
    from storage.database import DatabaseManager
    from core.clock import now, now_iso, today_str, timezone_name
except ImportError:  # pragma: no cover - package-style imports
    from src.storage.database import DatabaseManager
    from src.core.clock import now, now_iso, today_str, timezone_name


def _journal_lines(path):
    with open(path, 'r', encoding='utf-8') as f:
        return [line for line in f if line.strip()]


class TestLocalMirror(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="nms_flora_mirror_")
        self.mirror_dir = os.path.join(self.tmpdir, "local_data")
        self.db_path = os.path.join(self.tmpdir, "ledger.db")
        self.db = DatabaseManager(self.db_path, local_dir=self.mirror_dir)

    def tearDown(self):
        for obj in (getattr(self, 'db', None), getattr(self, 'db2', None)):
            if obj is None:
                continue
            try:
                with obj.get_connection() as conn:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                pass
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_journal_is_append_only_and_grows_with_commits(self):
        self.db.create_customer("Mirror Customer", "Hosur")
        first = _journal_lines(self.db.mirror.journal_path)
        self.assertGreaterEqual(len(first), 1)
        first_snapshot = ''.join(first)

        dealer = self.db.create_dealer("Mirror Dealer", "Hosur Market")
        fid = self.db.create_flower("Mirror Rose")
        self.db.record_direct_transaction(
            party_type="DEALER",
            party_id=dealer,
            tx_date="2026-11-11",
            flower_id=fid,
            quantity_input="43",
            rate=120.0,
        )

        second = _journal_lines(self.db.mirror.journal_path)
        self.assertGreater(len(second), len(first))
        # Earlier lines are byte-for-byte untouched: the journal only appends.
        self.assertEqual(''.join(second[:len(first)]), first_snapshot)

        # Every line is a complete JSON record with a hash.
        for line in second:
            rec = json.loads(line)
            self.assertEqual(rec['journal_version'], 1)
            self.assertTrue(rec['event_id'])
            self.assertTrue(rec['record_hash'])

    def test_snapshot_is_a_valid_portable_database(self):
        did = self.db.create_dealer("Snapshot Dealer")
        fid = self.db.create_flower("Snapshot Flower")
        tx = self.db.record_direct_transaction(
            party_type="DEALER",
            party_id=did,
            tx_date="2026-11-11",
            flower_id=fid,
            quantity_input="25",
            rate=100.0,
        )

        mirror = self.db.mirror
        self.assertTrue(os.path.exists(mirror.snapshot_path))
        self.assertGreater(mirror.status()['snapshot_size_bytes'], 0)

        # The portable copy opens as a normal SQLite database and holds the row.
        conn = sqlite3.connect(mirror.snapshot_path)
        try:
            row = conn.execute(
                "SELECT transaction_id FROM transactions WHERE transaction_id = ?",
                (tx['transaction_id'],),
            ).fetchone()
            self.assertIsNotNone(row)
            dealer_count = conn.execute(
                "SELECT COUNT(*) FROM dealers WHERE dealer_id = ?", (did,)
            ).fetchone()[0]
            self.assertEqual(dealer_count, 1)
        finally:
            conn.close()

        # One rolling snapshot per business day exists too.
        daily = os.path.join(mirror.snapshots_dir, f"nms_flora_{today_str()}.db")
        self.assertTrue(os.path.exists(daily))

    def test_new_database_never_mixes_old_journal(self):
        self.db.create_customer("Old Database Customer")
        old_lines = _journal_lines(self.db.mirror.journal_path)
        self.assertGreaterEqual(len(old_lines), 1)

        # A different physical database opening the same mirror folder must
        # archive (never delete or reuse) the previous journal.
        self.db2 = DatabaseManager(
            os.path.join(self.tmpdir, "second_ledger.db"),
            local_dir=self.mirror_dir,
        )
        self.db2.create_customer("New Database Customer")

        archived = [
            name for name in os.listdir(self.mirror_dir)
            if name.startswith("journal.jsonl.previous-")
        ]
        self.assertEqual(len(archived), 1)
        with open(os.path.join(self.mirror_dir, archived[0]), 'r', encoding='utf-8') as f:
            self.assertEqual(len([l for l in f if l.strip()]), len(old_lines))

        new_lines = _journal_lines(self.db.mirror.journal_path)
        self.assertTrue(any("New Database Customer" in line for line in new_lines))
        self.assertFalse(any("Old Database Customer" in line for line in new_lines))

    def test_force_snapshot_refreshes_immediately(self):
        self.db.create_customer("Force Snapshot Customer")
        before = self.db.mirror.status()['snapshot_updated_at']
        status = self.db.mirror.force_snapshot()
        self.assertTrue(status['dual_storage'])
        self.assertGreaterEqual(status['snapshot_updated_at'], before)

    def test_crash_between_journal_and_state_does_not_duplicate(self):
        """A crash after fsyncing the journal must not replay the same events."""
        self.db.create_customer("Crash Recovery Customer")
        lines_before = _journal_lines(self.db.mirror.journal_path)
        self.assertGreaterEqual(len(lines_before), 1)

        # Simulate a crash after the journal write but before the cursor write.
        with open(self.db.mirror.state_path, 'r', encoding='utf-8') as f:
            state = json.load(f)
        state['last_audit_rowid'] = 0
        state['journal_entries'] = 0
        with open(self.db.mirror.state_path, 'w', encoding='utf-8') as f:
            json.dump(state, f)

        self.db2 = DatabaseManager(self.db_path, local_dir=self.mirror_dir)
        lines_after = _journal_lines(self.db.mirror.journal_path)
        self.assertEqual(len(lines_after), len(lines_before))
        self.assertEqual(self.db2.mirror.status()['journal_entries'], len(lines_before))

    def test_business_clock_is_asia_kolkata(self):
        self.assertEqual(timezone_name(), 'Asia/Kolkata')
        current = now()
        self.assertEqual(current.utcoffset().total_seconds(), 5 * 3600 + 30 * 60)
        self.assertIn('+05:30', now_iso())
        self.assertRegex(today_str(), r'^\d{4}-\d{2}-\d{2}$')


if __name__ == '__main__':
    unittest.main()
