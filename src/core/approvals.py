"""
NMS Flora - Owner Approval & Change Request Workflow
Implements:
1. Two-party authorization: Data entry operators submit change requests; only the Owner approves.
2. Committed transactions cannot be edited directly in place.
3. Upon Owner approval, values are recalculated with strict 10-kg block rules and committed with full audit logs.
4. Preserves old and new values, requester, approver, reason, and timestamps.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Dict, Any, List, Optional

from core.calculation import calculate_line_item


class ApprovalManager:
    """Manages change requests, owner approval queue, and audited ledger updates."""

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

    def submit_change_request(
        self,
        transaction_id: str,
        field_name: str,
        proposed_value: str,
        reason: str,
        requested_by: str = "OPERATOR"
    ) -> Dict[str, Any]:
        """Submits a proposed modification for owner authorization."""
        if not reason or len(reason.strip()) < 3:
            raise ValueError("A clear reason (at least 3 characters) is required for change requests.")

        allowed_fields = ('rate_per_unit', 'original_quantity', 'flower_id', 'payment_type')
        if field_name not in allowed_fields:
            raise ValueError(f"Field '{field_name}' cannot be changed. Allowed fields: {allowed_fields}")

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            # Fetch current values
            cursor.execute("""
            SELECT t.transaction_id, t.transaction_number, t.party_name_snapshot,
                   tl.line_id, tl.rate_per_unit, tl.original_quantity, tl.flower_id, t.payment_type
            FROM transactions t
            JOIN transaction_lines tl ON t.transaction_id = tl.transaction_id
            WHERE t.transaction_id = ?
            """, (transaction_id,))
            row = cursor.fetchone()
            if not row:
                raise ValueError(f"Transaction {transaction_id} not found.")

            line_id = row['line_id']
            old_value = str(row[field_name])

            req_id = str(uuid.uuid4())
            now = datetime.now().isoformat()

            cursor.execute("""
            INSERT INTO change_requests (
                request_id, transaction_id, line_id, field_name, old_value,
                proposed_value, reason, requested_by, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?)
            """, (req_id, transaction_id, line_id, field_name, old_value, str(proposed_value).strip(), reason.strip(), requested_by, now))

            # Log audit
            self.db._log_audit(
                conn, "CHANGE_REQUEST_SUBMITTED", "TRANSACTION", transaction_id,
                f"Request #{req_id} by {requested_by}: Change {field_name} from {old_value} to {proposed_value}. Reason: {reason}"
            )
            conn.commit()

        return {
            'request_id': req_id,
            'transaction_id': transaction_id,
            'field_name': field_name,
            'old_value': old_value,
            'proposed_value': proposed_value,
            'status': 'PENDING'
        }

    def get_pending_requests(self) -> List[Dict[str, Any]]:
        """Returns all change requests pending owner review."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            SELECT cr.*, t.transaction_number, t.party_type, t.party_name_snapshot,
                   t.transaction_date, tl.flower_name_snapshot
            FROM change_requests cr
            JOIN transactions t ON cr.transaction_id = t.transaction_id
            JOIN transaction_lines tl ON cr.line_id = tl.line_id
            WHERE cr.status = 'PENDING'
            ORDER BY cr.created_at ASC
            """)
            return [dict(r) for r in cursor.fetchall()]

    def review_request(
        self,
        request_id: str,
        decision: str,  # 'APPROVED' or 'REJECTED'
        approver: str = "OWNER",
        comments: str = ""
    ) -> Dict[str, Any]:
        """Processes Owner approval or rejection."""
        dec = decision.upper().strip()
        if dec not in ('APPROVED', 'REJECTED'):
            raise ValueError("Decision must be either APPROVED or REJECTED.")

        now = datetime.now().isoformat()

        with self.db.get_connection() as conn:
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
                    f"Rejected by {approver}. Comments: {comments}"
                )
                conn.commit()
                return {'request_id': request_id, 'status': 'REJECTED'}

            # dec == 'APPROVED': Apply update and recalculate
            cursor.execute("SELECT * FROM transaction_lines WHERE line_id = ?", (line_id,))
            line = cursor.fetchone()

            qty = Decimal(str(line['original_quantity']))
            rate = Decimal(str(line['rate_per_unit']))

            if field == 'rate_per_unit':
                rate = Decimal(new_val)
            elif field == 'original_quantity':
                qty = Decimal(new_val)

            # Recalculate using strict 10-kg block rule
            calc = calculate_line_item(qty, rate)

            # Update line item
            cursor.execute("""
            UPDATE transaction_lines
            SET original_quantity = ?, reduction_quantity = ?, billable_quantity = ?,
                rate_per_unit = ?, amount = ?
            WHERE line_id = ?
            """, (
                float(calc['original_quantity']), float(calc['reduction_quantity']),
                float(calc['billable_quantity']), float(calc['rate_per_unit']),
                float(calc['amount']), line_id
            ))

            # Update transaction header total
            cursor.execute("""
            UPDATE transactions
            SET total_amount = ?
            WHERE transaction_id = ?
            """, (float(calc['amount']), tx_id))

            # Mark request as approved
            cursor.execute("""
            UPDATE change_requests
            SET status = 'APPROVED', approver = ?, approver_comments = ?, decision_at = ?
            WHERE request_id = ?
            """, (approver, comments, now, request_id))

            # Detailed audit event
            self.db._log_audit(
                conn, "CHANGE_REQUEST_APPROVED", "TRANSACTION", tx_id,
                f"Approved by {approver}: {field} updated from {req['old_value']} to {new_val}. New total: Rs {calc['amount']} (Reason: {req['reason']})"
            )
            conn.commit()

        return {
            'request_id': request_id,
            'status': 'APPROVED',
            'transaction_id': tx_id,
            'new_amount': float(calc['amount'])
        }
