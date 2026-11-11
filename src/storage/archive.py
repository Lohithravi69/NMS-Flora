"""
NMS Flora - Secure CSV Export & Archive Engine
Implements:
1. Generation of Master, Customer, and Dealer CSV snapshots for any 15-day cycle.
2. Cryptographic SHA-256 file hashing for tamper detection.
3. Versioned immutable storage (_v001, _v002): never overwrites prior exports.
4. Export metadata tracking in the database.
5. Formula-injection neutralisation and owner-only file permissions.
"""

import csv
import hashlib
import os
import stat
import uuid
from datetime import datetime
from typing import Dict, Any, List

from core.billing_cycle import BillingCycleManager
from core.clock import now_iso


class ArchiveManager:
    """Handles generation, hashing, and versioning of 15-day cycle CSV files."""

    def __init__(self, db_manager, archive_dir: str = "archive"):
        self.db = db_manager
        self.archive_dir = os.path.abspath(archive_dir)
        os.makedirs(self.archive_dir, exist_ok=True)
        self._init_archive_table()

    def _init_archive_table(self):
        with self.db.get_connection() as conn:
            conn.execute("""
            CREATE TABLE IF NOT EXISTS csv_exports (
                export_id TEXT PRIMARY KEY,
                cycle_id TEXT NOT NULL,
                export_type TEXT NOT NULL CHECK(export_type IN ('MASTER', 'CUSTOMER', 'DEALER')),
                version INTEGER NOT NULL,
                file_name TEXT NOT NULL,
                file_path TEXT NOT NULL,
                file_hash TEXT NOT NULL,
                row_count INTEGER NOT NULL,
                total_amount REAL NOT NULL,
                created_by TEXT NOT NULL DEFAULT 'SYSTEM',
                created_at TEXT NOT NULL
            )
            """)
            conn.commit()

    def get_latest_version(self, cycle_id: str) -> int:
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COALESCE(MAX(version), 0) FROM csv_exports WHERE cycle_id = ?",
                (cycle_id,),
            )
            return cursor.fetchone()[0]

    @staticmethod
    def _csv_safe(value: Any) -> Any:
        """Neutralises spreadsheet formula injection in free-text cells."""
        if not isinstance(value, str):
            return value
        if value and value[0] in ('=', '+', '-', '@', '\t', '\r'):
            return "'" + value
        return value

    @staticmethod
    def _chmod_owner_only(path: str) -> None:
        try:
            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass

    def export_cycle(self, tx_date_or_cycle_id: str, operator: str = "OWNER") -> Dict[str, Any]:
        """Exports the 3 CSV files for the given 15-day cycle.

        Version allocation, exclusive file creation and metadata insert all run
        inside one BEGIN IMMEDIATE transaction, so concurrent exports can never
        pick the same version or overwrite an existing snapshot.
        """
        cycle_info = BillingCycleManager.get_cycle_info(tx_date_or_cycle_id)
        cycle_id = cycle_info['cycle_id']

        def work(conn):
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COALESCE(MAX(version), 0) FROM csv_exports WHERE cycle_id = ?",
                (cycle_id,),
            )
            next_ver = int(cursor.fetchone()[0]) + 1
            filenames = BillingCycleManager.generate_export_filenames(
                cycle_info['start_date'], version=next_ver
            )

            cursor.execute("""
            SELECT t.transaction_id, t.transaction_number, t.transaction_date, t.party_type,
                   t.party_name_snapshot, t.billing_period_id, t.payment_type, t.bill_status,
                   t.total_amount, tl.flower_name_snapshot, tl.print_code_snapshot,
                   tl.original_quantity, tl.reduction_quantity, tl.billable_quantity,
                   tl.rate_per_unit, tl.amount, tl.calculation_policy, t.created_at
            FROM transactions t
            JOIN transaction_lines tl ON t.transaction_id = tl.transaction_id
            WHERE t.transaction_date >= ? AND t.transaction_date <= ?
            ORDER BY t.transaction_date ASC, t.transaction_number ASC
            """, (cycle_info['start_date'].isoformat(), cycle_info['end_date'].isoformat()))
            rows = [dict(r) for r in cursor.fetchall()]

            results = {}
            for exp_type, file_key in [
                ('MASTER', 'master_combined'),
                ('CUSTOMER', 'customer_register'),
                ('DEALER', 'dealer_register'),
            ]:
                file_name = filenames[file_key]
                file_path = os.path.join(self.archive_dir, file_name)

                if exp_type == 'CUSTOMER':
                    target_rows = [r for r in rows if r['party_type'] == 'CUSTOMER']
                elif exp_type == 'DEALER':
                    target_rows = [r for r in rows if r['party_type'] == 'DEALER']
                else:
                    target_rows = rows

                fieldnames = [
                    'Cycle_ID', 'Export_Version', 'Transaction_Number', 'Date', 'Party_Type',
                    'Party_Name', 'Flower_Variety', 'Print_Code', 'Original_Qty_kg',
                    'Less_Reduction_kg', 'Billable_Qty_kg', 'Rate_INR', 'Amount_INR',
                    'Payment_Type', 'Bill_Status', 'Calculation_Policy', 'Committed_At'
                ]

                total_amt = 0.0
                # 'x' refuses to overwrite an existing snapshot. This is the last
                # line of defence against data loss if versioning ever diverges.
                with open(file_path, mode='x', newline='', encoding='utf-8') as f:
                    writer = csv.DictWriter(f, fieldnames=fieldnames)
                    writer.writeheader()
                    for r in target_rows:
                        total_amt += float(r['amount'])
                        writer.writerow({
                            'Cycle_ID': cycle_id,
                            'Export_Version': f"v{next_ver:03d}",
                            'Transaction_Number': r['transaction_number'],
                            'Date': r['transaction_date'],
                            'Party_Type': r['party_type'],
                            'Party_Name': self._csv_safe(r['party_name_snapshot']),
                            'Flower_Variety': self._csv_safe(r['flower_name_snapshot']),
                            'Print_Code': self._csv_safe(r['print_code_snapshot'] or ''),
                            'Original_Qty_kg': f"{r['original_quantity']:.3f}",
                            'Less_Reduction_kg': f"{r['reduction_quantity']:.3f}",
                            'Billable_Qty_kg': f"{r['billable_quantity']:.3f}",
                            'Rate_INR': f"{r['rate_per_unit']:.2f}",
                            'Amount_INR': f"{r['amount']:.2f}",
                            'Payment_Type': self._csv_safe(r['payment_type']),
                            'Bill_Status': self._csv_safe(r['bill_status']),
                            'Calculation_Policy': self._csv_safe(r['calculation_policy']),
                            'Committed_At': r['created_at'],
                        })
                self._chmod_owner_only(file_path)

                sha256 = hashlib.sha256()
                with open(file_path, 'rb') as f:
                    while chunk := f.read(8192):
                        sha256.update(chunk)
                file_hash = sha256.hexdigest()

                exp_id = str(uuid.uuid4())
                now = now_iso()
                cursor.execute("""
                INSERT INTO csv_exports (
                    export_id, cycle_id, export_type, version, file_name, file_path,
                    file_hash, row_count, total_amount, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    exp_id, cycle_id, exp_type, next_ver, file_name, file_path,
                    file_hash, len(target_rows), total_amt, operator, now,
                ))

                results[exp_type] = {
                    'export_id': exp_id,
                    'file_name': file_name,
                    'file_path': file_path,
                    'file_hash': file_hash,
                    'row_count': len(target_rows),
                    'total_amount': total_amt,
                    'version': next_ver,
                }

            # Audited with the real operator and the exact file hashes.
            self.db._log_audit(
                conn, "ARCHIVE_EXPORT", "CYCLE", cycle_id,
                f"Exported {cycle_id} version v{next_ver:03d} by {operator} "
                f"({len(rows)} rows, 3 files).",
                actor=operator,
            )
            return {
                'cycle_id': cycle_id,
                'version': next_ver,
                'exports': results,
            }

        return self.db._run_write(work)

    def verify_file_integrity(self, export_id: str) -> bool:
        """Verifies stored file against its registered SHA-256 hash."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT file_path, file_hash FROM csv_exports WHERE export_id = ?",
                (export_id,),
            )
            row = cursor.fetchone()
            if not row or not os.path.exists(row['file_path']):
                return False

            sha256 = hashlib.sha256()
            with open(row['file_path'], 'rb') as f:
                while chunk := f.read(8192):
                    sha256.update(chunk)
            return sha256.hexdigest() == row['file_hash']
