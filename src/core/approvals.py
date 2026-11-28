"""
NMS Flora - Owner Approval & Change Request Workflow
Implements:
1. Two-party authorization: data entry operators submit change requests; the Owner approves.
2. Committed values are never silently overwritten; every approval appends a
   permanent before/after revision to the transaction history.
3. Upon Owner approval, values are recalculated with the strict 10-kg block rule
   and the header total is always the sum of all its lines.
4. Preserves old and new values, requester, approver, reason, and timestamps.
"""

import uuid
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Dict, Any, List, Optional

from core.calculation import calculate_line_item
from core.clock import now_iso


class ApprovalManager:
    """Manages change requests, the owner review queue, and audited ledger updates."""

    ALLOWED_FIELDS = ('rate_per_unit', 'original_quantity', 'flower_id', 'payment_type')

    def __init__(self, db_manager):
        self.db = db_manager
        self._init_table()

    def _init_table(self):
        with self.db.get_connection() as conn:
            conn.execute("""
            CREATE TABLE IF NOT EXISTS change_requests (
                request_id TEXT PRIMARY KEY,
                transaction_id TEXT NOT NULL REFERENCES transactions(transaction_id),
                line_id TEXT REFERENCES transaction_lines(line_id),
                field_name TEXT NOT NULL,
                old_value TEXT NOT NULL,
                proposed_value TEXT NOT NULL,
                reason TEXT NOT NULL,
                requested_by TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'PENDING' CHECK(status IN ('PENDING', 'APPROVED', 'REJECTED')),
                approver TEXT,
                approver_comments TEXT,
                decision_at TEXT,
                created_at TEXT NOT NULL
            )
            """)
            conn.commit()

    @staticmethod
    def _normalise(field: str, value: Any) -> str:
        """Normalises a value so stale-value checks compare like with like."""
        if field in ('rate_per_unit', 'original_quantity'):
            try:
                dec = Decimal(str(value)).normalize()
                return format(dec, 'f')
            except (InvalidOperation, TypeError, ValueError):
                raise ValueError(f"'{value}' is not a valid number for {field}.")
        if field == 'payment_type':
            val = str(value).upper().strip()
            if val not in ('CASH', 'CREDIT'):
                raise ValueError("payment_type must be CASH or CREDIT.")
            return val
        return str(value).strip()

    def submit_change_request(
        self,
        transaction_id: str,
        field_name: str,
        proposed_value: str,
        reason: str,
        requested_by: str = "OPERATOR",
        line_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Submits a proposed modification for owner authorization."""
        if not reason or len(reason.strip()) < 3:
            raise ValueError("A clear reason (at least 3 characters) is required for change requests.")

        field = str(field_name).strip()
        if field not in self.ALLOWED_FIELDS:
            raise ValueError(
                f"Field '{field}' cannot be changed. Allowed fields: {self.ALLOWED_FIELDS}"
            )

        normalised = self._normalise(field, proposed_value)
        if field == 'original_quantity' and Decimal(normalised) <= 0:
            raise ValueError("original_quantity must be greater than zero.")
        if field == 'rate_per_unit' and Decimal(normalised) < 0:
            raise ValueError("rate_per_unit cannot be negative.")

        def work(conn):
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM transactions WHERE transaction_id = ?", (transaction_id,)
            )
            tx = cursor.fetchone()
            if not tx:
                raise ValueError(f"Transaction {transaction_id} not found.")
            if tx['bill_status'] == 'CANCELLED':
                raise ValueError("Voided transactions cannot be changed. Submit a new entry instead.")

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
            line = cursor.fetchone()
            if not line:
                raise ValueError(f"Transaction line for {transaction_id} not found.")

            if field == 'payment_type':
                old_value = str(tx['payment_type'] or '')
            else:
                old_value = str(line[field] if line[field] is not None else '')

            if field == 'flower_id':
                cursor.execute(
                    "SELECT flower_id FROM flower_varieties WHERE flower_id = ?", (normalised,)
                )
                if not cursor.fetchone():
                    raise ValueError(f"Flower {normalised} not found.")

            # Avoid queuing a no-op request.
            if self._normalise(field, old_value) == normalised:
                raise ValueError(f"{field} is already '{normalised}'; nothing to change.")

            req_id = str(uuid.uuid4())
            now = now_iso()
            cursor.execute("""
            INSERT INTO change_requests (
                request_id, transaction_id, line_id, field_name, old_value,
                proposed_value, reason, requested_by, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?)
            """, (
                req_id, transaction_id, line['line_id'], field, old_value,
                normalised, reason.strip(), requested_by, now,
            ))

            self.db._log_audit(
                conn, "CHANGE_REQUEST_SUBMITTED", "TRANSACTION", transaction_id,
                f"Request #{req_id} by {requested_by}: change {field} from "
                f"{old_value} to {normalised}. Reason: {reason.strip()}",
                actor=requested_by,
            )
            return {
                'request_id': req_id,
                'transaction_id': transaction_id,
                'line_id': line['line_id'],
                'field_name': field,
                'old_value': old_value,
                'proposed_value': normalised,
                'status': 'PENDING',
            }

        return self.db._run_write(work)

    def get_pending_requests(self) -> List[Dict[str, Any]]:
        """Returns all change requests pending owner review."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT cr.*, t.transaction_number, t.party_type, t.party_name_snapshot,
                   t.transaction_date, t.bill_status,
                   tl.flower_name_snapshot, tl.print_code_snapshot
            FROM change_requests cr
            JOIN transactions t ON cr.transaction_id = t.transaction_id
            LEFT JOIN transaction_lines tl ON cr.line_id = tl.line_id
            WHERE cr.status = 'PENDING'
            ORDER BY cr.created_at ASC
            """)
            return [dict(r) for r in cursor.fetchall()]

    def review_request(
        self,
        request_id: str,
        decision: str,
        approver: str = "OWNER",
        comments: str = ""
    ) -> Dict[str, Any]:
        """Processes Owner approval or rejection."""
        dec = decision.upper().strip()
        if dec not in ('APPROVED', 'REJECTED'):
            raise ValueError("Decision must be either APPROVED or REJECTED.")

        now = now_iso()

        def work(conn):
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM change_requests WHERE request_id = ?", (request_id,))
            req = cursor.fetchone()
            if not req:
                raise ValueError(f"Change request {request_id} not found.")
            if req['status'] != 'PENDING':
                raise ValueError(f"Change request {request_id} has already been {req['status']}.")

            tx_id = req['transaction_id']
            line_id = req['line_id']
            field = req['field_name']
            new_val = req['proposed_value']

            if dec == 'REJECTED':
                cursor.execute("""
                UPDATE change_requests
                SET status = 'REJECTED', approver = ?, approver_comments = ?, decision_at = ?
                WHERE request_id = ?
                """, (approver, comments, now, request_id))
                self.db._log_audit(
                    conn, "CHANGE_REQUEST_REJECTED", "CHANGE_REQUEST", request_id,
                    f"Rejected by {approver}. Comments: {comments}", actor=approver,
                )
                return {'request_id': request_id, 'status': 'REJECTED'}

            cursor.execute("SELECT * FROM transactions WHERE transaction_id = ?", (tx_id,))
            tx = cursor.fetchone()
            if not tx:
                raise ValueError(f"Transaction {tx_id} not found.")
            if tx['bill_status'] == 'CANCELLED':
                raise ValueError("Voided transactions cannot be approved into a new value.")

            if line_id:
                cursor.execute(
                    "SELECT * FROM transaction_lines WHERE line_id = ? AND transaction_id = ?",
                    (line_id, tx_id),
                )
            else:
                cursor.execute(
                    "SELECT * FROM transaction_lines WHERE transaction_id = ? ORDER BY rowid ASC LIMIT 1",
                    (tx_id,),
                )
            line = cursor.fetchone()
            if not line:
                raise ValueError(f"Transaction line for {tx_id} not found.")

            # Stale check: never apply a decision based on an outdated value.
            if field == 'payment_type':
                current_old = self._normalise(field, tx['payment_type'])
            else:
                current_old = self._normalise(field, line[field])
            if current_old != self._normalise(field, req['old_value']):
                raise ValueError(
                    f"Stale request: {field} is now '{current_old}', but the request was "
                    f"raised against '{req['old_value']}'. Reject it and submit a fresh request."
                )

            before = self.db._snapshot_transaction(cursor, tx_id)

            # The requested field, and only that field, changes on the target line.
            new_qty = Decimal(str(line['original_quantity']))
            new_rate = Decimal(str(line['rate_per_unit']))
            new_payment = tx['payment_type']
            new_flower_id = line['flower_id']
            new_flower_name = line['flower_name_snapshot']
            new_print_code = line['print_code_snapshot']
            new_unit = line['unit_snapshot']

            if field == 'rate_per_unit':
                new_rate = Decimal(new_val)
            elif field == 'original_quantity':
                new_qty = Decimal(new_val)
            elif field == 'payment_type':
                new_payment = new_val
            elif field == 'flower_id':
                cursor.execute(
                    "SELECT flower_name, print_code, unit FROM flower_varieties WHERE flower_id = ?",
                    (new_val,),
                )
                frow = cursor.fetchone()
                if not frow:
                    raise ValueError(f"Flower {new_val} not found.")
                new_flower_id = new_val
                new_flower_name = frow['flower_name']
                new_print_code = frow['print_code'] or new_flower_name[0].upper()
                new_unit = frow['unit']

            calc = calculate_line_item(new_qty, new_rate)

            cursor.execute("""
            UPDATE transaction_lines
            SET flower_id = ?, flower_name_snapshot = ?, print_code_snapshot = ?,
                unit_snapshot = ?, original_quantity = ?, reduction_quantity = ?,
                billable_quantity = ?, rate_per_unit = ?, amount = ?,
                calculation_policy = ?,
                row_version = COALESCE(row_version, 1) + 1
            WHERE line_id = ?
            """, (
                new_flower_id, new_flower_name, new_print_code, new_unit,
                float(calc['original_quantity']), float(calc['reduction_quantity']),
                float(calc['billable_quantity']), float(calc['rate_per_unit']),
                float(calc['amount']), calc['calculation_policy'], line['line_id'],
            ))

            cursor.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM transaction_lines WHERE transaction_id = ?",
                (tx_id,),
            )
            new_total = float(cursor.fetchone()[0])
            cursor.execute(
                "UPDATE transactions SET payment_type = ?, total_amount = ?, "
                "row_version = COALESCE(row_version, 1) + 1 WHERE transaction_id = ?",
                (new_payment, new_total, tx_id),
            )

            cursor.execute("""
            UPDATE change_requests
            SET status = 'APPROVED', approver = ?, approver_comments = ?, decision_at = ?
            WHERE request_id = ?
            """, (approver, comments, now, request_id))

            after = self.db._snapshot_transaction(cursor, tx_id)
            self.db._record_revision(
                conn, tx_id, 'APPROVE_CHANGE', approver,
                f"{field}: {req['old_value']} -> {new_val}. Request: {req['reason']}",
                before, after,
            )
            self.db._log_audit(
                conn, "CHANGE_REQUEST_APPROVED", "TRANSACTION", tx_id,
                f"Approved by {approver}: {field} changed from {req['old_value']} to {new_val}. "
                f"New bill total: Rs {new_total} (Reason: {req['reason']})",
                actor=approver,
            )
            return {
                'request_id': request_id,
                'status': 'APPROVED',
                'transaction_id': tx_id,
                'line_id': line['line_id'],
                'field_name': field,
                'new_value': new_val,
                'new_amount': float(calc['amount']),
                'new_total': new_total,
                'revision_created': True,
            }

        return self.db._run_write(work)
