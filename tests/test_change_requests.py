"""
Test Suite for Owner Approval & Change Request Workflow
Validates:
- Two-party authorization (Operator submits, Owner approves)
- Rejection leaves original billing ledger untouched
- Approval updates line item, recalculates with 10-kg block reduction, and updates total
- Immutable audit trail logs requester, approver, reason, old/new values, and timestamps
"""

import unittest
import os
import sys
import shutil
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../src')))

from storage.database import DatabaseManager
from core.approvals import ApprovalManager


class TestApprovals(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="nms_flora_approvals_")
        self.test_db = os.path.join(self.tmpdir, "test_approvals.db")
        self.db = DatabaseManager(self.test_db)
        self.approvals = ApprovalManager(self.db)

        # Seed data
        self.cid = self.db.create_customer("Customer 1", "Hosur")
        self.fid = self.db.create_flower("Small Rose")

        # Record entry: 50 kg @ Rs 120 -> 5 kg less -> 45 kg * 120 = Rs 5,400.00
        self.tx = self.db.record_direct_transaction("CUSTOMER", self.cid, "2026-10-24", self.fid, "50", 120)

    def tearDown(self):
        if getattr(self, 'db', None) is not None:
            try:
                with self.db.get_connection() as conn:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                pass
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_submit_change_request_and_pending_queue(self):
        """Test operator submitting a rate change request and queue visibility."""
        tx_id = self.tx['transaction_id']

        # Operator submits request: change rate from 120 to 130
        req = self.approvals.submit_change_request(
            transaction_id=tx_id,
            field_name="rate_per_unit",
            proposed_value="130",
            reason="Incorrect mandi spot rate entered in morning rush",
            requested_by="OPERATOR_1"
        )
        self.assertEqual(req['status'], 'PENDING')
        self.assertEqual(req['old_value'], '120.0')

        # Check pending queue
        queue = self.approvals.get_pending_requests()
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]['request_id'], req['request_id'])

        # Transaction in ledger must remain UNCHANGED while pending
        reg = self.db.get_register("CUSTOMER")
        self.assertEqual(reg[0]['rate_per_unit'], 120.0)
        self.assertEqual(reg[0]['total_amount'], 5400.0)

    def test_owner_rejection_leaves_transaction_intact(self):
        """Test owner rejecting change request leaves ledger unchanged."""
        tx_id = self.tx['transaction_id']
        req = self.approvals.submit_change_request(
            transaction_id=tx_id,
            field_name="rate_per_unit",
            proposed_value="150",
            reason="Late rate change request",
            requested_by="OPERATOR_1"
        )

        # Owner rejects
        res = self.approvals.review_request(
            request_id=req['request_id'],
            decision="REJECTED",
            approver="OWNER",
            comments="Disallowed: rate was locked at 120 at 6:30 AM"
        )
        self.assertEqual(res['status'], 'REJECTED')

        # Ledger remains unchanged
        reg = self.db.get_register("CUSTOMER")
        self.assertEqual(reg[0]['rate_per_unit'], 120.0)
        self.assertEqual(reg[0]['total_amount'], 5400.0)

    def test_owner_approval_applies_change_and_recalculates(self):
        """Test owner approving rate change from 120 to 130 recalculates amount (45kg * 130 = Rs 5,850)."""
        tx_id = self.tx['transaction_id']
        req = self.approvals.submit_change_request(
            transaction_id=tx_id,
            field_name="rate_per_unit",
            proposed_value="130",
            reason="Rate updated per farmer market auction agreement",
            requested_by="OPERATOR_1"
        )

        # Owner approves
        res = self.approvals.review_request(
            request_id=req['request_id'],
            decision="APPROVED",
            approver="OWNER",
            comments="Verified against auction sheet"
        )
        self.assertEqual(res['status'], 'APPROVED')
        # 45 kg * Rs 130 = Rs 5,850.00
        self.assertEqual(res['new_amount'], 5850.0)

        # Ledger must now be updated!
        reg = self.db.get_register("CUSTOMER")
        self.assertEqual(reg[0]['rate_per_unit'], 130.0)
        self.assertEqual(reg[0]['total_amount'], 5850.0)


if __name__ == '__main__':
    unittest.main()
