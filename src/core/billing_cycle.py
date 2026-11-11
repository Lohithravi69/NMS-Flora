"""
NMS Flora - Billing Cycle Engine
Implements:
1. 1st–15th (First Half) and 16th–Month End (Second Half) cycle routing.
2. Accurate handling of month ends (28/29 for February, 30, and 31 days).
3. Tri-format cycle export naming:
   - Master Combined CSV
   - Customer Register CSV
   - Dealer Register CSV
4. Versioned export naming (_v001.csv, _v002.csv).
"""

from datetime import datetime, date
import calendar
from typing import Tuple, Dict, Any, Union


def _ordinal(day: int) -> str:
    """1st, 2nd, 3rd, 4th ... 21st, 22nd, 23rd, 31st."""
    if 11 <= day % 100 <= 13:
        suffix = 'th'
    else:
        suffix = {1: 'st', 2: 'nd', 3: 'rd'}.get(day % 10, 'th')
    return f"{day}{suffix}"


class BillingCycleManager:
    """Handles assignment of dates to 15-day cycles and cycle metadata."""

    @staticmethod
    def parse_date(date_val: Union[str, date, datetime]) -> date:
        """Parses date string (YYYY-MM-DD, DD-MM-YYYY) or date object."""
        if isinstance(date_val, datetime):
            return date_val.date()
        if isinstance(date_val, date):
            return date_val

        str_val = str(date_val).strip()
        for fmt in ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y', '%Y/%m/%d'):
            try:
                return datetime.strptime(str_val, fmt).date()
            except ValueError:
                pass
        raise ValueError(f"Unable to parse date: '{date_val}'. Supported formats: YYYY-MM-DD, DD-MM-YYYY.")

    @classmethod
    def get_cycle_info(cls, tx_date: Union[str, date, datetime]) -> Dict[str, Any]:
        """
        Returns full billing cycle metadata for a transaction date:
        - cycle_id: e.g. '2026-10-H1' or '2026-10-H2'
        - cycle_type: 'FIRST_HALF' or 'SECOND_HALF'
        - year: 2026
        - month: 10
        - start_date: date object
        - end_date: date object
        - display_name: e.g. '1st - 15th October 2026'
        """
        d = cls.parse_date(tx_date)
        year = d.year
        month = d.month
        month_name = calendar.month_name[month]
        _, last_day_of_month = calendar.monthrange(year, month)

        if d.day <= 15:
            cycle_type = 'FIRST_HALF'
            cycle_id = f"{year}-{month:02d}-H1"
            start_date = date(year, month, 1)
            end_date = date(year, month, 15)
            display_name = f"1st - 15th {month_name} {year}"
            file_cycle_tag = "First_Half"
        else:
            cycle_type = 'SECOND_HALF'
            cycle_id = f"{year}-{month:02d}-H2"
            start_date = date(year, month, 16)
            end_date = date(year, month, last_day_of_month)
            end_ordinal = _ordinal(last_day_of_month)
            display_name = f"16th - {end_ordinal} {month_name} {year}"
            file_cycle_tag = "Second_Half"

        return {
            'cycle_id': cycle_id,
            'cycle_type': cycle_type,
            'year': year,
            'month': month,
            'month_name': month_name,
            'start_date': start_date,
            'end_date': end_date,
            'display_name': display_name,
            'file_cycle_tag': file_cycle_tag
        }

    @classmethod
    def generate_export_filenames(
        cls,
        tx_date: Union[str, date, datetime],
        version: int = 1
    ) -> Dict[str, str]:
        """
        Generates the 3 standard CSV archive file names for a cycle:
        1. Master Combined CSV
        2. Dedicated Customer CSV
        3. Dedicated Dealer CSV
        """
        info = cls.get_cycle_info(tx_date)
        ver_str = f"v{version:03d}"
        prefix = f"NMS_Flora_{info['year']}-{info['month']:02d}_{info['file_cycle_tag']}"

        return {
            'master_combined': f"{prefix}_Master_{ver_str}.csv",
            'customer_register': f"{prefix}_Customer_{ver_str}.csv",
            'dealer_register': f"{prefix}_Dealer_{ver_str}.csv",
            'cycle_id': info['cycle_id'],
            'version': version
        }
