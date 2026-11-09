"""
Test Suite for NMS Flora Calculation Engine
Validates:
- Strict whole 10-kg integer block reduction rule (floor(qty / 10))
- Verification of 55 kg having exactly 5.000 kg reduction (NO decimal reduction)
- Multi-bag weight evaluation ("32+35" -> 67 kg)
- Accurate decimal financial math
"""

import unittest
from decimal import Decimal
import sys
import os

# Add src to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../src')))

from core.calculation import parse_bag_weights, calculate_reduction, calculate_line_item


class TestCalculationEngine(unittest.TestCase):

    def test_reduction_10kg_blocks_comprehensive(self):
        """Test the strict whole 10-kg block reduction rule across all key thresholds."""
        cases = [
            (Decimal('5.000'), Decimal('0.000'), "Below 10 kg gets 0 kg reduction"),
            (Decimal('9.500'), Decimal('0.000'), "Below 10 kg gets 0 kg reduction"),
            (Decimal('10.000'), Decimal('1.000'), "10 kg gets exactly 1 kg reduction"),
            (Decimal('18.000'), Decimal('1.000'), "18 kg gets exactly 1 kg reduction (ledger sample verified)"),
            (Decimal('19.900'), Decimal('1.000'), "19.9 kg gets 1 kg reduction"),
            (Decimal('20.000'), Decimal('2.000'), "20 kg gets 2 kg reduction"),
            (Decimal('49.500'), Decimal('4.000'), "49.5 kg gets 4 kg reduction"),
            (Decimal('50.000'), Decimal('5.000'), "50 kg gets 5 kg reduction"),
            (Decimal('55.000'), Decimal('5.000'), "55 kg MUST get 5 kg reduction (NO 0.5 decimal deduction)"),
            (Decimal('59.990'), Decimal('5.000'), "59.99 kg gets 5 kg reduction"),
            (Decimal('60.000'), Decimal('6.000'), "60 kg gets 6 kg reduction"),
            (Decimal('65.000'), Decimal('6.000'), "65 kg gets 6 kg reduction"),
            (Decimal('100.000'), Decimal('10.000'), "100 kg gets 10 kg reduction"),
            (Decimal('140.000'), Decimal('14.000'), "140 kg gets 14 kg reduction"),
        ]

        for qty, expected_reduction, msg in cases:
            with self.subTest(qty=qty, msg=msg):
                actual_reduction = calculate_reduction(qty)
                self.assertEqual(
                    actual_reduction, expected_reduction,
                    f"Failed on {qty} kg: expected {expected_reduction}, got {actual_reduction} ({msg})"
                )

    def test_multi_bag_weight_parsing(self):
        """Test multi-bag expressions such as 32+35 or 35+35+35+35."""
        cases = [
            ("32+35", Decimal('67.000')),
            ("35+35+35+35", Decimal('140.000')),
            ("26.5 + 52.25", Decimal('78.750')),
            (" 50 ", Decimal('50.000')),
            ("30 + 25", Decimal('55.000')),
        ]
        for expr, expected_total in cases:
            with self.subTest(expr=expr):
                result = parse_bag_weights(expr)
                self.assertEqual(result, expected_total)

    def test_line_item_financial_accuracy(self):
        """Test calculation of line items with billable quantity and amount."""
        # 1. 50 kg @ Rs 120 -> 5 kg reduction -> 45 kg billable -> Rs 5,400.00
        item1 = calculate_line_item("50", 120)
        self.assertEqual(item1['original_quantity'], Decimal('50.000'))
        self.assertEqual(item1['reduction_quantity'], Decimal('5.000'))
        self.assertEqual(item1['billable_quantity'], Decimal('45.000'))
        self.assertEqual(item1['rate_per_unit'], Decimal('120.00'))
        self.assertEqual(item1['amount'], Decimal('5400.00'))

        # 2. 55 kg @ Rs 120 -> 5 kg reduction (NO decimal) -> 50 kg billable -> Rs 6,000.00
        item2 = calculate_line_item("55", 120)
        self.assertEqual(item2['original_quantity'], Decimal('55.000'))
        self.assertEqual(item2['reduction_quantity'], Decimal('5.000'))
        self.assertEqual(item2['billable_quantity'], Decimal('50.000'))
        self.assertEqual(item2['rate_per_unit'], Decimal('120.00'))
        self.assertEqual(item2['amount'], Decimal('6000.00'))

        # 3. 18 kg @ Rs 170 (from ledger sample) -> 1 kg reduction -> 17 kg billable -> Rs 2,890.00
        item3 = calculate_line_item(18, 170)
        self.assertEqual(item3['reduction_quantity'], Decimal('1.000'))
        self.assertEqual(item3['billable_quantity'], Decimal('17.000'))
        self.assertEqual(item3['amount'], Decimal('2890.00'))

        # 4. Multi-bag 32+35 @ Rs 120 -> 67 kg -> 6 kg reduction -> 61 kg billable -> Rs 7,320.00
        item4 = calculate_line_item("32+35", 120)
        self.assertEqual(item4['original_quantity'], Decimal('67.000'))
        self.assertEqual(item4['reduction_quantity'], Decimal('6.000'))
        self.assertEqual(item4['billable_quantity'], Decimal('61.000'))
        self.assertEqual(item4['amount'], Decimal('7320.00'))

        # 5. Unsold stock @ Rs 0 rate -> Amount must be exactly 0
        unsold = calculate_line_item("5", 0)
        self.assertEqual(unsold['original_quantity'], Decimal('5.000'))
        self.assertEqual(unsold['rate_per_unit'], Decimal('0.00'))
        self.assertEqual(unsold['amount'], Decimal('0.00'))

    def test_invalid_inputs(self):
        """Test error handling on negative, empty, or malformed inputs."""
        with self.assertRaises(ValueError):
            calculate_line_item("-10", 100)
        with self.assertRaises(ValueError):
            calculate_line_item("50", -5)
        with self.assertRaises(ValueError):
            calculate_line_item("abc", 100)
        with self.assertRaises(ValueError):
            calculate_line_item("10++20", 100)
        with self.assertRaises(ValueError):
            calculate_line_item("", 100)


if __name__ == '__main__':
    unittest.main()
