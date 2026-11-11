"""
NMS Flora - Business Clock
Single source of truth for time across every device.

The host server's clock is authoritative and is always interpreted in the
configured business timezone (default: Asia/Kolkata). Phones, tablets and
laptops therefore never disagree about "today", the 15-day cycle, or the
timestamp written to the ledger, even if a device clock is wrong.

Configure with:
    NMS_FLORA_TZ=Asia/Kolkata   (default)
"""

import os
from datetime import datetime, timedelta, timezone

DEFAULT_TIMEZONE = os.environ.get('NMS_FLORA_TZ', 'Asia/Kolkata').strip() or 'Asia/Kolkata'

try:  # Python 3.9+
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - very old Python
    ZoneInfo = None

# Exact India Standard Time fallback (+05:30, no daylight saving).
_IST = timezone(timedelta(hours=5, minutes=30), 'IST')


def get_timezone():
    """Returns the configured tzinfo, falling back to fixed IST."""
    if DEFAULT_TIMEZONE in ('Asia/Kolkata', 'Asia/Calcutta', 'IST'):
        return _IST
    if ZoneInfo is not None:
        try:
            return ZoneInfo(DEFAULT_TIMEZONE)
        except Exception:
            pass
    return _IST


def timezone_name() -> str:
    return DEFAULT_TIMEZONE


def now() -> datetime:
    """Timezone-aware current business time."""
    return datetime.now(get_timezone())


def now_iso() -> str:
    """ISO-8601 timestamp carrying the business UTC offset."""
    return now().isoformat()


def today_str() -> str:
    """Current business date as YYYY-MM-DD."""
    return now().strftime('%Y-%m-%d')


def month_str() -> str:
    """Current business month as YYYY-MM."""
    return now().strftime('%Y-%m')
