"""
Test Suite for 15-Day Cycle CSV Snapshot & Archive Engine
Validates:
- Generation of Master, Customer, and Dealer CSV files for a 15-day cycle
- Cryptographic SHA-256 hash calculation and verification
- Immutable versioning (_v001, _v002)
- Detection of file tampering via hash mismatch
"""

import unittest
import os
import sys
import shutil
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../src')))

from storage.database import DatabaseManager
from storage.archive import ArchiveManager


class TestCSVArchive(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="nms_flora_archive_")
        self.test_db = os.path.join(self.tmpdir, "test_archive.db")
        self.test_archive = os.path.join(self.tmpdir, "test_archive_dir")

        self.db = DatabaseManager(self.test_db)
        self.archive = ArchiveManager(self.db, archive_dir=self.test_archive)

        # Seed test data
        self.cid = self.db.create_customer("Customer 1", "Hosur")
        self.did = self.db.create_dealer("Dealer 1", "Hosur Market")
        self.fid = self.db.create_flower("Small Rose")

        # Record entries in 1st half of Oct 2026
        self.db.record_direct_transaction("CUSTOMER", self.cid, "2026-10-05", self.fid, "50", 120)
        self.db.record_direct_transaction("DEALER", self.did, "2026-10-10", self.fid, "20", 125)

    def tearDown(self):
        if getattr(self, 'db', None) is not None:
            try:
                with self.db.get_connection() as conn:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                pass
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_export_cycle_tri_format_generation(self):
        """Test generation of Master, Customer, and Dealer CSV files with valid SHA-256."""
        res = self.archive.export_cycle("2026-10-05")
        self.assertEqual(res['cycle_id'], "2026-10-H1")
        self.assertEqual(res['version'], 1)

        exports = res['exports']
        self.assertIn('MASTER', exports)
        self.assertIn('CUSTOMER', exports)
        self.assertIn('DEALER', exports)

        # Master must have both transactions (2 rows)
        self.assertEqual(exports['MASTER']['row_count'], 2)
        # Customer must have 1 row
        self.assertEqual(exports['CUSTOMER']['row_count'], 1)
        # Dealer must have 1 row
        self.assertEqual(exports['DEALER']['row_count'], 1)

        # Verify physical files exist and hashes match
        for exp_type, data in exports.items():
            self.assertTrue(os.path.exists(data['file_path']))
            self.assertTrue(self.archive.verify_file_integrity(data['export_id']))

    def test_immutable_versioning(self):
        """Test that subsequent exports generate v002 and do not overwrite v001."""
        res1 = self.archive.export_cycle("2026-10-05")
        self.assertEqual(res1['version'], 1)
        v1_master_file = res1['exports']['MASTER']['file_name']
        self.assertIn("v001", v1_master_file)

        # Re-export cycle (generates version 2)
        res2 = self.archive.export_cycle("2026-10-05")
        self.assertEqual(res2['version'], 2)
        v2_master_file = res2['exports']['MASTER']['file_name']
        self.assertIn("v002", v2_master_file)

        # Both v001 and v002 physical files must exist simultaneously!
        v1_path = os.path.join(self.test_archive, v1_master_file)
        v2_path = os.path.join(self.test_archive, v2_master_file)
        self.assertTrue(os.path.exists(v1_path))
        self.assertTrue(os.path.exists(v2_path))

    def test_tamper_detection_via_sha256(self):
        """Test that modifying a file triggers an integrity verification failure."""
        res = self.archive.export_cycle("2026-10-05")
        exp_id = res['exports']['MASTER']['export_id']
        file_path = res['exports']['MASTER']['file_path']

        # Initially valid
        self.assertTrue(self.archive.verify_file_integrity(exp_id))

        # Tamper with file
        with open(file_path, 'a') as f:
            f.write("TAMPERED_LINE,9999\n")

        # Verification must now fail!
        self.assertFalse(self.archive.verify_file_integrity(exp_id))


if __name__ == '__main__':
    unittest.main()
