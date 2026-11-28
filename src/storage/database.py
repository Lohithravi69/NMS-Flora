"""
NMS Flora - Database & Storage Layer
Provides transactional storage with:
1. Master entities (Customers, Dealers, Flower Varieties).
2. Transactions & Transaction Lines.
3. Customer Inward Lots & Multi-Dealer Allocations.
4. Separate Customer and Dealer ledger queries.
5. Bill status transitions & party acknowledgment.
6. Append-only audit events log.
"""

import sqlite3
import uuid
import hashlib
import json
import logging
import os
import sys
import time
from contextlib import contextmanager
from datetime import datetime, date
from decimal import Decimal
from typing import List, Dict, Any, Optional, Callable

_src_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if _src_dir not in sys.path:
    sys.path.insert(0, _src_dir)

from core.calculation import calculate_line_item, parse_bag_weights
from core.billing_cycle import BillingCycleManager
from core.lot_allocation import LotAllocationManager
from core.clock import now_iso, now as clock_now, today_str
from storage.local_mirror import LocalMirror

logger = logging.getLogger("nms_flora.storage")


class StaleRowError(Exception):
    """Raised when an update/patch/sync-push supplies a stale row_version."""

    def __init__(self, server_row: Dict[str, Any], message: str = "stale"):
        super().__init__(message)
        self.error = "stale"
        self.server_row = server_row


class DatabaseManager:
    """Manages SQLite relational storage and permanent ledger integrity.

    Durability rules:
    - Committed transactions are never physically deleted or overwritten silently.
    - Every edit/reassign/void appends a full before/after snapshot to
      ``transaction_revisions`` with a SHA-256 hash chain.
    - Audit events form their own SHA-256 hash chain and record the real actor.
    """

    WRITE_RETRIES = 8

    def __init__(self, db_path: str = "nms_flora.db", local_dir: Optional[str] = None):
        self.db_path = db_path
        self._init_db()

        # Dual persistence: the live SQLite ledger plus a portable local folder
        # (append-only journal + atomically replaced snapshot).
        if local_dir is None:
            local_dir = os.environ.get('NMS_FLORA_LOCAL_DIR')
        if local_dir is None and db_path != ':memory:':
            # Scope the folder by database name so two ledgers that happen
            # to live in the same directory never share a journal.
            db_abs = os.path.abspath(db_path)
            stem = os.path.splitext(os.path.basename(db_abs))[0] or 'nms_flora'
            local_dir = os.path.join(os.path.dirname(db_abs), 'local_data', stem)
        self.local_dir = local_dir
        self.mirror = None
        self.startup_health = None
        if local_dir:
            try:
                self.mirror = LocalMirror(self, local_dir, auto_sync=False)
            except Exception as exc:  # mirror must never prevent the ledger opening
                logger.error("Local mirror unavailable: %s", exc)
        try:
            self.startup_health = self.self_heal_on_startup()
        except Exception as exc:
            logger.error("Startup self-heal failed: %s", exc)
            self.startup_health = {'integrity_ok': False, 'error': str(exc)}
        if self.mirror is not None:
            try:
                self.mirror.sync()
            except Exception as exc:  # mirror must never prevent the ledger opening
                logger.error("Local mirror initial sync failed: %s", exc)

    @contextmanager
    def get_connection(self):
        """Yields a connection and always closes it afterwards.

        ``with sqlite3.connect(...) as conn`` only commits/rolls back; it does not
        close the file descriptor. This wrapper guarantees the connection is
        released, preventing the file-descriptor leak under repeated requests.

        Any committed write automatically refreshes the local mirror (journal +
        portable snapshot), so dual persistence covers every code path, not
        just ``_run_write`` calls.
        """
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA busy_timeout = 30000")
        changed = False
        try:
            before_changes = conn.total_changes
            yield conn
            conn.commit()
            changed = conn.total_changes != before_changes
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

        if changed and getattr(self, 'mirror', None) is not None:
            try:
                self.mirror.sync()
            except Exception as exc:  # a mirror failure must not undo the commit
                logger.error("Local mirror sync failed after commit: %s", exc)

    def _run_write(self, work: Callable[[sqlite3.Connection], Any]) -> Any:
        """Runs a write unit under BEGIN IMMEDIATE with retry on lock/collision.

        This serializes the read-max-then-insert sequence used for
        transaction_number/dealer_serial_no allocation, so two concurrent
        operators can never allocate the same number.
        """
        last_error = None
        for attempt in range(self.WRITE_RETRIES):
            try:
                with self.get_connection() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    result = work(conn)
                    conn.commit()
                return result
            except (sqlite3.OperationalError, sqlite3.IntegrityError) as exc:
                last_error = exc
                msg = str(exc).lower()
                retryable = (
                    "locked" in msg
                    or "busy" in msg
                    or "transaction_number" in msg
                    or "dealer_serial_no" in msg
                )
                if not retryable or attempt == self.WRITE_RETRIES - 1:
                    raise
                time.sleep(0.03 * (attempt + 1))
        if last_error:
            raise last_error

    def run_write(self, work: Callable[[sqlite3.Connection], Any]) -> Any:
        """Public wrapper for a serialized write unit (used by feature managers)."""
        return self._run_write(work)

    def _init_db(self):
        """Initializes tables adhering to the specification schema."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("PRAGMA journal_mode = WAL")

            # Customers
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS customers (
                customer_id TEXT PRIMARY KEY,
                customer_name TEXT NOT NULL,
                location TEXT,
                phone TEXT,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            )
            """)

            # Dealers
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS dealers (
                dealer_id TEXT PRIMARY KEY,
                dealer_name TEXT NOT NULL,
                location TEXT,
                phone TEXT,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            )
            """)

            # Flower Varieties
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS flower_varieties (
                flower_id TEXT PRIMARY KEY,
                flower_name TEXT NOT NULL,
                print_code TEXT,
                unit TEXT NOT NULL DEFAULT 'kg',
                suggested_rate REAL,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            )
            """)

            # Migration: Ensure print_code column exists in flower_varieties
            cursor.execute("PRAGMA table_info(flower_varieties)")
            fv_cols = [r[1] for r in cursor.fetchall()]
            if 'print_code' not in fv_cols:
                try:
                    cursor.execute("ALTER TABLE flower_varieties ADD COLUMN print_code TEXT")
                except sqlite3.OperationalError:
                    pass

            # Transactions (Header)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS transactions (
                transaction_id TEXT PRIMARY KEY,
                transaction_number INTEGER UNIQUE,
                dealer_serial_no INTEGER,
                transaction_date TEXT NOT NULL,
                party_type TEXT NOT NULL CHECK(party_type IN ('CUSTOMER', 'DEALER')),
                customer_id TEXT REFERENCES customers(customer_id),
                dealer_id TEXT REFERENCES dealers(dealer_id),
                party_name_snapshot TEXT NOT NULL,
                billing_period_id TEXT NOT NULL,
                payment_type TEXT NOT NULL DEFAULT 'CREDIT' CHECK(payment_type IN ('CASH', 'CREDIT')),
                bill_status TEXT NOT NULL DEFAULT 'PENDING' CHECK(bill_status IN ('PENDING', 'ACKNOWLEDGED', 'BILLED', 'SETTLED', 'CANCELLED')),
                total_amount REAL NOT NULL,
                acknowledged_at TEXT,
                acknowledged_by TEXT,
                settled_at TEXT,
                created_by TEXT NOT NULL DEFAULT 'OPERATOR',
                created_at TEXT NOT NULL,
                row_version INTEGER NOT NULL DEFAULT 1
            )
            """)

            # Migration: Ensure dealer_serial_no and row_version columns exist in transactions
            cursor.execute("PRAGMA table_info(transactions)")
            tx_cols = [r[1] for r in cursor.fetchall()]
            if 'dealer_serial_no' not in tx_cols:
                try:
                    cursor.execute("ALTER TABLE transactions ADD COLUMN dealer_serial_no INTEGER")
                except sqlite3.OperationalError:
                    pass
            if 'row_version' not in tx_cols:
                try:
                    cursor.execute("ALTER TABLE transactions ADD COLUMN row_version INTEGER NOT NULL DEFAULT 1")
                except sqlite3.OperationalError:
                    pass

            # Transaction Lines (Flower Items)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS transaction_lines (
                line_id TEXT PRIMARY KEY,
                transaction_id TEXT NOT NULL REFERENCES transactions(transaction_id),
                flower_id TEXT NOT NULL REFERENCES flower_varieties(flower_id),
                flower_name_snapshot TEXT NOT NULL,
                print_code_snapshot TEXT,
                unit_snapshot TEXT NOT NULL DEFAULT 'kg',
                original_quantity REAL NOT NULL,
                reduction_quantity REAL NOT NULL,
                billable_quantity REAL NOT NULL,
                rate_per_unit REAL NOT NULL,
                amount REAL NOT NULL,
                calculation_policy TEXT NOT NULL,
                row_version INTEGER NOT NULL DEFAULT 1
            )
            """)

            # Migration: Ensure print_code_snapshot and row_version columns exist in transaction_lines
            cursor.execute("PRAGMA table_info(transaction_lines)")
            tl_cols = [r[1] for r in cursor.fetchall()]
            if 'print_code_snapshot' not in tl_cols:
                try:
                    cursor.execute("ALTER TABLE transaction_lines ADD COLUMN print_code_snapshot TEXT")
                except sqlite3.OperationalError:
                    pass
            if 'row_version' not in tl_cols:
                try:
                    cursor.execute("ALTER TABLE transaction_lines ADD COLUMN row_version INTEGER NOT NULL DEFAULT 1")
                except sqlite3.OperationalError:
                    pass

            # Daily Batches (Draft, Saved, Authenticated)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS daily_batches (
                batch_date TEXT PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'DRAFT' CHECK(status IN ('DRAFT', 'SAVED', 'AUTHENTICATED')),
                saved_by TEXT,
                saved_at TEXT,
                authenticated_by TEXT,
                authenticated_at TEXT,
                notes TEXT
            )
            """)

            # Lot Allocations (Customer Inward -> Multi-Dealer Splits)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS lot_allocations (
                allocation_id TEXT PRIMARY KEY,
                inward_transaction_id TEXT NOT NULL REFERENCES transactions(transaction_id),
                dealer_id TEXT NOT NULL REFERENCES dealers(dealer_id),
                dealer_name_snapshot TEXT NOT NULL,
                allocated_quantity REAL NOT NULL,
                dealer_reduction REAL NOT NULL,
                dealer_billable_qty REAL NOT NULL,
                rate_per_unit REAL NOT NULL,
                amount REAL NOT NULL,
                payment_type TEXT NOT NULL DEFAULT 'CREDIT',
                bill_status TEXT NOT NULL DEFAULT 'PENDING',
                is_unsold INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """)

            # Immutable Audit Events Log (append-only, SHA-256 hash chained)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS audit_events (
                event_id TEXT PRIMARY KEY,
                event_type TEXT NOT NULL,
                entity_type TEXT NOT NULL,
                entity_id TEXT NOT NULL,
                actor TEXT NOT NULL,
                details TEXT NOT NULL,
                created_at TEXT NOT NULL,
                previous_hash TEXT,
                record_hash TEXT
            )
            """)

            # Migration: add hash-chain columns to pre-existing audit_events tables
            cursor.execute("PRAGMA table_info(audit_events)")
            ae_cols = [r[1] for r in cursor.fetchall()]
            if 'previous_hash' not in ae_cols:
                try:
                    cursor.execute("ALTER TABLE audit_events ADD COLUMN previous_hash TEXT")
                except sqlite3.OperationalError:
                    pass
            if 'record_hash' not in ae_cols:
                try:
                    cursor.execute("ALTER TABLE audit_events ADD COLUMN record_hash TEXT")
                except sqlite3.OperationalError:
                    pass

            # Permanent transaction revision history (append-only).
            # Every edit, reassignment, void or value correction writes a full
            # before/after snapshot here. The original row is never erased.
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS transaction_revisions (
                revision_id TEXT PRIMARY KEY,
                transaction_id TEXT NOT NULL,
                revision_number INTEGER NOT NULL,
                action TEXT NOT NULL,
                actor TEXT NOT NULL,
                reason TEXT,
                before_json TEXT NOT NULL,
                after_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                previous_hash TEXT,
                record_hash TEXT,
                UNIQUE(transaction_id, revision_number)
            )
            """)

            # Stable identity for this physical database. The local mirror uses
            # it to detect a brand-new database and never mix journals.
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS app_identity (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """)
            cursor.execute("SELECT value FROM app_identity WHERE key = 'db_id'")
            identity = cursor.fetchone()
            if identity:
                self.db_id = identity[0]
            else:
                self.db_id = str(uuid.uuid4())
                cursor.execute(
                    "INSERT INTO app_identity (key, value) VALUES ('db_id', ?)",
                    (self.db_id,),
                )

            # One row per cycle that has been closed and prepared for dealer
            # dispatch. A run is never deleted.
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS cycle_dispatch_runs (
                cycle_key TEXT PRIMARY KEY,
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                display_name TEXT,
                status TEXT NOT NULL DEFAULT 'RUNNING',
                triggered_by TEXT,
                started_at TEXT NOT NULL,
                completed_at TEXT,
                dealer_count INTEGER NOT NULL DEFAULT 0,
                sent_count INTEGER NOT NULL DEFAULT 0,
                failed_count INTEGER NOT NULL DEFAULT 0,
                note TEXT
            )
            """)

            # Frozen dealer bills. payload_json and the PDF are immutable once
            # inserted; later ledger edits never rewrite these rows.
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS cycle_dispatches (
                dispatch_id TEXT PRIMARY KEY,
                cycle_key TEXT NOT NULL,
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                dealer_id TEXT NOT NULL,
                dealer_name TEXT NOT NULL,
                dealer_phone TEXT,
                recipient TEXT,
                bill_no TEXT NOT NULL,
                frozen_at TEXT NOT NULL,
                frozen_by TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                payload_sha256 TEXT NOT NULL,
                pdf_path TEXT NOT NULL,
                pdf_sha256 TEXT NOT NULL,
                pdf_bytes INTEGER NOT NULL DEFAULT 0,
                channel TEXT NOT NULL DEFAULT 'WHATSAPP',
                provider TEXT,
                status TEXT NOT NULL DEFAULT 'QUEUED',
                attempts INTEGER NOT NULL DEFAULT 0,
                last_attempt_at TEXT,
                sent_at TEXT,
                provider_message_id TEXT,
                last_error TEXT,
                print_status TEXT NOT NULL DEFAULT 'NOT_PRINTED',
                printed_at TEXT,
                media_id TEXT,
                delivery_status TEXT,
                error_code TEXT,
                next_retry_at TEXT,
                delivered_at TEXT,
                read_at TEXT,
                created_at TEXT NOT NULL,
                UNIQUE(cycle_key, dealer_id)
            )
            """)
            cursor.execute("PRAGMA table_info(cycle_dispatches)")
            dispatch_cols = [r[1] for r in cursor.fetchall()]
            for col_name, col_def in (
                ('provider_message_id', 'TEXT'),
                ('print_status', "TEXT NOT NULL DEFAULT 'NOT_PRINTED'"),
                ('printed_at', 'TEXT'),
                ('media_id', 'TEXT'),
                ('delivery_status', 'TEXT'),
                ('error_code', 'TEXT'),
                ('next_retry_at', 'TEXT'),
                ('delivered_at', 'TEXT'),
                ('read_at', 'TEXT'),
            ):
                if col_name not in dispatch_cols:
                    try:
                        cursor.execute(
                            f"ALTER TABLE cycle_dispatches ADD COLUMN {col_name} {col_def}"
                        )
                    except sqlite3.OperationalError:
                        pass

            # Cache of WhatsApp Media API uploads keyed by frozen PDF SHA-256
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS whatsapp_media_cache (
                pdf_sha256 TEXT PRIMARY KEY,
                media_id TEXT NOT NULL,
                filename TEXT,
                created_at TEXT NOT NULL
            )
            """)

            # Per-message Meta WhatsApp pricing & category cost tracking
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS messaging_costs (
                cost_id TEXT PRIMARY KEY,
                dispatch_id TEXT,
                provider_message_id TEXT,
                recipient TEXT,
                category TEXT NOT NULL,
                pricing_model TEXT,
                billable INTEGER NOT NULL DEFAULT 1,
                estimated_cost REAL NOT NULL DEFAULT 0.0,
                currency TEXT NOT NULL DEFAULT 'INR',
                billing_month TEXT NOT NULL,
                raw_pricing_json TEXT,
                created_at TEXT NOT NULL
            )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_msg_costs_month ON messaging_costs(billing_month)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_dispatch_msgid ON cycle_dispatches(provider_message_id)")

            # Daily owner entry reminder log (10:00 & 20:00 IST)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS daily_reminder_log (
                batch_date TEXT NOT NULL,
                slot TEXT NOT NULL,
                sent_at TEXT NOT NULL,
                status TEXT NOT NULL,
                provider_message_id TEXT,
                PRIMARY KEY (batch_date, slot)
            )
            """)

            # Owner notifications (e.g. 'cycle_ready' at cycle close)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS owner_notifications (
                notification_id TEXT PRIMARY KEY,
                notification_type TEXT NOT NULL,
                cycle_key TEXT,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                pending_dealers_json TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'UNREAD' CHECK(status IN ('UNREAD', 'READ', 'DISMISSED')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """)

            # Populate smart print_code defaults for any flowers missing them
            try:
                cursor.execute("SELECT flower_id, flower_name, print_code FROM flower_varieties")
                for r in cursor.fetchall():
                    if not r['print_code']:
                        name_l = r['flower_name'].lower()
                        if 'white' in name_l:
                            code = 'W'
                        elif 'yellow' in name_l:
                            code = 'Y'
                        elif 'kakada' in name_l:
                            code = 'K'
                        elif 'arali' in name_l:
                            code = 'AR'
                        elif 'rose' in name_l:
                            code = 'R'
                        elif 'marigold' in name_l:
                            code = 'M'
                        else:
                            code = r['flower_name'][0].upper() if r['flower_name'] else 'F'
                        cursor.execute("UPDATE flower_varieties SET print_code = ? WHERE flower_id = ?", (code, r['flower_id']))
                        self._log_audit(
                            conn, "BACKFILL_PRINT_CODE", "FLOWER", r['flower_id'],
                            f"Assigned print code {code} to {r['flower_name']}", actor="MIGRATION"
                        )
            except Exception:
                pass

            # Relational performance indexes for multi-year production query scalability
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_transactions_date ON transactions(transaction_date)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_transactions_party_type ON transactions(party_type)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_transactions_customer ON transactions(customer_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_transactions_dealer ON transactions(dealer_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_transactions_number ON transactions(transaction_number)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_transaction_lines_tx ON transaction_lines(transaction_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_daily_batches_date ON daily_batches(batch_date)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_dealers_name ON dealers(dealer_name)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_flowers_name ON flower_varieties(flower_name)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_revisions_tx ON transaction_revisions(transaction_id, revision_number)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_events(entity_type, entity_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_events(created_at)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_dispatch_cycle ON cycle_dispatches(cycle_key, status)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_dispatch_dealer ON cycle_dispatches(dealer_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_dispatch_status ON cycle_dispatches(status)")

            conn.commit()

    def create_customer(self, name: str, location: str = "", phone: str = "") -> str:
        cid = str(uuid.uuid4())
        now = now_iso()

        def work(conn: sqlite3.Connection) -> str:
            conn.execute(
                "INSERT INTO customers (customer_id, customer_name, location, phone, created_at) VALUES (?, ?, ?, ?, ?)",
                (cid, name.strip(), location.strip(), phone.strip(), now)
            )
            self._log_audit(conn, "CREATE", "CUSTOMER", cid, f"Created customer {name} ({location})")
            return cid

        return self._run_write(work)

    def create_dealer(self, name: str, location: str = "Hosur", phone: str = "") -> str:
        did = str(uuid.uuid4())
        now = now_iso()
        clean_name = name.strip()
        clean_loc = location.strip() if location else "Hosur"

        def work(conn: sqlite3.Connection) -> str:
            conn.execute(
                "INSERT INTO dealers (dealer_id, dealer_name, location, phone, created_at) VALUES (?, ?, ?, ?, ?)",
                (did, clean_name, clean_loc, phone.strip(), now)
            )
            self._log_audit(conn, "CREATE", "DEALER", did, f"Created dealer {clean_name} ({clean_loc})")
            return did

        return self._run_write(work)

    def get_or_create_dealer(self, name: str, location: str = "Hosur", phone: str = "") -> Dict[str, Any]:
        """Gets an existing dealer by name (case-insensitive) or creates a new one."""
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Dealer name cannot be empty")
        clean_loc = location.strip() if location else "Hosur"

        def work(conn: sqlite3.Connection) -> Dict[str, Any]:
            cursor = conn.cursor()
            cursor.execute("SELECT dealer_id, dealer_name, location, phone FROM dealers WHERE LOWER(dealer_name) = LOWER(?)", (clean_name,))
            row = cursor.fetchone()
            if row:
                return {
                    'dealer_id': row['dealer_id'],
                    'dealer_name': row['dealer_name'],
                    'location': row['location'],
                    'phone': row['phone'],
                    'is_new': False
                }
            did = str(uuid.uuid4())
            now = now_iso()
            cursor.execute(
                "INSERT INTO dealers (dealer_id, dealer_name, location, phone, created_at) VALUES (?, ?, ?, ?, ?)",
                (did, clean_name, clean_loc, phone.strip(), now)
            )
            self._log_audit(conn, "CREATE", "DEALER", did, f"Auto-created dealer {clean_name} ({clean_loc})")
            return {
                'dealer_id': did,
                'dealer_name': clean_name,
                'location': clean_loc,
                'phone': phone.strip(),
                'is_new': True
            }

        return self._run_write(work)

    def update_dealer_phone(self, dealer_id: str, phone: str, actor: str = "OWNER") -> Dict[str, Any]:
        """Stores the dealer's WhatsApp number, keeping the old value in audit."""
        clean = (phone or '').strip()

        def work(conn: sqlite3.Connection) -> Dict[str, Any]:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT dealer_id, dealer_name, phone FROM dealers WHERE dealer_id = ?",
                (dealer_id,),
            )
            row = cursor.fetchone()
            if not row:
                raise ValueError(f"Dealer {dealer_id} not found.")
            old_phone = row['phone'] or ''
            cursor.execute(
                "UPDATE dealers SET phone = ? WHERE dealer_id = ?",
                (clean, dealer_id),
            )
            self._log_audit(
                conn, "UPDATE_DEALER_PHONE", "DEALER", dealer_id,
                f"WhatsApp number for {row['dealer_name']} changed from "
                f"'{old_phone or '-'}' to '{clean or '-'}'",
                actor=actor,
            )
            return {
                'dealer_id': dealer_id,
                'dealer_name': row['dealer_name'],
                'phone': clean,
                'previous_phone': old_phone,
            }

        return self._run_write(work)

    def get_or_create_flower(self, name: str, unit: str = "kg", suggested_rate: Optional[float] = None, print_code: Optional[str] = None) -> Dict[str, Any]:
        """Gets an existing flower variety (case-insensitive) or creates a new one with smart print code."""
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Flower variety name cannot be empty")

        def work(conn: sqlite3.Connection) -> Dict[str, Any]:
            cursor = conn.cursor()
            cursor.execute("SELECT flower_id, flower_name, print_code, unit, suggested_rate FROM flower_varieties WHERE LOWER(flower_name) = LOWER(?)", (clean_name,))
            row = cursor.fetchone()
            if row:
                return {
                    'flower_id': row['flower_id'],
                    'flower_name': row['flower_name'],
                    'print_code': row['print_code'],
                    'unit': row['unit'],
                    'suggested_rate': row['suggested_rate'],
                    'is_new': False
                }

            clean_low = clean_name.lower()
            if not print_code:
                if 'white' in clean_low:
                    p_code = 'W'
                elif 'yellow' in clean_low:
                    p_code = 'Y'
                elif 'kakada' in clean_low:
                    p_code = 'K'
                elif 'arali' in clean_low:
                    p_code = 'AR'
                elif 'rose' in clean_low:
                    p_code = 'R'
                elif 'marigold' in clean_low:
                    p_code = 'M'
                elif 'sevvanthi' in clean_low or 'sevvandhi' in clean_low:
                    p_code = 'S'
                elif 'jasmine' in clean_low or 'malli' in clean_low:
                    p_code = 'J'
                else:
                    p_code = clean_name[0].upper()
            else:
                p_code = print_code.strip().upper()

            fid = str(uuid.uuid4())
            now = now_iso()
            cursor.execute(
                "INSERT INTO flower_varieties (flower_id, flower_name, print_code, unit, suggested_rate, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (fid, clean_name, p_code, unit.strip() or "kg", suggested_rate, now)
            )
            self._log_audit(conn, "CREATE", "FLOWER", fid, f"Auto-created flower variety {clean_name} (code: {p_code})")
            return {
                'flower_id': fid,
                'flower_name': clean_name,
                'print_code': p_code,
                'unit': unit.strip() or "kg",
                'suggested_rate': suggested_rate,
                'is_new': True
            }

        return self._run_write(work)

    def create_flower(self, name: str, unit: str = "kg", suggested_rate: Optional[float] = None, print_code: Optional[str] = None) -> str:
        fid = str(uuid.uuid4())
        now = now_iso()
        if not print_code:
            clean = name.strip().lower()
            if 'white' in clean:
                print_code = 'W'
            elif 'yellow' in clean:
                print_code = 'Y'
            elif 'kakada' in clean:
                print_code = 'K'
            elif 'arali' in clean:
                print_code = 'AR'
            elif 'rose' in clean:
                print_code = 'R'
            elif 'marigold' in clean:
                print_code = 'M'
            else:
                print_code = name.strip()[0].upper() if name.strip() else 'F'
        else:
            print_code = print_code.strip().upper()

        def work(conn: sqlite3.Connection) -> str:
            conn.execute(
                "INSERT INTO flower_varieties (flower_id, flower_name, print_code, unit, suggested_rate, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (fid, name.strip(), print_code, unit.strip(), suggested_rate, now)
            )
            self._log_audit(conn, "CREATE", "FLOWER", fid, f"Created flower variety {name} (code: {print_code})")
            return fid

        return self._run_write(work)

    def record_direct_transaction(
        self,
        party_type: str = "DEALER",
        party_id: Optional[str] = None,
        tx_date: str = "",
        flower_id: Optional[str] = None,
        quantity_input: Any = 0,
        rate: Any = 0,
        payment_type: str = "CREDIT",
        operator: str = "OPERATOR",
        dealer_serial_no: Optional[int] = None,
        dealer_name: Optional[str] = None,
        flower_name: Optional[str] = None,
        print_code: Optional[str] = None,
        serial_no: Optional[int] = None,
        apply_reduction: bool = True
    ) -> Dict[str, Any]:
        """Records a single direct daily transaction with exact calculation.

        The whole write runs under BEGIN IMMEDIATE, so transaction numbers and
        dealer serial numbers are allocated atomically even with concurrent
        operators. Number allocation cannot collide.
        """
        if serial_no is not None and dealer_serial_no is None:
            dealer_serial_no = serial_no
        # The 10-kg reduction is the confirmed rule for every ledger entry.
        apply_reduction = True
        party_type_val = str(party_type).upper().strip()
        if party_type_val not in ('CUSTOMER', 'DEALER'):
            raise ValueError("party_type must be CUSTOMER or DEALER.")
        payment_val = str(payment_type).upper().strip()
        if payment_val not in ('CASH', 'CREDIT'):
            raise ValueError("payment_type must be CASH or CREDIT.")
        cycle_info = BillingCycleManager.get_cycle_info(tx_date)
        calc = calculate_line_item(quantity_input, rate, apply_reduction=apply_reduction)
        tx_id = str(uuid.uuid4())
        now = now_iso()

        def work(conn: sqlite3.Connection) -> Dict[str, Any]:
            cursor = conn.cursor()

            # Resolve party name
            if party_type_val == 'CUSTOMER':
                if not party_id:
                    raise ValueError("Customer ID is required for Customer transactions.")
                cursor.execute("SELECT customer_name, location FROM customers WHERE customer_id = ?", (party_id,))
                row = cursor.fetchone()
                if not row:
                    raise ValueError(f"Customer {party_id} not found.")
                party_name_val = f"{row['customer_name']} - {row['location']}" if row['location'] else row['customer_name']
                cust_fk = party_id
                dealer_fk = None
            else:
                if party_id:
                    cursor.execute("SELECT dealer_name, location FROM dealers WHERE dealer_id = ?", (party_id,))
                    row = cursor.fetchone()
                    if row:
                        party_name_val = f"{row['dealer_name']} - {row['location']}" if row['location'] else row['dealer_name']
                        dealer_fk = party_id
                    else:
                        # Never attach a bill to a non-existent dealer reference.
                        if not dealer_name:
                            raise ValueError(f"Dealer {party_id} not found.")
                        dealer_fk, party_name_val = self._get_or_create_dealer_tx(
                            cursor, dealer_name, 'Hosur', '', now
                        )
                elif dealer_name:
                    dealer_fk, party_name_val = self._get_or_create_dealer_tx(
                        cursor, dealer_name, 'Hosur', '', now
                    )
                else:
                    raise ValueError("Either dealer_id or dealer_name must be provided.")
                cust_fk = None

            # Resolve flower name and print abbreviation
            flower_fk = flower_id
            if flower_fk:
                cursor.execute("SELECT flower_name, unit, print_code FROM flower_varieties WHERE flower_id = ?", (flower_fk,))
                flower_row = cursor.fetchone()
                if not flower_row:
                    raise ValueError(f"Flower {flower_fk} not found.")
                flower_name_val = flower_row['flower_name']
                unit_val = flower_row['unit']
                p_code = print_code or flower_row['print_code'] or (flower_name_val[0].upper() if flower_name_val else 'F')
            elif flower_name:
                flower_fk, flower_name_val, unit_val, p_code = self._get_or_create_flower_tx(
                    cursor, flower_name, unit='kg', print_code=print_code, now=now
                )
            else:
                raise ValueError("Either flower_id or flower_name must be provided.")

            # Resolve dealer serial number (inside the write lock)
            if party_type_val == 'DEALER':
                if dealer_serial_no is not None and str(dealer_serial_no).strip():
                    try:
                        dealer_serial_no_val = int(dealer_serial_no)
                    except (TypeError, ValueError):
                        cursor.execute(
                            "SELECT COALESCE(MAX(dealer_serial_no), 0) + 1 FROM transactions WHERE transaction_date = ? AND party_type = 'DEALER'",
                            (tx_date,),
                        )
                        dealer_serial_no_val = cursor.fetchone()[0]
                else:
                    cursor.execute(
                        "SELECT COALESCE(MAX(dealer_serial_no), 0) + 1 FROM transactions WHERE transaction_date = ? AND party_type = 'DEALER'",
                        (tx_date,),
                    )
                    dealer_serial_no_val = cursor.fetchone()[0]
            else:
                dealer_serial_no_val = None

            # Get next transaction number (inside the write lock)
            cursor.execute("SELECT COALESCE(MAX(transaction_number), 1700) + 1 FROM transactions")
            tx_num = cursor.fetchone()[0]

            cursor.execute("""
            INSERT INTO transactions (
                transaction_id, transaction_number, dealer_serial_no, transaction_date, party_type,
                customer_id, dealer_id, party_name_snapshot, billing_period_id,
                payment_type, bill_status, total_amount, created_by, created_at, row_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, ?, ?, 1)
            """, (
                tx_id, tx_num, dealer_serial_no_val, tx_date, party_type_val, cust_fk, dealer_fk,
                party_name_val, cycle_info['cycle_id'], payment_val,
                float(calc['amount']), operator, now
            ))

            line_id = str(uuid.uuid4())
            cursor.execute("""
            INSERT INTO transaction_lines (
                line_id, transaction_id, flower_id, flower_name_snapshot, print_code_snapshot, unit_snapshot,
                original_quantity, reduction_quantity, billable_quantity, rate_per_unit,
                amount, calculation_policy, row_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            """, (
                line_id, tx_id, flower_fk, flower_name_val, p_code, unit_val,
                float(calc['original_quantity']), float(calc['reduction_quantity']),
                float(calc['billable_quantity']), float(calc['rate_per_unit']),
                float(calc['amount']), calc['calculation_policy']
            ))

            after = self._snapshot_transaction(cursor, tx_id)
            self._record_revision(
                conn, tx_id, 'CREATE', operator, 'Initial committed entry', {}, after
            )
            self._log_audit(
                conn, "COMMIT_TRANSACTION", "TRANSACTION", tx_id,
                f"Recorded {party_type_val} #{tx_num} (Sl {dealer_serial_no_val}) for {party_name_val}: "
                f"{calc['original_quantity']}kg {flower_name_val} [{p_code}] less {calc['reduction_quantity']} "
                f"= {calc['billable_quantity']}kg x Rs {calc['rate_per_unit']} = Rs {calc['amount']}",
                actor=operator,
            )
            return {
                'transaction_id': tx_id,
                'line_id': line_id,
                'row_version': 1,
                'line_row_version': 1,
                'transaction_number': tx_num,
                'dealer_serial_no': dealer_serial_no_val,
                'serial_no': dealer_serial_no_val,
                'transaction_date': tx_date,
                'party_type': party_type_val,
                'dealer_id': dealer_fk,
                'party_id': dealer_fk or cust_fk,
                'party_name': party_name_val,
                'flower_id': flower_fk,
                'flower_name': flower_name_val,
                'print_code': p_code,
                'billing_period_id': cycle_info['cycle_id'],
                'calculation': calc
            }

        return self._run_write(work)

    def record_lot_split(
        self,
        customer_id: str,
        customer_name: str,
        flower_id: str,
        flower_name: str,
        tx_date: str,
        split_result: Dict[str, Any],
        operator: str = "OPERATOR",
    ) -> Dict[str, Any]:
        """Commits a customer inward lot and all dealer allocations atomically.

        The whole split runs under ``BEGIN IMMEDIATE`` so transaction numbers,
        dealer serial numbers and allocation rows can never interleave with a
        concurrent operator. Every created header gets a permanent CREATE
        revision and an audit event.
        """
        if not tx_date:
            raise ValueError("transaction_date is required.")
        cycle_info = BillingCycleManager.get_cycle_info(tx_date)

        def work(conn: sqlite3.Connection) -> Dict[str, Any]:
            cursor = conn.cursor()
            now = now_iso()

            cursor.execute("SELECT customer_name, location FROM customers WHERE customer_id = ?", (customer_id,))
            crow = cursor.fetchone()
            if not crow:
                raise ValueError(f"Customer {customer_id} not found.")
            resolved_customer = customer_name or (
                f"{crow['customer_name']} - {crow['location']}" if crow['location'] else crow['customer_name']
            )

            cursor.execute(
                "SELECT flower_name, print_code, unit FROM flower_varieties WHERE flower_id = ?",
                (flower_id,),
            )
            frow = cursor.fetchone()
            if not frow:
                raise ValueError(f"Flower {flower_id} not found.")
            resolved_flower = frow['flower_name'] or flower_name
            p_code = frow['print_code'] or (resolved_flower[0].upper() if resolved_flower else 'F')
            unit_val = frow['unit'] or 'kg'

            cursor.execute("SELECT COALESCE(MAX(transaction_number), 1700) + 1 FROM transactions")
            tx_num = cursor.fetchone()[0]
            tx_id = str(uuid.uuid4())

            cursor.execute("""
            INSERT INTO transactions (
                transaction_id, transaction_number, transaction_date, party_type,
                customer_id, party_name_snapshot, billing_period_id, payment_type,
                bill_status, total_amount, created_by, created_at
            ) VALUES (?, ?, ?, 'CUSTOMER', ?, ?, ?, 'CREDIT', 'PENDING', ?, ?, ?)
            """, (
                tx_id, tx_num, tx_date, customer_id, resolved_customer,
                cycle_info['cycle_id'], float(split_result['customer_realization_amount']),
                operator, now,
            ))

            line_id = str(uuid.uuid4())
            cursor.execute("""
            INSERT INTO transaction_lines (
                line_id, transaction_id, flower_id, flower_name_snapshot, print_code_snapshot,
                unit_snapshot, original_quantity, reduction_quantity, billable_quantity,
                rate_per_unit, amount, calculation_policy
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, ?, 'WHOLE_10KG_BLOCK_FLOOR_V1')
            """, (
                line_id, tx_id, flower_id, resolved_flower, p_code, unit_val,
                float(split_result['total_inward_quantity']),
                float(split_result['customer_reduction']),
                float(split_result['customer_net_quantity']),
                float(split_result['customer_realization_amount']),
            ))

            after = self._snapshot_transaction(cursor, tx_id)
            self._record_revision(
                conn, tx_id, 'CREATE', operator, 'Customer inward lot committed', {}, after
            )

            dealer_tx_ids = []
            for alloc in split_result['dealer_allocations']:
                if alloc.get('is_unsold'):
                    continue
                dealer_id = alloc['dealer_id']
                cursor.execute(
                    "SELECT dealer_name, location FROM dealers WHERE dealer_id = ?", (dealer_id,)
                )
                drow = cursor.fetchone()
                if not drow:
                    raise ValueError(f"Dealer {dealer_id} not found.")
                dealer_name_val = (
                    f"{drow['dealer_name']} - {drow['location']}"
                    if drow['location'] else drow['dealer_name']
                )

                cursor.execute(
                    "SELECT COALESCE(MAX(dealer_serial_no), 0) + 1 FROM transactions "
                    "WHERE transaction_date = ? AND party_type = 'DEALER'",
                    (tx_date,),
                )
                serial_no = cursor.fetchone()[0]
                cursor.execute("SELECT COALESCE(MAX(transaction_number), 1700) + 1 FROM transactions")
                d_tx_num = cursor.fetchone()[0]
                d_tx_id = str(uuid.uuid4())

                cursor.execute("""
                INSERT INTO transactions (
                    transaction_id, transaction_number, dealer_serial_no, transaction_date,
                    party_type, dealer_id, party_name_snapshot, billing_period_id,
                    payment_type, bill_status, total_amount, created_by, created_at
                ) VALUES (?, ?, ?, ?, 'DEALER', ?, ?, ?, ?, 'PENDING', ?, ?, ?)
                """, (
                    d_tx_id, d_tx_num, serial_no, tx_date, dealer_id, dealer_name_val,
                    cycle_info['cycle_id'], alloc['payment_type'],
                    float(alloc['amount']), operator, now,
                ))

                d_line_id = str(uuid.uuid4())
                cursor.execute("""
                INSERT INTO transaction_lines (
                    line_id, transaction_id, flower_id, flower_name_snapshot, print_code_snapshot,
                    unit_snapshot, original_quantity, reduction_quantity, billable_quantity,
                    rate_per_unit, amount, calculation_policy
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'WHOLE_10KG_BLOCK_FLOOR_V1')
                """, (
                    d_line_id, d_tx_id, flower_id, resolved_flower, p_code, unit_val,
                    float(alloc['allocated_quantity']), float(alloc['dealer_reduction']),
                    float(alloc['dealer_billable_qty']), float(alloc['rate_per_unit']),
                    float(alloc['amount']),
                ))

                cursor.execute("""
                INSERT INTO lot_allocations (
                    allocation_id, inward_transaction_id, dealer_id, dealer_name_snapshot,
                    allocated_quantity, dealer_reduction, dealer_billable_qty, rate_per_unit,
                    amount, payment_type, bill_status, is_unsold, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', 0, ?)
                """, (
                    str(uuid.uuid4()), tx_id, dealer_id, dealer_name_val,
                    float(alloc['allocated_quantity']), float(alloc['dealer_reduction']),
                    float(alloc['dealer_billable_qty']), float(alloc['rate_per_unit']),
                    float(alloc['amount']), alloc['payment_type'], now,
                ))

                d_after = self._snapshot_transaction(cursor, d_tx_id)
                self._record_revision(
                    conn, d_tx_id, 'CREATE', operator,
                    f'Allocated from customer lot #{tx_num}', {}, d_after,
                )
                dealer_tx_ids.append(d_tx_id)

            self._log_audit(
                conn, "LOT_SPLIT", "TRANSACTION", tx_id,
                f"Customer lot #{tx_num} for {resolved_customer}: "
                f"{split_result['total_inward_quantity']}kg {resolved_flower} "
                f"less {split_result['customer_reduction']}kg = "
                f"{split_result['customer_net_quantity']}kg split across "
                f"{len(dealer_tx_ids)} dealer bill(s).",
                actor=operator,
            )

            return {
                'transaction_id': tx_id,
                'transaction_number': tx_num,
                'dealer_transaction_ids': dealer_tx_ids,
                'customer_realization': float(split_result['customer_realization_amount']),
            }

        return self._run_write(work)

    def _get_or_create_dealer_tx(
        self, cursor: sqlite3.Cursor, dealer_name: str, location: str,
        phone: str, now: str
    ) -> tuple:
        """Dealer lookup/creation using the caller's cursor (no nested connection)."""
        clean_name = (dealer_name or '').strip()
        if not clean_name:
            raise ValueError("Dealer name cannot be empty.")
        clean_loc = (location or 'Hosur').strip() or 'Hosur'
        cursor.execute(
            "SELECT dealer_id, dealer_name, location FROM dealers WHERE LOWER(dealer_name) = LOWER(?)",
            (clean_name,),
        )
        row = cursor.fetchone()
        if row:
            name = f"{row['dealer_name']} - {row['location']}" if row['location'] else row['dealer_name']
            return row['dealer_id'], name
        dealer_id = str(uuid.uuid4())
        cursor.execute(
            "INSERT INTO dealers (dealer_id, dealer_name, location, phone, created_at) VALUES (?, ?, ?, ?, ?)",
            (dealer_id, clean_name, clean_loc, (phone or '').strip(), now),
        )
        self._log_audit(
            cursor.connection, "CREATE", "DEALER", dealer_id,
            f"Auto-created dealer {clean_name} ({clean_loc})", actor="OPERATOR",
        )
        return dealer_id, clean_name

    def _get_or_create_flower_tx(
        self, cursor: sqlite3.Cursor, flower_name: str, unit: str = 'kg',
        print_code: Optional[str] = None, now: Optional[str] = None
    ) -> tuple:
        """Flower lookup/creation using the caller's cursor (no nested connection)."""
        clean_name = (flower_name or '').strip()
        if not clean_name:
            raise ValueError("Flower variety name cannot be empty.")
        cursor.execute(
            "SELECT flower_id, flower_name, print_code, unit FROM flower_varieties WHERE LOWER(flower_name) = LOWER(?)",
            (clean_name,),
        )
        row = cursor.fetchone()
        if row:
            code = print_code or row['print_code'] or (row['flower_name'][0].upper() if row['flower_name'] else 'F')
            return row['flower_id'], row['flower_name'], row['unit'], code
        fid = str(uuid.uuid4())
        code = (print_code or '').strip().upper() or self._smart_print_code(clean_name)
        unit_val = (unit or 'kg').strip() or 'kg'
        cursor.execute(
            "INSERT INTO flower_varieties (flower_id, flower_name, print_code, unit, created_at) VALUES (?, ?, ?, ?, ?)",
            (fid, clean_name, code, unit_val, now or now_iso()),
        )
        self._log_audit(
            cursor.connection, "CREATE", "FLOWER", fid,
            f"Auto-created flower {clean_name} (code: {code})", actor="OPERATOR",
        )
        return fid, clean_name, unit_val, code

    @staticmethod
    def _smart_print_code(flower_name: str) -> str:
        clean = (flower_name or '').strip().lower()
        for token, code in (
            ('white', 'W'), ('yellow', 'Y'), ('kakada', 'K'), ('arali', 'AR'),
            ('rose', 'R'), ('marigold', 'M'), ('sevvanthi', 'S'), ('sevvandhi', 'S'),
            ('jasmine', 'J'), ('malli', 'J'),
        ):
            if token in clean:
                return code
        return flower_name.strip()[0].upper() if flower_name.strip() else 'F'


    def acknowledge_bill(
        self,
        transaction_id: str,
        acknowledged_by: str = "PARTY",
        expected_row_version: Optional[int] = None,
    ) -> bool:
        """Marks a bill as ACKNOWLEDGED with timestamp (history preserved)."""
        now = now_iso()

        def work(conn: sqlite3.Connection) -> bool:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT row_version, bill_status FROM transactions WHERE transaction_id = ?",
                (transaction_id,),
            )
            row = cursor.fetchone()
            if not row or row['bill_status'] == 'CANCELLED':
                return False
            current_ver = int(row['row_version'] or 1)
            if expected_row_version is not None and current_ver != int(expected_row_version):
                raise StaleRowError(self._snapshot_transaction(cursor, transaction_id))
            before = self._snapshot_transaction(cursor, transaction_id)
            cursor.execute("""
            UPDATE transactions
            SET bill_status = 'ACKNOWLEDGED', acknowledged_at = ?, acknowledged_by = ?,
                row_version = COALESCE(row_version, 1) + 1
            WHERE transaction_id = ? AND bill_status NOT IN ('CANCELLED')
            """, (now, acknowledged_by, transaction_id))
            if cursor.rowcount == 0:
                return False
            after = self._snapshot_transaction(cursor, transaction_id)
            self._record_revision(
                conn, transaction_id, 'ACKNOWLEDGE', acknowledged_by,
                'Bill acknowledged by party', before, after
            )
            self._log_audit(
                conn, "ACKNOWLEDGE", "TRANSACTION", transaction_id,
                f"Acknowledged by {acknowledged_by}", actor=acknowledged_by
            )
            return True

        return self._run_write(work)

    def void_transaction(
        self,
        transaction_id: str,
        operator: str = "OPERATOR",
        reason: str = "",
        expected_row_version: Optional[int] = None,
    ) -> bool:
        """Voids a transaction WITHOUT removing anything.

        The row, its lines and its revision history stay permanent. The bill is
        marked CANCELLED, excluded from active daily totals, and still visible
        in the ledger with full before/after history.
        """
        reason_val = (reason or '').strip() or 'Voided by operator (no reason supplied)'

        def work(conn: sqlite3.Connection) -> bool:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT transaction_number, party_name_snapshot, bill_status, row_version FROM transactions WHERE transaction_id = ?",
                (transaction_id,),
            )
            row = cursor.fetchone()
            if not row:
                return False
            current_ver = int(row['row_version'] or 1)
            if expected_row_version is not None and current_ver != int(expected_row_version):
                raise StaleRowError(self._snapshot_transaction(cursor, transaction_id))
            if row['bill_status'] == 'CANCELLED':
                return True
            before = self._snapshot_transaction(cursor, transaction_id)
            cursor.execute(
                "UPDATE transactions SET bill_status = 'CANCELLED', row_version = COALESCE(row_version, 1) + 1 WHERE transaction_id = ?",
                (transaction_id,),
            )
            after = self._snapshot_transaction(cursor, transaction_id)
            self._record_revision(
                conn, transaction_id, 'VOID', operator, reason_val, before, after
            )
            self._log_audit(
                conn, "VOID_TRANSACTION", "TRANSACTION", transaction_id,
                f"Voided transaction #{row['transaction_number']} for {row['party_name_snapshot']}. "
                f"Reason: {reason_val}. Record and history are retained.",
                actor=operator,
            )
            return True

        return self._run_write(work)

    def delete_transaction(self, transaction_id: str, operator: str = "OPERATOR") -> bool:
        """Backward-compatible alias: deletion now means permanent void.

        Physical deletion is never performed. Older API/tests that call this
        method get a soft void and the full record remains in the database.
        """
        return self.void_transaction(transaction_id, operator, "Voided via delete action")

    def get_daily_dealer_records(self, tx_date: str) -> List[Dict[str, Any]]:
        """Returns all dealer transactions for a specific date ordered by dealer serial number."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT t.transaction_id, t.transaction_number, t.dealer_serial_no, t.dealer_serial_no AS serial_no, t.transaction_date,
                   t.party_type, t.dealer_id, t.party_name_snapshot, t.billing_period_id,
                   t.payment_type, t.bill_status, t.total_amount, t.created_at,
                   COALESCE(t.row_version, 1) AS row_version,
                   tl.line_id, tl.flower_id, tl.flower_name_snapshot, tl.print_code_snapshot, tl.unit_snapshot,
                   tl.original_quantity, tl.reduction_quantity, tl.billable_quantity,
                   tl.rate_per_unit, tl.amount, tl.calculation_policy,
                   COALESCE(tl.row_version, 1) AS line_row_version
            FROM transactions t
            LEFT JOIN transaction_lines tl ON t.transaction_id = tl.transaction_id
            WHERE t.transaction_date = ? AND t.party_type = 'DEALER' AND t.bill_status != 'CANCELLED'
            ORDER BY COALESCE(t.dealer_serial_no, 999999) ASC, t.transaction_number ASC
            """, (tx_date,))
            rows = []
            for r in cursor.fetchall():
                d = dict(r)
                d['serial_no'] = d.get('dealer_serial_no')
                rows.append(d)
            return rows

    def get_daily_dealer_sections(self, tx_date: str) -> List[Dict[str, Any]]:
        """Returns transactions for a given date grouped by dealer for sectioned display."""
        records = self.get_daily_dealer_records(tx_date)
        dealers_map = {}
        for r in records:
            key = r['dealer_id'] or r['party_name_snapshot']
            if key not in dealers_map:
                dealers_map[key] = {
                    'dealer_id': r['dealer_id'],
                    'dealer_serial_no': r['dealer_serial_no'],
                    'serial_no': r['dealer_serial_no'],
                    'dealer_name': r['party_name_snapshot'],
                    'billing_period_id': r['billing_period_id'],
                    'bill_status': r['bill_status'],
                    'items': [],
                    'total_gross': 0.0,
                    'total_less': 0.0,
                    'total_net': 0.0,
                    'total_amount': 0.0,
                }
            dealers_map[key]['items'].append(r)
            dealers_map[key]['total_gross'] += r['original_quantity']
            dealers_map[key]['total_less'] += r['reduction_quantity']
            dealers_map[key]['total_net'] += r['billable_quantity']
            dealers_map[key]['total_amount'] += r['amount']

        sections = list(dealers_map.values())
        sections.sort(key=lambda s: (s['dealer_serial_no'] if s['dealer_serial_no'] is not None else 999999))
        return sections

    def get_daily_batch(self, batch_date: str) -> Dict[str, Any]:
        """Returns the status and metadata of a daily batch."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM daily_batches WHERE batch_date = ?", (batch_date,))
            row = cursor.fetchone()
            if row:
                return dict(row)
            return {
                'batch_date': batch_date,
                'status': 'DRAFT',
                'saved_by': None,
                'saved_at': None,
                'authenticated_by': None,
                'authenticated_at': None,
                'notes': None
            }

    def save_daily_batch(self, batch_date: str, operator: str = "OPERATOR") -> Dict[str, Any]:
        """Marks daily records for a date as SAVED (ready for Owner authentication)."""
        now = now_iso()

        def work(conn: sqlite3.Connection) -> None:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO daily_batches (batch_date, status, saved_by, saved_at)
            VALUES (?, 'SAVED', ?, ?)
            ON CONFLICT(batch_date) DO UPDATE SET
                status = CASE WHEN status = 'AUTHENTICATED' THEN 'AUTHENTICATED' ELSE 'SAVED' END,
                saved_by = excluded.saved_by,
                saved_at = excluded.saved_at
            """, (batch_date, operator, now))
            self._log_audit(
                conn, "SAVE_DAILY_BATCH", "DAILY_BATCH", batch_date,
                f"Daily records for {batch_date} saved by {operator}", actor=operator
            )

        self._run_write(work)
        return self.get_daily_batch(batch_date)

    def authenticate_daily_batch(self, batch_date: str, owner: str = "OWNER") -> Dict[str, Any]:
        """Marks the day's records as owner-verified. Records stay editable with history."""
        now = now_iso()

        def work(conn: sqlite3.Connection) -> None:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO daily_batches (batch_date, status, authenticated_by, authenticated_at)
            VALUES (?, 'AUTHENTICATED', ?, ?)
            ON CONFLICT(batch_date) DO UPDATE SET
                status = 'AUTHENTICATED',
                authenticated_by = excluded.authenticated_by,
                authenticated_at = excluded.authenticated_at
            """, (batch_date, owner, now))
            cursor.execute("""
            UPDATE transactions
            SET bill_status = 'ACKNOWLEDGED', acknowledged_at = ?, acknowledged_by = ?
            WHERE transaction_date = ? AND bill_status = 'PENDING'
            """, (now, owner, batch_date))
            self._log_audit(
                conn, "AUTHENTICATE_DAILY_BATCH", "DAILY_BATCH", batch_date,
                f"Daily records for {batch_date} verified by {owner}. "
                f"Any later change is permanently revisioned.",
                actor=owner,
            )

        self._run_write(work)
        return self.get_daily_batch(batch_date)

    def reassign_transaction_dealer(
        self, transaction_id: str, new_dealer_id: str,
        owner: str = "OWNER", reason: str = "",
        expected_row_version: Optional[int] = None,
    ) -> bool:
        """Reassigns a posted line to another dealer, keeping the full history."""
        reason_val = (reason or '').strip() or 'Flower taken by another dealer'

        def work(conn: sqlite3.Connection) -> bool:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT transaction_number, party_name_snapshot, dealer_id, row_version FROM transactions WHERE transaction_id = ?",
                (transaction_id,),
            )
            tx_row = cursor.fetchone()
            if not tx_row:
                return False
            current_ver = int(tx_row['row_version'] or 1)
            if expected_row_version is not None and current_ver != int(expected_row_version):
                raise StaleRowError(self._snapshot_transaction(cursor, transaction_id))
            old_dealer_name = tx_row['party_name_snapshot']
            tx_num = tx_row['transaction_number']

            cursor.execute("SELECT dealer_id, dealer_name, location FROM dealers WHERE dealer_id = ?", (new_dealer_id,))
            d_row = cursor.fetchone()
            if not d_row:
                raise ValueError(f"Dealer {new_dealer_id} not found.")
            new_dealer_name = f"{d_row['dealer_name']} - {d_row['location']}" if d_row['location'] else d_row['dealer_name']

            before = self._snapshot_transaction(cursor, transaction_id)
            cursor.execute(
                "UPDATE transactions SET dealer_id = ?, party_name_snapshot = ?, "
                "row_version = COALESCE(row_version, 1) + 1 WHERE transaction_id = ?",
                (new_dealer_id, new_dealer_name, transaction_id),
            )
            after = self._snapshot_transaction(cursor, transaction_id)
            self._record_revision(
                conn, transaction_id, 'REASSIGN_DEALER', owner, reason_val, before, after
            )
            self._log_audit(
                conn, "REASSIGN_DEALER", "TRANSACTION", transaction_id,
                f"Reassigned tx #{tx_num} from '{old_dealer_name}' to '{new_dealer_name}'. "
                f"Reason: {reason_val}",
                actor=owner,
            )
            return True

        return self._run_write(work)

    def get_next_dealer_serial_no(self, tx_date: str) -> int:
        """Returns the next sequential dealer serial number for the given date."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT COALESCE(MAX(dealer_serial_no), 0) + 1
            FROM transactions
            WHERE transaction_date = ? AND party_type = 'DEALER'
            """, (tx_date,))
            row = cursor.fetchone()
            return row[0] if row else 1

    def get_next_serial_no(self, tx_date: str) -> int:
        return self.get_next_dealer_serial_no(tx_date)

    def get_sync_state(self, date_str: Optional[str] = None) -> Dict[str, Any]:
        """Returns lightweight synchronization state for real-time multi-device sync.

        Monotonically changes whenever any bill, row, dealer, or flower is added,
        edited, voided, or audited across the entire system.
        """
        tx_date = (date_str or today_str()).strip()
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COALESCE(MAX(rowid), 0), MAX(created_at), COUNT(*) FROM audit_events")
            row = cursor.fetchone()
            max_audit_id, last_change, audit_count = (row[0], row[1], row[2]) if row else (0, None, 0)

            cursor.execute("SELECT COUNT(*) FROM transactions")
            tx_count = cursor.fetchone()[0]

            cursor.execute("SELECT COUNT(*) FROM transactions WHERE bill_status != 'CANCELLED'")
            active_tx = cursor.fetchone()[0]

            try:
                cursor.execute("SELECT COUNT(*) FROM transaction_revisions")
                total_revisions = cursor.fetchone()[0]
            except Exception:
                total_revisions = 0

            cursor.execute("SELECT COUNT(*) FROM dealers")
            dealer_count = cursor.fetchone()[0]

            cursor.execute("SELECT COUNT(*) FROM flower_varieties")
            flower_count = cursor.fetchone()[0]

            cursor.execute(
                "SELECT COALESCE(MAX(dealer_serial_no), 0), COUNT(*) "
                "FROM transactions WHERE transaction_date = ? AND bill_status != 'CANCELLED'",
                (tx_date,)
            )
            s_row = cursor.fetchone()
            max_serial, day_tx_count = (s_row[0], s_row[1]) if s_row else (0, 0)

        version = (max_audit_id * 1000000) + tx_count + getattr(self, '_data_version_bump', 0)
        return {
            'version': version,
            'audit_id': max_audit_id,
            'tx_count': tx_count,
            'active_transactions': active_tx,
            'total_committed_records': tx_count,
            'total_revisions': total_revisions,
            'never_erased_guarantee': True,
            'permanent_retention': True,
            'last_change_at': last_change,
            'dealer_count': dealer_count,
            'flower_count': flower_count,
            'date': tx_date,
            'day_tx_count': day_tx_count,
            'next_serial': max_serial + 1,
            'server_time': now_iso(),
            'dual_storage': bool(getattr(self, 'mirror', None)),
        }

    def update_transaction_entry(
        self,
        transaction_id: str,
        serial_no: Optional[Any] = None,
        dealer_name: Optional[str] = None,
        dealer_id: Optional[str] = None,
        flower_name: Optional[str] = None,
        flower_id: Optional[str] = None,
        print_code: Optional[str] = None,
        quantity: Optional[Any] = None,
        rate: Optional[Any] = None,
        apply_reduction: bool = True,
        operator: str = "OPERATOR",
        reason: str = "",
        line_id: Optional[str] = None,
        payment_type: Optional[str] = None,
        expected_row_version: Optional[int] = None,
        expected_line_version: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Edits an entry in place while permanently preserving the old values.

        The complete before/after snapshot is appended to
        ``transaction_revisions`` even if the day was already saved/verified.
        Nothing is erased.
        """
        reason_val = (reason or '').strip() or 'Entry corrected by operator'
        # The 10-kg reduction is the confirmed rule for every ledger entry.
        apply_reduction = True

        def work(conn: sqlite3.Connection) -> Dict[str, Any]:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM transactions WHERE transaction_id = ?", (transaction_id,))
            tx = cursor.fetchone()
            if not tx:
                raise ValueError(f"Transaction {transaction_id} not found")

            if line_id:
                cursor.execute(
                    "SELECT * FROM transaction_lines WHERE line_id = ? AND transaction_id = ?",
                    (line_id, transaction_id),
                )
            else:
                cursor.execute(
                    "SELECT * FROM transaction_lines WHERE transaction_id = ? ORDER BY rowid ASC LIMIT 1",
                    (transaction_id,),
                )
            tl = cursor.fetchone()
            if not tl:
                raise ValueError(f"Transaction line for {transaction_id} not found")

            current_tx_ver = int(tx['row_version'] or 1)
            current_tl_ver = int(tl['row_version'] or 1)
            if expected_row_version is not None and current_tx_ver != int(expected_row_version):
                raise StaleRowError(self._snapshot_transaction(cursor, transaction_id))
            if expected_line_version is not None and current_tl_ver != int(expected_line_version):
                raise StaleRowError(self._snapshot_transaction(cursor, transaction_id))

            before = self._snapshot_transaction(cursor, transaction_id)
            now = now_iso()

            # 1. Update dealer name / id if provided
            new_dealer_name = tx['party_name_snapshot']
            new_dealer_id = tx['dealer_id']
            if dealer_name:
                if dealer_id:
                    cursor.execute("SELECT dealer_name, location FROM dealers WHERE dealer_id = ?", (dealer_id,))
                    d_row = cursor.fetchone()
                    if not d_row:
                        raise ValueError(f"Dealer {dealer_id} not found.")
                    new_dealer_id = dealer_id
                    new_dealer_name = f"{d_row['dealer_name']} - {d_row['location']}" if d_row['location'] else d_row['dealer_name']
                else:
                    new_dealer_id, new_dealer_name = self._get_or_create_dealer_tx(
                        cursor, dealer_name, 'Hosur', '', now
                    )
            elif dealer_id:
                cursor.execute("SELECT dealer_name, location FROM dealers WHERE dealer_id = ?", (dealer_id,))
                d_row = cursor.fetchone()
                if not d_row:
                    raise ValueError(f"Dealer {dealer_id} not found.")
                new_dealer_id = dealer_id
                new_dealer_name = f"{d_row['dealer_name']} - {d_row['location']}" if d_row['location'] else d_row['dealer_name']

            # 2. Update flower name / id / print_code if provided
            new_flower_name = tl['flower_name_snapshot']
            new_flower_id = tl['flower_id']
            new_print_code = tl['print_code_snapshot']
            new_unit = tl['unit_snapshot']
            if flower_id:
                cursor.execute("SELECT flower_name, print_code, unit FROM flower_varieties WHERE flower_id = ?", (flower_id,))
                f_row = cursor.fetchone()
                if not f_row:
                    raise ValueError(f"Flower {flower_id} not found.")
                new_flower_id = flower_id
                new_flower_name = f_row['flower_name']
                new_unit = f_row['unit']
                new_print_code = print_code or f_row['print_code'] or new_print_code
            elif flower_name:
                new_flower_id, new_flower_name, new_unit, new_print_code = self._get_or_create_flower_tx(
                    cursor, flower_name, unit=tl['unit_snapshot'] or 'kg',
                    print_code=print_code, now=now,
                )

            if print_code:
                new_print_code = print_code.strip().upper()

            # 3. Update serial_no if provided
            new_serial_no = tx['dealer_serial_no']
            if serial_no is not None and str(serial_no).strip():
                try:
                    new_serial_no = int(serial_no)
                except (TypeError, ValueError):
                    pass

            # 4. Update payment type if provided
            new_payment = tx['payment_type']
            if payment_type:
                candidate = str(payment_type).upper().strip()
                if candidate not in ('CASH', 'CREDIT'):
                    raise ValueError("payment_type must be CASH or CREDIT.")
                new_payment = candidate

            # 5. Recalculate quantity / rate with the confirmed 10-kg rule
            qty_input = quantity if quantity is not None else tl['original_quantity']
            rate_input = rate if rate is not None else tl['rate_per_unit']
            calc = calculate_line_item(qty_input, rate_input, apply_reduction=apply_reduction)
            orig_qty = float(calc['original_quantity'])
            red_qty = float(calc['reduction_quantity'])
            bill_qty = float(calc['billable_quantity'])
            rate_val = float(calc['rate_per_unit'])
            amt_val = float(calc['amount'])

            cursor.execute("""
            UPDATE transactions
            SET dealer_serial_no = ?, dealer_id = ?, party_name_snapshot = ?,
                payment_type = ?, row_version = COALESCE(row_version, 1) + 1
            WHERE transaction_id = ?
            """, (new_serial_no, new_dealer_id, new_dealer_name, new_payment, transaction_id))

            cursor.execute("""
            UPDATE transaction_lines
            SET flower_id = ?, flower_name_snapshot = ?, print_code_snapshot = ?,
                unit_snapshot = ?, original_quantity = ?, reduction_quantity = ?,
                billable_quantity = ?, rate_per_unit = ?, amount = ?,
                calculation_policy = ?, row_version = COALESCE(row_version, 1) + 1
            WHERE line_id = ?
            """, (
                new_flower_id, new_flower_name, new_print_code, new_unit,
                orig_qty, red_qty, bill_qty, rate_val, amt_val,
                calc['calculation_policy'], tl['line_id']
            ))

            # Header total is always the sum of ALL lines, never one line.
            cursor.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM transaction_lines WHERE transaction_id = ?",
                (transaction_id,),
            )
            total_amount = float(cursor.fetchone()[0])
            cursor.execute(
                "UPDATE transactions SET total_amount = ? WHERE transaction_id = ?",
                (total_amount, transaction_id),
            )
            cursor.execute("SELECT row_version FROM transactions WHERE transaction_id = ?", (transaction_id,))
            new_tx_ver = int(cursor.fetchone()[0])
            cursor.execute("SELECT row_version FROM transaction_lines WHERE line_id = ?", (tl['line_id'],))
            new_tl_ver = int(cursor.fetchone()[0])

            after = self._snapshot_transaction(cursor, transaction_id)
            self._record_revision(
                conn, transaction_id, 'UPDATE', operator, reason_val, before, after
            )
            self._log_audit(
                conn, "UPDATE", "TRANSACTION", transaction_id,
                f"Corrected entry by {operator}: Dealer={new_dealer_name}, Flower={new_flower_name}, "
                f"Gross={orig_qty}, Less={red_qty}, Net={bill_qty}, Rate={rate_val}, Amount={amt_val}. "
                f"Reason: {reason_val}",
                actor=operator,
            )

            return {
                'transaction_id': transaction_id,
                'line_id': tl['line_id'],
                'row_version': new_tx_ver,
                'line_row_version': new_tl_ver,
                'serial_no': new_serial_no,
                'dealer_serial_no': new_serial_no,
                'dealer_id': new_dealer_id,
                'party_name_snapshot': new_dealer_name,
                'flower_id': new_flower_id,
                'flower_name_snapshot': new_flower_name,
                'print_code_snapshot': new_print_code,
                'original_quantity': orig_qty,
                'reduction_quantity': red_qty,
                'billable_quantity': bill_qty,
                'rate_per_unit': rate_val,
                'amount': amt_val,
                'total_amount': total_amount,
                'payment_type': new_payment,
                'calculation_policy': calc['calculation_policy'],
                'revision_created': True
            }

        return self._run_write(work)

    def get_register(
        self,
        party_type: str = "DEALER",
        party_id: Optional[str] = None,
        tx_date: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Returns transactions for the Customer register or Dealer register with date range support."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            query = """
            SELECT t.transaction_id, t.transaction_number, t.dealer_serial_no, t.transaction_date, t.party_type,
                   t.party_name_snapshot, t.billing_period_id, t.payment_type, t.bill_status,
                   t.total_amount, COALESCE(t.row_version, 1) AS row_version,
                   tl.line_id, tl.flower_name_snapshot, tl.print_code_snapshot, tl.original_quantity,
                   tl.reduction_quantity, tl.billable_quantity, tl.rate_per_unit, tl.amount,
                   COALESCE(tl.row_version, 1) AS line_row_version
            FROM transactions t
            JOIN transaction_lines tl ON t.transaction_id = tl.transaction_id
            WHERE t.party_type = ?
            """
            params = [party_type.upper()]
            if party_id:
                if party_type.upper() == 'CUSTOMER':
                    query += " AND t.customer_id = ?"
                else:
                    query += " AND t.dealer_id = ?"
                params.append(party_id)
            if tx_date:
                query += " AND t.transaction_date = ?"
                params.append(tx_date)
            if start_date:
                query += " AND t.transaction_date >= ?"
                params.append(start_date)
            if end_date:
                query += " AND t.transaction_date <= ?"
                params.append(end_date)
            query += " ORDER BY t.transaction_date DESC, COALESCE(t.dealer_serial_no, 999999) ASC, t.transaction_number DESC"

            cursor.execute(query, params)
            return [dict(r) for r in cursor.fetchall()]

    def get_monthly_bill_rows(self, year_month: str) -> List[Dict[str, Any]]:
        """Returns all dealer transaction line items for the specified month (YYYY-MM)."""
        prefix = f"{year_month}-%"
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT t.transaction_id, t.transaction_number, t.dealer_serial_no, t.transaction_date,
                   t.party_name_snapshot, t.payment_type, t.bill_status, t.total_amount,
                   tl.flower_name_snapshot, tl.print_code_snapshot, tl.original_quantity,
                   tl.reduction_quantity, tl.billable_quantity, tl.rate_per_unit, tl.amount,
                   t.created_at
            FROM transactions t
            JOIN transaction_lines tl ON t.transaction_id = tl.transaction_id
            WHERE t.party_type = 'DEALER' AND t.transaction_date LIKE ?
            ORDER BY t.transaction_date ASC, COALESCE(t.dealer_serial_no, 999999) ASC, t.transaction_number ASC
            """, (prefix,))
            return [dict(r) for r in cursor.fetchall()]

    def get_retention_status(self) -> Dict[str, Any]:
        """Calculates permanent multi-year storage metrics and database durability."""
        import os
        from datetime import datetime
        now = clock_now()
        current_year = now.year
        db_size_mb = 0.0
        if os.path.exists(self.db_path):
            db_size_mb = round(os.path.getsize(self.db_path) / (1024 * 1024), 2)

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM transactions")
            total_records = cursor.fetchone()[0]

            cursor.execute("SELECT MIN(transaction_date), MAX(transaction_date) FROM transactions")
            row = cursor.fetchone()
            oldest_date = row[0] if row and row[0] else now.strftime("%Y-%m-%d")
            newest_date = row[1] if row and row[1] else now.strftime("%Y-%m-%d")

            cursor.execute("SELECT DISTINCT substr(transaction_date, 1, 4) FROM transactions WHERE transaction_date IS NOT NULL ORDER BY 1")
            years = [r[0] for r in cursor.fetchall() if r[0]]
            if not years:
                years = [str(current_year)]

        return {
            'total_active_records': total_records,
            'current_year': current_year,
            'years_spanned': years,
            'oldest_record_date': oldest_date,
            'newest_record_date': newest_date,
            'database_size_mb': db_size_mb,
            'zero_deletion_guarantee': True,
            'policy': 'PERMANENT_MULTI_YEAR_LIFETIME_STORAGE'
        }

    def purge_old_data(self, archive_dir: str, operator: str = "OWNER") -> Dict[str, Any]:
        """Permanently disabled: records may never be erased.

        Kept as an explicit guard for older callers instead of silently doing
        nothing, so an accidental purge attempt is visible and audited.
        """
        raise ValueError(
            "Permanent retention is enabled: old ledger records cannot be purged. "
            "Nothing was deleted."
        )



    # ------------------------------------------------------------------
    # Permanent revision history helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _json_safe(value: Any) -> Any:
        if isinstance(value, Decimal):
            return str(value)
        if isinstance(value, (datetime, date)):
            return value.isoformat()
        if isinstance(value, sqlite3.Row):
            return {k: DatabaseManager._json_safe(value[k]) for k in value.keys()}
        if isinstance(value, dict):
            return {k: DatabaseManager._json_safe(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [DatabaseManager._json_safe(v) for v in value]
        return value

    def _snapshot_transaction(self, cursor: sqlite3.Cursor, transaction_id: str) -> Dict[str, Any]:
        """Returns a complete, JSON-safe snapshot of a transaction and its lines."""
        cursor.execute("SELECT * FROM transactions WHERE transaction_id = ?", (transaction_id,))
        header = cursor.fetchone()
        if not header:
            raise ValueError(f"Transaction {transaction_id} not found.")
        cursor.execute(
            "SELECT * FROM transaction_lines WHERE transaction_id = ? ORDER BY rowid ASC",
            (transaction_id,),
        )
        lines = [dict(r) for r in cursor.fetchall()]
        return self._json_safe({'transaction': dict(header), 'lines': lines})

    @staticmethod
    def _hash_payload(previous_hash: Optional[str], payload: Dict[str, Any]) -> str:
        canonical = json.dumps(payload, sort_keys=True, separators=(',', ':'), default=str)
        return hashlib.sha256(((previous_hash or '') + canonical).encode('utf-8')).hexdigest()

    def _record_revision(
        self,
        conn: sqlite3.Connection,
        transaction_id: str,
        action: str,
        actor: str,
        reason: str,
        before: Dict[str, Any],
        after: Dict[str, Any],
    ) -> str:
        """Appends a permanent before/after revision with a hash chain."""
        cursor = conn.cursor()
        cursor.execute(
            "SELECT COALESCE(MAX(revision_number), 0) FROM transaction_revisions WHERE transaction_id = ?",
            (transaction_id,),
        )
        rev_no = int(cursor.fetchone()[0]) + 1
        cursor.execute(
            "SELECT record_hash FROM transaction_revisions WHERE transaction_id = ? ORDER BY revision_number DESC LIMIT 1",
            (transaction_id,),
        )
        prev_row = cursor.fetchone()
        previous_hash = prev_row['record_hash'] if prev_row else None
        now = now_iso()
        revision_id = str(uuid.uuid4())
        payload = {
            'transaction_id': transaction_id,
            'revision_number': rev_no,
            'action': action,
            'actor': actor,
            'reason': reason or '',
            'created_at': now,
            'before': before,
            'after': after,
        }
        record_hash = self._hash_payload(previous_hash, payload)
        cursor.execute("""
        INSERT INTO transaction_revisions (
            revision_id, transaction_id, revision_number, action, actor, reason,
            before_json, after_json, created_at, previous_hash, record_hash
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            revision_id, transaction_id, rev_no, action, actor, reason or '',
            json.dumps(before, sort_keys=True, default=str, separators=(',', ':')),
            json.dumps(after, sort_keys=True, default=str, separators=(',', ':')),
            now, previous_hash, record_hash
        ))
        return revision_id

    def get_transaction_revisions(self, transaction_id: str) -> List[Dict[str, Any]]:
        """Returns the complete permanent change history for a transaction."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM transaction_revisions WHERE transaction_id = ? ORDER BY revision_number ASC",
                (transaction_id,),
            )
            result = []
            for row in cursor.fetchall():
                item = dict(row)
                try:
                    item['before'] = json.loads(item.pop('before_json'))
                    item['after'] = json.loads(item.pop('after_json'))
                except Exception:
                    pass
                if 'record_hash' in item:
                    item['after_hash'] = item['record_hash']
                result.append(item)
            return result

    def verify_audit_chain(self) -> Dict[str, Any]:
        """Recomputes the audit hash chain and reports the first broken link."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM audit_events ORDER BY rowid ASC")
            previous = None
            checked = 0
            for row in cursor.fetchall():
                payload = {
                    'event_id': row['event_id'],
                    'event_type': row['event_type'],
                    'entity_type': row['entity_type'],
                    'entity_id': row['entity_id'],
                    'actor': row['actor'],
                    'details': row['details'],
                    'created_at': row['created_at'],
                }
                expected = self._hash_payload(previous, payload)
                if row['record_hash'] and row['record_hash'] != expected:
                    return {
                        'valid': False,
                        'checked': checked,
                        'broken_event_id': row['event_id'],
                    }
                if row['record_hash']:
                    previous = row['record_hash']
                checked += 1
            return {'valid': True, 'checked': checked}

    def _log_audit(
        self,
        conn: sqlite3.Connection,
        event_type: str,
        entity_type: str,
        entity_id: str,
        details: str,
        actor: str = "SYSTEM",
    ):
        """Appends an audit event with the real actor and a SHA-256 hash chain."""
        eid = str(uuid.uuid4())
        now = now_iso()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT record_hash FROM audit_events WHERE record_hash IS NOT NULL ORDER BY rowid DESC LIMIT 1"
        )
        prev_row = cursor.fetchone()
        previous_hash = prev_row[0] if prev_row else None
        payload = {
            'event_id': eid,
            'event_type': event_type,
            'entity_type': entity_type,
            'entity_id': entity_id,
            'actor': actor,
            'details': details,
            'created_at': now,
        }
        record_hash = self._hash_payload(previous_hash, payload)
        conn.execute("""
        INSERT INTO audit_events (
            event_id, event_type, entity_type, entity_id, actor, details,
            created_at, previous_hash, record_hash
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (eid, event_type, entity_type, entity_id, actor, details, now, previous_hash, record_hash))

    # ------------------------------------------------------------------
    # Startup self-heal (integrity check, audit chain, journal replay)
    # ------------------------------------------------------------------
    def self_heal_on_startup(self, force_log: bool = False) -> Dict[str, Any]:
        """Runs integrity_check, verifies audit chain, and replays journal tail on divergence."""
        with self.get_connection() as conn:
            rows = conn.execute("PRAGMA integrity_check").fetchall()
            integrity_msgs = [str(r[0]) for r in rows] if rows else []
            integrity_ok = integrity_msgs == ['ok']

        chain_res = self.verify_audit_chain()
        chain_valid = bool(chain_res.get('valid', False))

        divergence_detected = False
        replayed_tx_ids: List[str] = []

        mirror = getattr(self, 'mirror', None)
        if mirror is not None and os.path.exists(mirror.journal_path):
            mirror._repair_partial_tail()
            # Collect latest snapshot per transaction from journal.jsonl
            latest_by_tx: Dict[str, Dict[str, Any]] = {}
            max_journal_audit_rowid = 0
            try:
                with open(mirror.journal_path, 'r', encoding='utf-8') as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            rec = json.loads(line)
                        except (ValueError, TypeError):
                            continue
                        arow = int(rec.get('audit_rowid') or 0)
                        if arow > max_journal_audit_rowid:
                            max_journal_audit_rowid = arow
                        tx_snap = rec.get('transaction')
                        if isinstance(tx_snap, dict) and isinstance(tx_snap.get('transaction'), dict):
                            tx_hdr = tx_snap['transaction']
                            tid = tx_hdr.get('transaction_id')
                            if tid:
                                latest_by_tx[tid] = {
                                    'audit_rowid': arow,
                                    'snapshot': tx_snap,
                                }
            except OSError as exc:
                logger.warning("Unable to inspect journal during startup self-heal: %s", exc)

            if latest_by_tx or max_journal_audit_rowid > 0:
                with self.get_connection() as conn:
                    cur = conn.cursor()
                    cur.execute("SELECT COALESCE(MAX(rowid), 0) FROM audit_events")
                    db_max_audit_rowid = int(cur.fetchone()[0] or 0)

                    to_replay: List[Dict[str, Any]] = []
                    for tid, entry in latest_by_tx.items():
                        snap = entry['snapshot']
                        hdr = snap['transaction']
                        j_ver = int(hdr.get('row_version') or 1)
                        cur.execute(
                            "SELECT row_version, bill_status, total_amount FROM transactions WHERE transaction_id = ?",
                            (tid,),
                        )
                        db_row = cur.fetchone()
                        if db_row is None:
                            divergence_detected = True
                            to_replay.append(snap)
                        else:
                            db_ver = int(db_row['row_version'] or 1)
                            if j_ver > db_ver or (
                                entry['audit_rowid'] > db_max_audit_rowid
                                and (
                                    db_row['bill_status'] != hdr.get('bill_status')
                                    or abs(float(db_row['total_amount'] or 0) - float(hdr.get('total_amount') or 0)) > 0.001
                                )
                            ):
                                divergence_detected = True
                                to_replay.append(snap)

                    if max_journal_audit_rowid > db_max_audit_rowid and not to_replay:
                        divergence_detected = True

                    if to_replay:
                        def replay_work(wconn: sqlite3.Connection):
                            wcur = wconn.cursor()
                            for snap in to_replay:
                                hdr = snap['transaction']
                                lines = snap.get('lines') or []
                                tid = hdr['transaction_id']

                                # Ensure foreign-key master rows exist
                                cid = hdr.get('customer_id')
                                if cid:
                                    wcur.execute("SELECT 1 FROM customers WHERE customer_id = ?", (cid,))
                                    if not wcur.fetchone():
                                        wcur.execute(
                                            "INSERT INTO customers (customer_id, customer_name, location, phone, created_at) "
                                            "VALUES (?, ?, '', '', ?)",
                                            (cid, hdr.get('party_name_snapshot') or 'RECOVERED CUSTOMER', hdr.get('created_at') or now_iso()),
                                        )
                                did = hdr.get('dealer_id')
                                if did:
                                    wcur.execute("SELECT 1 FROM dealers WHERE dealer_id = ?", (did,))
                                    if not wcur.fetchone():
                                        wcur.execute(
                                            "INSERT INTO dealers (dealer_id, dealer_name, location, phone, created_at) "
                                            "VALUES (?, ?, 'Hosur', '', ?)",
                                            (did, hdr.get('party_name_snapshot') or 'RECOVERED DEALER', hdr.get('created_at') or now_iso()),
                                        )

                                wcur.execute("""
                                INSERT OR REPLACE INTO transactions (
                                    transaction_id, transaction_number, dealer_serial_no, transaction_date,
                                    party_type, customer_id, dealer_id, party_name_snapshot, billing_period_id,
                                    payment_type, bill_status, total_amount, acknowledged_at, acknowledged_by,
                                    settled_at, created_by, created_at, row_version
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """, (
                                    tid, hdr.get('transaction_number'), hdr.get('dealer_serial_no'),
                                    hdr.get('transaction_date'), hdr.get('party_type', 'DEALER'),
                                    cid, did, hdr.get('party_name_snapshot', 'DEALER'),
                                    hdr.get('billing_period_id', ''), hdr.get('payment_type', 'CREDIT'),
                                    hdr.get('bill_status', 'PENDING'), float(hdr.get('total_amount') or 0),
                                    hdr.get('acknowledged_at'), hdr.get('acknowledged_by'),
                                    hdr.get('settled_at'), hdr.get('created_by', 'SELF_HEAL'),
                                    hdr.get('created_at') or now_iso(), int(hdr.get('row_version') or 1),
                                ))

                                for ln in lines:
                                    fid = ln.get('flower_id')
                                    if fid:
                                        wcur.execute("SELECT 1 FROM flower_varieties WHERE flower_id = ?", (fid,))
                                        if not wcur.fetchone():
                                            wcur.execute(
                                                "INSERT INTO flower_varieties (flower_id, flower_name, print_code, unit, created_at) "
                                                "VALUES (?, ?, ?, ?, ?)",
                                                (fid, ln.get('flower_name_snapshot') or 'Flower',
                                                 ln.get('print_code_snapshot') or 'F',
                                                 ln.get('unit_snapshot') or 'kg',
                                                 hdr.get('created_at') or now_iso()),
                                            )
                                    wcur.execute("""
                                    INSERT OR REPLACE INTO transaction_lines (
                                        line_id, transaction_id, flower_id, flower_name_snapshot,
                                        print_code_snapshot, unit_snapshot, original_quantity,
                                        reduction_quantity, billable_quantity, rate_per_unit,
                                        amount, calculation_policy, row_version
                                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                    """, (
                                        ln['line_id'], tid, fid,
                                        ln.get('flower_name_snapshot', 'Flower'),
                                        ln.get('print_code_snapshot'),
                                        ln.get('unit_snapshot', 'kg'),
                                        float(ln.get('original_quantity') or 0),
                                        float(ln.get('reduction_quantity') or 0),
                                        float(ln.get('billable_quantity') or 0),
                                        float(ln.get('rate_per_unit') or 0),
                                        float(ln.get('amount') or 0),
                                        ln.get('calculation_policy', 'WHOLE_10KG_BLOCK_FLOOR_V1'),
                                        int(ln.get('row_version') or 1),
                                    ))
                                replayed_tx_ids.append(tid)

                        self._run_write(replay_work)

        result = {
            'integrity_ok': integrity_ok,
            'integrity_details': '; '.join(integrity_msgs),
            'audit_chain_valid': chain_valid,
            'audit_chain_checked': chain_res.get('checked', 0),
            'divergence_detected': divergence_detected,
            'replayed_count': len(replayed_tx_ids),
            'replayed_transaction_ids': replayed_tx_ids,
        }

        with self.get_connection() as conn:
            existing_heal = conn.execute(
                "SELECT COUNT(*) FROM audit_events WHERE event_type = 'STARTUP_SELF_HEAL'"
            ).fetchone()[0]

        should_log = force_log or divergence_detected or (not integrity_ok) or (not chain_valid) or (existing_heal == 0)
        if should_log:
            def log_heal(conn: sqlite3.Connection):
                self._log_audit(
                    conn,
                    "STARTUP_SELF_HEAL",
                    "SYSTEM",
                    self.db_id,
                    json.dumps(result, sort_keys=True),
                    actor="SELF_HEAL",
                )
            self._run_write(log_heal)

        return result

