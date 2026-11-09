"""
Test Suite for Customer Inward Lot & Multi-Dealer Split Allocation
Validates:
- Exact multi-dealer distribution matching inward weight
- Automatic unsold/spoilage line @ Rs 0 rate and Rs 0 amount
- Over-allocation detection and error handling
- Under-allocation rejection when auto_balance_unsold is False
- Total customer realization equals sum of dealer purchase amounts
"""

import unittest
from decimal import Decimal
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../src')))

from core.lot_allocation import LotAllocationManager, LotAllocationError


class TestLotAllocation(unittest.TestCase):

    def test_perfect_lot_split(self):
        """Test splitting 55 kg inward lot among 3 dealers with zero remainder."""
        dealers = [
            {'dealer_id': 'd1', 'dealer_name': 'Vinod Marya', 'quantity': '20', 'rate': 120, 'payment_type': 'CREDIT'},
            {'dealer_id': 'd2', 'dealer_name': 'Lalit Hosur', 'quantity': '25', 'rate': 125, 'payment_type': 'CREDIT'},
            {'dealer_id': 'd3', 'dealer_name': 'Madhu Lalit', 'quantity': '10', 'rate': 110, 'payment_type': 'CASH'},
        ]

        result = LotAllocationManager.process_lot_split(
            customer_id='c1',
            customer_name='Lohith',
            flower_id='f1',
            flower_name='Small Rose (Red)',
            inward_quantity_input='55',
            dealer_allocations=dealers
        )

        self.assertEqual(result['total_inward_quantity'], Decimal('55.000'))
        self.assertEqual(result['total_allocated_quantity'], Decimal('55.000'))
        self.assertEqual(result['remaining_balance'], Decimal('0.000'))
        self.assertTrue(result['is_fully_balanced'])

        # Verify dealer line 1: 20 kg -> 2 kg less -> 18 kg * 120 = 2160
        line1 = result['dealer_allocations'][0]
        self.assertEqual(line1['allocated_quantity'], Decimal('20.000'))
        self.assertEqual(line1['dealer_reduction'], Decimal('2.000'))
        self.assertEqual(line1['dealer_billable_qty'], Decimal('18.000'))
        self.assertEqual(line1['amount'], Decimal('2160.00'))

        # Verify dealer line 2: 25 kg -> 2 kg less -> 23 kg * 125 = 2875
        line2 = result['dealer_allocations'][1]
        self.assertEqual(line2['dealer_billable_qty'], Decimal('23.000'))
        self.assertEqual(line2['amount'], Decimal('2875.00'))

        # Verify dealer line 3: 10 kg -> 1 kg less -> 9 kg * 110 = 990
        line3 = result['dealer_allocations'][2]
        self.assertEqual(line3['dealer_billable_qty'], Decimal('9.000'))
        self.assertEqual(line3['amount'], Decimal('990.00'))

        # Total realization = 2160 + 2875 + 990 = 6025
        self.assertEqual(result['customer_realization_amount'], Decimal('6025.00'))

    def test_auto_balance_unsold_stock_at_zero_rate(self):
        """Test that unsold leftover stock is auto-balanced at Rate = 0, Amount = 0."""
        dealers = [
            {'dealer_id': 'd1', 'dealer_name': 'Vinod Marya', 'quantity': '30', 'rate': 120, 'payment_type': 'CREDIT'},
            {'dealer_id': 'd2', 'dealer_name': 'Lalit Hosur', 'quantity': '20', 'rate': 120, 'payment_type': 'CREDIT'},
        ]

        # Inward 55 kg, dealers take 50 kg -> 5 kg unsold
        result = LotAllocationManager.process_lot_split(
            customer_id='c1',
            customer_name='Lohith',
            flower_id='f1',
            flower_name='Small Rose (Red)',
            inward_quantity_input='55',
            dealer_allocations=dealers,
            auto_balance_unsold=True
        )

        self.assertEqual(result['total_allocated_quantity'], Decimal('55.000'))
        self.assertEqual(len(result['dealer_allocations']), 3)

        # 3rd line must be unsold stock
        unsold_line = result['dealer_allocations'][2]
        self.assertTrue(unsold_line['is_unsold'])
        self.assertEqual(unsold_line['allocated_quantity'], Decimal('5.000'))
        self.assertEqual(unsold_line['rate_per_unit'], Decimal('0.00'))
        self.assertEqual(unsold_line['amount'], Decimal('0.00'))

        # Customer realization only from sold portions:
        # Dealer 1: 30 kg -> 3 kg less = 27 kg * 120 = 3240
        # Dealer 2: 20 kg -> 2 kg less = 18 kg * 120 = 2160
        # Total = 3240 + 2160 = 5400
        self.assertEqual(result['customer_realization_amount'], Decimal('5400.00'))

    def test_over_allocation_error(self):
        """Test error when dealer allocations exceed incoming customer lot."""
        dealers = [
            {'dealer_id': 'd1', 'dealer_name': 'Vinod', 'quantity': '35', 'rate': 120},
            {'dealer_id': 'd2', 'dealer_name': 'Lalit', 'quantity': '30', 'rate': 120},
        ]
        # Total allocated is 65 kg, but inward is only 55 kg
        with self.assertRaises(LotAllocationError):
            LotAllocationManager.process_lot_split(
                customer_id='c1',
                customer_name='Lohith',
                flower_id='f1',
                flower_name='Small Rose',
                inward_quantity_input='55',
                dealer_allocations=dealers
            )

    def test_under_allocation_error_when_no_auto_balance(self):
        """Test error when allocated is less than inward and auto_balance_unsold is False."""
        dealers = [
            {'dealer_id': 'd1', 'dealer_name': 'Vinod', 'quantity': '40', 'rate': 120},
        ]
        with self.assertRaises(LotAllocationError):
            LotAllocationManager.process_lot_split(
                customer_id='c1',
                customer_name='Lohith',
                flower_id='f1',
                flower_name='Small Rose',
                inward_quantity_input='50',
                dealer_allocations=dealers,
                auto_balance_unsold=False
            )


if __name__ == '__main__':
    unittest.main()
