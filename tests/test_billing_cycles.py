"""
Test Suite for Billing Cycle Engine
Validates:
- 1st-15th (First Half) and 16th-Month End (Second Half) cycle assignment
- Month-end edge cases (Feb 28, Feb 29 leap year, 30-day, 31-day months)
- Tri-format versioned CSV archive filenames
- Parsing of different date formats
"""

import unittest
from datetime import date
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../src')))

from core.billing_cycle import BillingCycleManager


class TestBillingCycleEngine(unittest.TestCase):

    def test_cycle_boundaries(self):
        """Test boundary days for 1st-15th and 16th-month end."""
        cases = [
            ("2026-10-01", "2026-10-H1", "FIRST_HALF", date(2026, 10, 1), date(2026, 10, 15)),
            ("2026-10-15", "2026-10-H1", "FIRST_HALF", date(2026, 10, 1), date(2026, 10, 15)),
            ("2026-10-16", "2026-10-H2", "SECOND_HALF", date(2026, 10, 16), date(2026, 10, 31)),
            ("2026-10-31", "2026-10-H2", "SECOND_HALF", date(2026, 10, 16), date(2026, 10, 31)),
            # 30-day month (September)
            ("2026-09-16", "2026-09-H2", "SECOND_HALF", date(2026, 9, 16), date(2026, 9, 30)),
            ("2026-09-30", "2026-09-H2", "SECOND_HALF", date(2026, 9, 16), date(2026, 9, 30)),
            # Non-leap February (2025)
            ("2025-02-28", "2025-02-H2", "SECOND_HALF", date(2025, 2, 16), date(2025, 2, 28)),
            # Leap February (2028)
            ("2028-02-29", "2028-02-H2", "SECOND_HALF", date(2028, 2, 16), date(2028, 2, 29)),
        ]

        for dt_str, exp_id, exp_type, exp_start, exp_end in cases:
            with self.subTest(dt=dt_str):
                info = BillingCycleManager.get_cycle_info(dt_str)
                self.assertEqual(info['cycle_id'], exp_id)
                self.assertEqual(info['cycle_type'], exp_type)
                self.assertEqual(info['start_date'], exp_start)
                self.assertEqual(info['end_date'], exp_end)

    def test_tri_format_csv_filenames(self):
        """Test generation of all 3 CSV export filenames (Master, Customer, Dealer)."""
        # Test First Half v001
        files_h1 = BillingCycleManager.generate_export_filenames("2026-10-05", version=1)
        self.assertEqual(files_h1['master_combined'], "NMS_Flora_2026-10_First_Half_Master_v001.csv")
        self.assertEqual(files_h1['customer_register'], "NMS_Flora_2026-10_First_Half_Customer_v001.csv")
        self.assertEqual(files_h1['dealer_register'], "NMS_Flora_2026-10_First_Half_Dealer_v001.csv")

        # Test Second Half v002 (Refreshed archive after approved change)
        files_h2 = BillingCycleManager.generate_export_filenames("2026-10-25", version=2)
        self.assertEqual(files_h2['master_combined'], "NMS_Flora_2026-10_Second_Half_Master_v002.csv")
        self.assertEqual(files_h2['customer_register'], "NMS_Flora_2026-10_Second_Half_Customer_v002.csv")
        self.assertEqual(files_h2['dealer_register'], "NMS_Flora_2026-10_Second_Half_Dealer_v002.csv")

    def test_date_parsing_formats(self):
        """Test parsing of different common date formats."""
        d1 = BillingCycleManager.parse_date("2026-10-24")
        d2 = BillingCycleManager.parse_date("24-10-2026")
        d3 = BillingCycleManager.parse_date("24/10/2026")
        expected = date(2026, 10, 24)
        self.assertEqual(d1, expected)
        self.assertEqual(d2, expected)
        self.assertEqual(d3, expected)


if __name__ == '__main__':
    unittest.main()
