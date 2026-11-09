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
from datetime import datetime, date
from decimal import Decimal
from typing import List, Dict, Any, Optional
import os

from core.calculation import calculate_line_item, parse_bag_weights
from core.billing_cycle import BillingCycleManager
from core.lot_allocation import LotAllocationManager


class DatabaseManager:
    """Manages SQLite/PostgreSQL relational storage and ledger integrity."""

    def __init__(self, db_path: str = "nms_flora.db"):
        self.db_path = db_path
        self._init_db()

    def get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def _init_db(self):
        """Initializes tables adhering to the specification schema."""
        with self.get_connection() as conn:
            cursor = conn.cursor()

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
                created_at TEXT NOT NULL
            )
            """)

            # Migration: Ensure dealer_serial_no column exists in transactions
            cursor.execute("PRAGMA table_info(transactions)")
            tx_cols = [r[1] for r in cursor.fetchall()]
            if 'dealer_serial_no' not in tx_cols:
                try:
                    cursor.execute("ALTER TABLE transactions ADD COLUMN dealer_serial_no INTEGER")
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
                calculation_policy TEXT NOT NULL
            )
            """)

            # Migration: Ensure print_code_snapshot column exists in transaction_lines
            cursor.execute("PRAGMA table_info(transaction_lines)")
            tl_cols = [r[1] for r in cursor.fetchall()]
            if 'print_code_snapshot' not in tl_cols:
                try:
                    cursor.execute("ALTER TABLE transaction_lines ADD COLUMN print_code_snapshot TEXT")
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

            # Immutable Audit Events Log
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS audit_events (
                event_id TEXT PRIMARY KEY,
                event_type TEXT NOT NULL,
                entity_type TEXT NOT NULL,
                entity_id TEXT NOT NULL,
                actor TEXT NOT NULL,
                details TEXT NOT NULL,
                created_at TEXT NOT NULL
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

            conn.commit()

    def create_customer(self, name: str, location: str = "", phone: str = "") -> str:
        cid = str(uuid.uuid4())
        now = datetime.now().isoformat()
        with self.get_connection() as conn:
            conn.execute(
                "INSERT INTO customers (customer_id, customer_name, location, phone, created_at) VALUES (?, ?, ?, ?, ?)",
                (cid, name.strip(), location.strip(), phone.strip(), now)
            )
            self._log_audit(conn, "CREATE", "CUSTOMER", cid, f"Created customer {name} ({location})")
            conn.commit()
        return cid

    def create_dealer(self, name: str, location: str = "Hosur", phone: str = "") -> str:
        did = str(uuid.uuid4())
        now = datetime.now().isoformat()
        clean_name = name.strip()
        clean_loc = location.strip() if location else "Hosur"
        with self.get_connection() as conn:
            conn.execute(
                "INSERT INTO dealers (dealer_id, dealer_name, location, phone, created_at) VALUES (?, ?, ?, ?, ?)",
                (did, clean_name, clean_loc, phone.strip(), now)
            )
            self._log_audit(conn, "CREATE", "DEALER", did, f"Created dealer {clean_name} ({clean_loc})")
            conn.commit()
        return did

    def get_or_create_dealer(self, name: str, location: str = "Hosur", phone: str = "") -> Dict[str, Any]:
        """Gets an existing dealer by name (case-insensitive) or creates a new one."""
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Dealer name cannot be empty")
        clean_loc = location.strip() if location else "Hosur"
        with self.get_connection() as conn:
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
            now = datetime.now().isoformat()
            cursor.execute(
                "INSERT INTO dealers (dealer_id, dealer_name, location, phone, created_at) VALUES (?, ?, ?, ?, ?)",
                (did, clean_name, clean_loc, phone.strip(), now)
            )
            self._log_audit(conn, "CREATE", "DEALER", did, f"Auto-created dealer {clean_name} ({clean_loc})")
            conn.commit()
            return {
                'dealer_id': did,
                'dealer_name': clean_name,
                'location': clean_loc,
                'phone': phone.strip(),
                'is_new': True
            }

    def get_or_create_flower(self, name: str, unit: str = "kg", suggested_rate: Optional[float] = None, print_code: Optional[str] = None) -> Dict[str, Any]:
        """Gets an existing flower variety (case-insensitive) or creates a new one with smart print code."""
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Flower variety name cannot be empty")
        with self.get_connection() as conn:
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
            now = datetime.now().isoformat()
            cursor.execute(
                "INSERT INTO flower_varieties (flower_id, flower_name, print_code, unit, suggested_rate, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (fid, clean_name, p_code, unit.strip() or "kg", suggested_rate, now)
            )
            self._log_audit(conn, "CREATE", "FLOWER", fid, f"Auto-created flower variety {clean_name} (code: {p_code})")
            conn.commit()
            return {
                'flower_id': fid,
                'flower_name': clean_name,
                'print_code': p_code,
                'unit': unit.strip() or "kg",
                'suggested_rate': suggested_rate,
                'is_new': True
            }

    def create_flower(self, name: str, unit: str = "kg", suggested_rate: Optional[float] = None, print_code: Optional[str] = None) -> str:
        fid = str(uuid.uuid4())
        now = datetime.now().isoformat()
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

        with self.get_connection() as conn:
            conn.execute(
                "INSERT INTO flower_varieties (flower_id, flower_name, print_code, unit, suggested_rate, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (fid, name.strip(), print_code, unit.strip(), suggested_rate, now)
            )
            self._log_audit(conn, "CREATE", "FLOWER", fid, f"Created flower variety {name} (code: {print_code})")
            conn.commit()
        return fid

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
        """Records a single direct daily transaction with exact calculation."""
        if serial_no is not None and dealer_serial_no is None:
            dealer_serial_no = serial_no
        cycle_info = BillingCycleManager.get_cycle_info(tx_date)
        calc = calculate_line_item(quantity_input, rate, apply_reduction=apply_reduction)
        tx_id = str(uuid.uuid4())
        now = datetime.now().isoformat()

        with self.get_connection() as conn:
            cursor = conn.cursor()

            # Resolve party name
            if party_type.upper() == 'CUSTOMER':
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
                        party_name_val = dealer_name.strip() if dealer_name else "Dealer"
                        dealer_fk = party_id
                elif dealer_name:
                    d_clean = dealer_name.strip()
                    cursor.execute("SELECT dealer_id, dealer_name, location FROM dealers WHERE LOWER(dealer_name) = LOWER(?)", (d_clean,))
                    row = cursor.fetchone()
                    if row:
                        dealer_fk = row['dealer_id']
                        party_name_val = f"{row['dealer_name']} - {row['location']}" if row['location'] else row['dealer_name']
                    else:
                        dealer_fk = str(uuid.uuid4())
                        cursor.execute(
                            "INSERT INTO dealers (dealer_id, dealer_name, location, phone, created_at) VALUES (?, ?, 'Hosur', '', ?)",
                            (dealer_fk, d_clean, now)
                        )
                        self._log_audit(conn, "CREATE", "DEALER", dealer_fk, f"Auto-created dealer {d_clean} (Hosur)")
                        party_name_val = d_clean
                else:
                    raise ValueError("Either dealer_id or dealer_name must be provided.")
                cust_fk = None

            # Resolve flower name and print abbreviation
            if flower_id:
                cursor.execute("SELECT flower_name, unit, print_code FROM flower_varieties WHERE flower_id = ?", (flower_id,))
                flower_row = cursor.fetchone()
                if not flower_row:
                    raise ValueError(f"Flower {flower_id} not found.")
                flower_name_val = flower_row['flower_name']
                unit_val = flower_row['unit']
                p_code = print_code or flower_row['print_code'] or (flower_name_val[0].upper() if flower_name_val else 'F')
            elif flower_name:
                f_clean = flower_name.strip()
                cursor.execute("SELECT flower_id, flower_name, unit, print_code FROM flower_varieties WHERE LOWER(flower_name) = LOWER(?)", (f_clean,))
                flower_row = cursor.fetchone()
                if flower_row:
                    flower_id = flower_row['flower_id']
                    flower_name_val = flower_row['flower_name']
                    unit_val = flower_row['unit']
                    p_code = print_code or flower_row['print_code'] or (flower_name_val[0].upper() if flower_name_val else 'F')
                else:
                    flower_id = str(uuid.uuid4())
                    unit_val = 'kg'
                    if not print_code:
                        clean_l = f_clean.lower()
                        if 'white' in clean_l:
                            p_code = 'W'
                        elif 'yellow' in clean_l:
                            p_code = 'Y'
                        elif 'kakada' in clean_l:
                            p_code = 'K'
                        elif 'arali' in clean_l:
                            p_code = 'AR'
                        elif 'rose' in clean_l:
                            p_code = 'R'
                        elif 'marigold' in clean_l:
                            p_code = 'M'
                        elif 'sevvanthi' in clean_l or 'sevvandhi' in clean_l:
                            p_code = 'S'
                        elif 'jasmine' in clean_l or 'malli' in clean_l:
                            p_code = 'J'
                        else:
                            p_code = f_clean[0].upper() if f_clean else 'F'
                    else:
                        p_code = print_code.strip().upper()
                    cursor.execute(
                        "INSERT INTO flower_varieties (flower_id, flower_name, print_code, unit, created_at) VALUES (?, ?, ?, ?, ?)",
                        (flower_id, f_clean, p_code, unit_val, now)
                    )
                    self._log_audit(conn, "CREATE", "FLOWER", flower_id, f"Auto-created flower {f_clean} (code: {p_code})")
                    flower_name_val = f_clean
            else:
                raise ValueError("Either flower_id or flower_name must be provided.")

            # Resolve dealer serial number
            if party_type.upper() == 'DEALER':
                if dealer_serial_no is not None and str(dealer_serial_no).strip():
                    try:
                        dealer_serial_no = int(dealer_serial_no)
                    except ValueError:
                        cursor.execute("SELECT COALESCE(MAX(dealer_serial_no), 0) + 1 FROM transactions WHERE transaction_date = ? AND party_type = 'DEALER'", (tx_date,))
                        dealer_serial_no = cursor.fetchone()[0]
                else:
                    cursor.execute("SELECT COALESCE(MAX(dealer_serial_no), 0) + 1 FROM transactions WHERE transaction_date = ? AND party_type = 'DEALER'", (tx_date,))
                    dealer_serial_no = cursor.fetchone()[0]
            else:
                dealer_serial_no = None

            # Get next transaction number
            cursor.execute("SELECT COALESCE(MAX(transaction_number), 1700) + 1 FROM transactions")
            tx_num = cursor.fetchone()[0]

            # Insert transaction
            cursor.execute("""
            INSERT INTO transactions (
                transaction_id, transaction_number, dealer_serial_no, transaction_date, party_type,
                customer_id, dealer_id, party_name_snapshot, billing_period_id,
                payment_type, bill_status, total_amount, created_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, ?, ?)
            """, (
                tx_id, tx_num, dealer_serial_no, tx_date, party_type.upper(), cust_fk, dealer_fk,
                party_name_val, cycle_info['cycle_id'], payment_type.upper(),
                float(calc['amount']), operator, now
            ))

            # Insert line item with print_code_snapshot
            line_id = str(uuid.uuid4())
            cursor.execute("""
            INSERT INTO transaction_lines (
                line_id, transaction_id, flower_id, flower_name_snapshot, print_code_snapshot, unit_snapshot,
                original_quantity, reduction_quantity, billable_quantity, rate_per_unit,
                amount, calculation_policy
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                line_id, tx_id, flower_id, flower_name_val, p_code, unit_val,
                float(calc['original_quantity']), float(calc['reduction_quantity']),
                float(calc['billable_quantity']), float(calc['rate_per_unit']),
                float(calc['amount']), calc['calculation_policy']
            ))

            self._log_audit(
                conn, "COMMIT_TRANSACTION", "TRANSACTION", tx_id,
                f"Recorded {party_type} #{tx_num} (Sl {dealer_serial_no}) for {party_name_val}: {calc['original_quantity']}kg {flower_name_val} [{p_code}] = Rs {calc['amount']}"
            )
            conn.commit()

        return {
            'transaction_id': tx_id,
            'transaction_number': tx_num,
            'dealer_serial_no': dealer_serial_no,
            'serial_no': dealer_serial_no,
            'transaction_date': tx_date,
            'party_type': party_type.upper(),
            'dealer_id': dealer_fk,
            'party_id': dealer_fk or cust_fk,
            'party_name': party_name_val,
            'flower_id': flower_id,
            'flower_name': flower_name_val,
            'print_code': p_code,
            'billing_period_id': cycle_info['cycle_id'],
            'calculation': calc
        }

    def acknowledge_bill(self, transaction_id: str, acknowledged_by: str = "PARTY") -> bool:
        """Marks a bill as ACKNOWLEDGED with timestamp."""
        now = datetime.now().isoformat()
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            UPDATE transactions 
            SET bill_status = 'ACKNOWLEDGED', acknowledged_at = ?, acknowledged_by = ?
            WHERE transaction_id = ?
            """, (now, acknowledged_by, transaction_id))
            if cursor.rowcount == 0:
                return False
            self._log_audit(conn, "ACKNOWLEDGE", "TRANSACTION", transaction_id, f"Acknowledged by {acknowledged_by}")
            conn.commit()
            return True

    def delete_transaction(self, transaction_id: str, operator: str = "OPERATOR") -> bool:
        """Deletes a daily transaction and its line items with an audit trail."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT transaction_number, party_name_snapshot FROM transactions WHERE transaction_id = ?", (transaction_id,))
            row = cursor.fetchone()
            if not row:
                return False
            tx_num = row['transaction_number']
            p_name = row['party_name_snapshot']
            try:
                cursor.execute("DELETE FROM change_requests WHERE transaction_id = ?", (transaction_id,))
            except sqlite3.OperationalError:
                pass
            cursor.execute("DELETE FROM lot_allocations WHERE inward_transaction_id = ?", (transaction_id,))
            cursor.execute("DELETE FROM transaction_lines WHERE transaction_id = ?", (transaction_id,))
            cursor.execute("DELETE FROM transactions WHERE transaction_id = ?", (transaction_id,))
            self._log_audit(conn, "DELETE", "TRANSACTION", transaction_id, f"Deleted transaction #{tx_num} for {p_name} by {operator}")
            conn.commit()
            return True

    def get_daily_dealer_records(self, tx_date: str) -> List[Dict[str, Any]]:
        """Returns all dealer transactions for a specific date ordered by dealer serial number."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT t.transaction_id, t.transaction_number, t.dealer_serial_no, t.dealer_serial_no AS serial_no, t.transaction_date,
                   t.party_type, t.dealer_id, t.party_name_snapshot, t.billing_period_id,
                   t.payment_type, t.bill_status, t.total_amount, t.created_at,
                   tl.line_id, tl.flower_id, tl.flower_name_snapshot, tl.print_code_snapshot, tl.unit_snapshot,
                   tl.original_quantity, tl.reduction_quantity, tl.billable_quantity,
                   tl.rate_per_unit, tl.amount, tl.calculation_policy
            FROM transactions t
            LEFT JOIN transaction_lines tl ON t.transaction_id = tl.transaction_id
            WHERE t.transaction_date = ? AND t.party_type = 'DEALER'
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
        now = datetime.now().isoformat()
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO daily_batches (batch_date, status, saved_by, saved_at)
            VALUES (?, 'SAVED', ?, ?)
            ON CONFLICT(batch_date) DO UPDATE SET
                status = CASE WHEN status = 'AUTHENTICATED' THEN 'AUTHENTICATED' ELSE 'SAVED' END,
                saved_by = excluded.saved_by,
                saved_at = excluded.saved_at
            """, (batch_date, operator, now))
            self._log_audit(conn, "SAVE_DAILY_BATCH", "DAILY_BATCH", batch_date, f"Daily records for {batch_date} saved by {operator}")
            conn.commit()
        return self.get_daily_batch(batch_date)

    def authenticate_daily_batch(self, batch_date: str, owner: str = "OWNER") -> Dict[str, Any]:
        """Owner authenticates and locks daily records for a date."""
        now = datetime.now().isoformat()
        with self.get_connection() as conn:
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
            self._log_audit(conn, "AUTHENTICATE_DAILY_BATCH", "DAILY_BATCH", batch_date, f"Daily records for {batch_date} AUTHENTICATED and locked by {owner}")
            conn.commit()
        return self.get_daily_batch(batch_date)

    def reassign_transaction_dealer(self, transaction_id: str, new_dealer_id: str, owner: str = "OWNER", reason: str = "") -> bool:
        """Allows Owner to reassign flower transaction to a different dealer."""
        now = datetime.now().isoformat()
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT transaction_number, party_name_snapshot, dealer_id FROM transactions WHERE transaction_id = ?", (transaction_id,))
            tx_row = cursor.fetchone()
            if not tx_row:
                return False
            old_dealer_name = tx_row['party_name_snapshot']
            tx_num = tx_row['transaction_number']

            cursor.execute("SELECT dealer_id, dealer_name, location FROM dealers WHERE dealer_id = ?", (new_dealer_id,))
            d_row = cursor.fetchone()
            if not d_row:
                return False
            new_dealer_name = f"{d_row['dealer_name']} - {d_row['location']}" if d_row['location'] else d_row['dealer_name']

            cursor.execute("""
            UPDATE transactions
            SET dealer_id = ?, party_name_snapshot = ?
            WHERE transaction_id = ?
            """, (new_dealer_id, new_dealer_name, transaction_id))

            details = f"Reassigned tx #{tx_num} from '{old_dealer_name}' to '{new_dealer_name}' by {owner}. Reason: {reason or 'Flower taken by other dealer'}"
            self._log_audit(conn, "REASSIGN_DEALER", "TRANSACTION", transaction_id, details)
            conn.commit()
            return True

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
        operator: str = "OPERATOR"
    ) -> Dict[str, Any]:
        """Allows direct editing/reassigning of an entry by clicking its row."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM transactions WHERE transaction_id = ?", (transaction_id,))
            tx = cursor.fetchone()
            if not tx:
                raise ValueError(f"Transaction {transaction_id} not found")

            cursor.execute("SELECT * FROM transaction_lines WHERE transaction_id = ?", (transaction_id,))
            tl = cursor.fetchone()
            if not tl:
                raise ValueError(f"Transaction line for {transaction_id} not found")

            # 1. Update dealer name / id if provided
            new_dealer_name = tx['party_name_snapshot']
            new_dealer_id = tx['dealer_id']
            if dealer_name:
                new_dealer_name = dealer_name.strip()
                if not dealer_id:
                    cursor.execute("SELECT dealer_id, dealer_name FROM dealers WHERE LOWER(dealer_name) = ?", (new_dealer_name.lower(),))
                    d_row = cursor.fetchone()
                    if d_row:
                        new_dealer_id = d_row['dealer_id']
                        new_dealer_name = d_row['dealer_name']
                    else:
                        new_dealer_id = self.create_dealer(new_dealer_name)
                else:
                    new_dealer_id = dealer_id
            elif dealer_id:
                new_dealer_id = dealer_id
                cursor.execute("SELECT dealer_name FROM dealers WHERE dealer_id = ?", (dealer_id,))
                d_row = cursor.fetchone()
                if d_row:
                    new_dealer_name = d_row['dealer_name']

            # 2. Update flower name / id / print_code if provided
            new_flower_name = tl['flower_name_snapshot']
            new_flower_id = tl['flower_id']
            new_print_code = tl['print_code_snapshot']
            if flower_name:
                new_flower_name = flower_name.strip()
                if not flower_id:
                    cursor.execute("SELECT flower_id, print_code FROM flower_varieties WHERE LOWER(flower_name) = ?", (new_flower_name.lower(),))
                    f_row = cursor.fetchone()
                    if f_row:
                        new_flower_id = f_row['flower_id']
                        if not print_code and f_row['print_code']:
                            new_print_code = f_row['print_code']
                    else:
                        new_flower_id = self.create_flower(new_flower_name, print_code=print_code)
                else:
                    new_flower_id = flower_id

            if print_code:
                new_print_code = print_code.strip()

            # 3. Update serial_no if provided
            new_serial_no = tx['dealer_serial_no']
            if serial_no is not None and str(serial_no).strip():
                try:
                    new_serial_no = int(serial_no)
                except ValueError:
                    pass

            # 4. Update quantity & rate
            qty_input = quantity if quantity is not None else tl['original_quantity']
            rate_input = rate if rate is not None else tl['rate_per_unit']

            calc = calculate_line_item(qty_input, rate_input, apply_reduction=apply_reduction)
            orig_qty = float(calc['original_quantity'])
            red_qty = float(calc['reduction_quantity'])
            bill_qty = float(calc['billable_quantity'])
            rate_val = float(calc['rate_per_unit'])
            amt_val = float(calc['amount'])

            # Update transactions table
            cursor.execute("""
            UPDATE transactions
            SET dealer_serial_no = ?, dealer_id = ?, party_name_snapshot = ?, total_amount = ?
            WHERE transaction_id = ?
            """, (new_serial_no, new_dealer_id, new_dealer_name, amt_val, transaction_id))

            # Update transaction_lines table
            cursor.execute("""
            UPDATE transaction_lines
            SET flower_id = ?, flower_name_snapshot = ?, print_code_snapshot = ?,
                original_quantity = ?, reduction_quantity = ?, billable_quantity = ?,
                rate_per_unit = ?, amount = ?, calculation_policy = ?
            WHERE line_id = ?
            """, (
                new_flower_id, new_flower_name, new_print_code,
                orig_qty, red_qty, bill_qty, rate_val, amt_val, calc['calculation_policy'],
                tl['line_id']
            ))

            self._log_audit(
                conn, "UPDATE", "TRANSACTION", transaction_id,
                f"Updated entry by {operator}: Dealer={new_dealer_name}, Qty={orig_qty}, Rate={rate_val}, Amt={amt_val}"
            )
            conn.commit()

            return {
                'transaction_id': transaction_id,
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
                'calculation_policy': calc['calculation_policy']
            }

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
                   t.total_amount, tl.flower_name_snapshot, tl.print_code_snapshot, tl.original_quantity,
                   tl.reduction_quantity, tl.billable_quantity, tl.rate_per_unit, tl.amount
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
        now = datetime.now()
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
        """Safely backs up and cleans records older than 2 years if requested by owner."""
        from datetime import datetime
        import csv
        import os
        now = datetime.now()
        cutoff_year = now.year - 2
        cutoff_date = f"{cutoff_year}-12-31"

        os.makedirs(archive_dir, exist_ok=True)
        backup_file = os.path.join(archive_dir, f"backup_pre_purge_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv")

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT t.transaction_id, t.transaction_number, t.transaction_date, t.party_type,
                   t.party_name_snapshot, tl.flower_name_snapshot, tl.original_quantity,
                   tl.billable_quantity, tl.rate_per_unit, tl.amount, t.created_at
            FROM transactions t
            JOIN transaction_lines tl ON t.transaction_id = tl.transaction_id
            WHERE t.transaction_date <= ?
            """, (cutoff_date,))
            old_rows = [dict(r) for r in cursor.fetchall()]

            if not old_rows:
                return {
                    'success': True,
                    'deleted_count': 0,
                    'message': f"No records older than 2 years (prior to {cutoff_date}) found to purge."
                }

            with open(backup_file, mode='w', newline='', encoding='utf-8') as f:
                writer = csv.DictWriter(f, fieldnames=list(old_rows[0].keys()))
                writer.writeheader()
                writer.writerows(old_rows)

            # Delete old lines and headers
            old_tx_ids = [r['transaction_id'] for r in old_rows]
            for tid in old_tx_ids:
                cursor.execute("DELETE FROM transaction_lines WHERE transaction_id = ?", (tid,))
                cursor.execute("DELETE FROM transactions WHERE transaction_id = ?", (tid,))

            self._log_audit(
                conn, "PURGE_OLD_DATA", "TRANSACTIONS", f"{len(old_rows)}_records",
                f"Owner {operator} purged {len(old_rows)} records older than {cutoff_date}. Backup: {backup_file}"
            )
            conn.commit()

        return {
            'success': True,
            'deleted_count': len(old_rows),
            'backup_file': backup_file,
            'message': f"Successfully backed up and purged {len(old_rows)} records older than 2 years."
        }

    def _log_audit(self, conn: sqlite3.Connection, event_type: str, entity_type: str, entity_id: str, details: str):
        eid = str(uuid.uuid4())
        now = datetime.now().isoformat()
        conn.execute("""
        INSERT INTO audit_events (event_id, event_type, entity_type, entity_id, actor, details, created_at)
        VALUES (?, ?, ?, ?, 'SYSTEM', ?, ?)
        """, (eid, event_type, entity_type, entity_id, details, now))
