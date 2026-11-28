"""
NMS Flora - End-of-Cycle Dealer Bill Dispatch

At the end of every 15-day billing cycle each dealer's bill is:

1. **Frozen** from the committed ledger into an immutable payload.
2. **Rendered** to a printable A4 PDF and stored under
   ``local_data/cycle_bills/<cycle_key>/``.
3. **Sent automatically** to that dealer's WhatsApp number through the
   official WhatsApp Cloud API (when configured).

Immutability guarantee
----------------------
Once a dealer bill has been frozen it is never regenerated from live rows.
The exact ``payload_json`` + ``payload_sha256`` and the PDF + ``pdf_sha256``
are stored together. Later ledger corrections append to the permanent
revision history and do **not** change an issued cycle bill. A dispatcher
re-reads the stored PDF bytes and refuses to send if the SHA-256 no longer
matches.

Offline behaviour
-----------------
PDF generation is fully offline (headless Chromium when available, otherwise
a built-in PDF writer). If WhatsApp credentials are absent the bill is still
frozen and the PDF stored; the row is marked ``PENDING_CONFIG`` so the owner
can download/print it and retry later. Nothing is lost.

Environment:
    NMS_FLORA_AUTO_DISPATCH            1/0 (default 1)
    NMS_FLORA_DISPATCH_GRACE_MINUTES   minutes after cycle end (default 5)
    NMS_FLORA_DISPATCH_INTERVAL        scheduler poll seconds (default 60)
    NMS_FLORA_DISPATCH_MAX_ATTEMPTS    automatic attempts per bill (default 5)
"""

import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import time
from datetime import date, datetime, time as dtime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Sequence

from core.billing_cycle import BillingCycleManager
from core.clock import get_timezone, now as clock_now, now_iso, timezone_name
from core.pdf_render import render_cycle_bill_pdf, render_cycle_print_pack_pdf
from core.preflight import get_owner_whatsapp_number
from core.whatsapp import (
    WhatsAppCloudSender,
    WhatsAppError,
    format_cycle_label,
    normalize_phone,
)

logger = logging.getLogger("nms_flora.cycle_dispatch")

CYCLE_RE = re.compile(r'^(\d{4})-(\d{2})-(H1|H2)$')
DEFAULT_GRACE_MINUTES = 5
DEFAULT_INTERVAL_SECONDS = 60
DEFAULT_MAX_ATTEMPTS = 3
STALE_SENDING_MINUTES = 10

STATUS_QUEUED = 'QUEUED'
STATUS_SENDING = 'SENDING'
STATUS_SENT = 'SENT'
STATUS_DELIVERED = 'DELIVERED'
STATUS_READ = 'READ'
STATUS_FAILED = 'FAILED'
STATUS_FAILED_MANUAL = 'FAILED_MANUAL'
STATUS_PENDING_CONFIG = 'PENDING_CONFIG'
STATUS_MISSING_PHONE = 'MISSING_PHONE'

PRINT_STATUS_NOT_PRINTED = 'NOT_PRINTED'
PRINT_STATUS_PRINTED = 'PRINTED'

COMPLETED_STATUSES = (STATUS_SENT, STATUS_DELIVERED, STATUS_READ)
ACTIVE_STATUSES = (
    STATUS_QUEUED,
    STATUS_FAILED,
    STATUS_FAILED_MANUAL,
    STATUS_PENDING_CONFIG,
    STATUS_SENDING,
)


# --------------------------------------------------------------------- helpers
def _env_int(name: str, default: int) -> int:
    try:
        return int(str(os.environ.get(name, default)).strip())
    except (TypeError, ValueError):
        return default


def auto_dispatch_enabled() -> bool:
    return str(os.environ.get('NMS_FLORA_AUTO_DISPATCH', '1')).strip() != '0'


def _slug(value: Any, fallback: str = 'dealer') -> str:
    text = re.sub(r'[^A-Za-z0-9._-]+', '_', '' if value is None else str(value)).strip('._-')
    return (text or fallback)[:80]


def _canonical(payload: Dict[str, Any]) -> str:
    """Stable JSON used for hashing and storage."""
    return json.dumps(
        payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False, default=str
    )


def payload_digest(payload: Dict[str, Any]) -> str:
    """SHA-256 of a payload, excluding the digest field itself."""
    body = {k: v for k, v in payload.items() if k != 'payload_sha256'}
    return hashlib.sha256(_canonical(body).encode('utf-8')).hexdigest()


def cycle_key_for_date(value: Any) -> str:
    return str(BillingCycleManager.get_cycle_info(value)['cycle_id'])


def parse_cycle_key(cycle_key: str) -> Dict[str, Any]:
    """Validates ``YYYY-MM-H1|H2`` and returns period metadata."""
    match = CYCLE_RE.match(str(cycle_key or '').strip())
    if not match:
        raise ValueError("cycle_key must look like '2026-10-H1' or '2026-10-H2'.")
    year, month, half = int(match.group(1)), int(match.group(2)), match.group(3)
    if not 1 <= month <= 12:
        raise ValueError("cycle_key month must be between 01 and 12.")
    probe = f"{year:04d}-{month:02d}-{'01' if half == 'H1' else '16'}"
    info = BillingCycleManager.get_cycle_info(probe)
    return {
        'cycle_key': info['cycle_id'],
        'period_start': info['start_date'].isoformat(),
        'period_end': info['end_date'].isoformat(),
        'display_name': info['display_name'],
        'cycle_type': info['cycle_type'],
    }


def cycle_end_moment(cycle_key: str, grace_minutes: int = DEFAULT_GRACE_MINUTES) -> datetime:
    """The instant a cycle becomes dispatchable (end of last day + grace)."""
    info = parse_cycle_key(cycle_key)
    end_date = date.fromisoformat(info['period_end'])
    end_of_day = datetime.combine(end_date, dtime(23, 59, 59), tzinfo=get_timezone())
    return end_of_day + timedelta(minutes=max(0, grace_minutes))


def latest_completed_cycle(
    now: Optional[datetime] = None,
    grace_minutes: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """Returns the cycle immediately before the current one, once it is due.

    Only that cycle can be the latest completed one. Returning ``None`` while
    its grace window is still running prevents the scheduler from jumping back
    and dispatching an older month's cycle during the first minutes after a
    cycle ends.
    """
    current = now or clock_now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=get_timezone())
    grace = (
        _env_int('NMS_FLORA_DISPATCH_GRACE_MINUTES', DEFAULT_GRACE_MINUTES)
        if grace_minutes is None
        else grace_minutes
    )

    current_info = parse_cycle_key(cycle_key_for_date(current.date()))
    previous_day = date.fromisoformat(current_info['period_start']) - timedelta(days=1)
    key = cycle_key_for_date(previous_day)
    due_at = cycle_end_moment(key, grace)
    if current < due_at:
        return None
    info = parse_cycle_key(key)
    info['due_at'] = due_at.isoformat()
    info['is_current'] = False
    return info


def current_cycle(now: Optional[datetime] = None) -> Dict[str, Any]:
    current = now or clock_now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=get_timezone())
    return parse_cycle_key(cycle_key_for_date(current.date()))


# -------------------------------------------------------------------- manager
class CycleDispatchManager:
    def __init__(
        self,
        db,
        bills_dir: Optional[str] = None,
        sender=None,
        transport=None,
    ):
        self.db = db
        base = bills_dir
        if not base:
            base = os.path.join(getattr(db, 'local_dir', None) or '.', 'cycle_bills')
        self.bills_dir = os.path.abspath(base)
        self._injected_sender = sender
        self._transport = transport
        self._freeze_lock = threading.RLock()
        self._dispatch_lock = threading.Lock()

    # ----------------------------------------------------------------- config
    def _sender(self):
        if self._injected_sender is not None:
            return self._injected_sender
        return WhatsAppCloudSender(transport=self._transport)

    def status(self) -> Dict[str, Any]:
        sender = self._sender()
        run = self._latest_run()
        return {
            'timezone': timezone_name(),
            'now': now_iso(),
            'auto_dispatch_enabled': auto_dispatch_enabled(),
            'grace_minutes': _env_int(
                'NMS_FLORA_DISPATCH_GRACE_MINUTES', DEFAULT_GRACE_MINUTES
            ),
            'interval_seconds': _env_int(
                'NMS_FLORA_DISPATCH_INTERVAL', DEFAULT_INTERVAL_SECONDS
            ),
            'max_attempts': _env_int(
                'NMS_FLORA_DISPATCH_MAX_ATTEMPTS', DEFAULT_MAX_ATTEMPTS
            ),
            'whatsapp': sender.status(),
            'current_cycle': current_cycle(),
            'latest_completed_cycle': latest_completed_cycle(),
            'latest_run': run,
            'bills_dir': self.bills_dir,
        }

    # ------------------------------------------------------------ ledger reads
    def _ledger_rows(self, period_start: str, period_end: str) -> List[Dict[str, Any]]:
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT t.transaction_id, t.transaction_number, t.dealer_serial_no,
                       t.transaction_date, t.dealer_id, t.party_name_snapshot,
                       t.payment_type, t.bill_status,
                       tl.line_id, tl.flower_name_snapshot, tl.print_code_snapshot,
                       tl.original_quantity, tl.reduction_quantity,
                       tl.billable_quantity, tl.rate_per_unit, tl.amount
                FROM transactions t
                JOIN transaction_lines tl ON t.transaction_id = tl.transaction_id
                WHERE t.party_type = 'DEALER'
                  AND t.bill_status <> 'CANCELLED'
                  AND t.transaction_date >= ?
                  AND t.transaction_date <= ?
                ORDER BY t.transaction_date ASC,
                         COALESCE(t.dealer_serial_no, 999999) ASC,
                         t.transaction_number ASC, tl.line_id ASC
                """,
                (period_start, period_end),
            )
            rows = [dict(r) for r in cursor.fetchall()]

            cursor.execute("SELECT dealer_id, dealer_name, phone, location FROM dealers")
            dealers = {r['dealer_id']: dict(r) for r in cursor.fetchall()}
            return rows, dealers

    @staticmethod
    def _group_by_dealer(rows, dealers) -> Dict[str, Dict[str, Any]]:
        groups: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            dealer_id = row.get('dealer_id') or ''
            name = (row.get('party_name_snapshot') or '').strip()
            key = dealer_id or ('NAME:' + name.upper())
            group = groups.get(key)
            if group is None:
                master = dealers.get(dealer_id) or {}
                group = {
                    'dealer_id': dealer_id or key,
                    'dealer_name': master.get('dealer_name') or name or 'UNKNOWN DEALER',
                    'phone': (master.get('phone') or '').strip(),
                    'location': master.get('location') or '',
                    'items': [],
                    'transaction_numbers': [],
                }
                groups[key] = group
            if row.get('transaction_number') not in group['transaction_numbers']:
                group['transaction_numbers'].append(row.get('transaction_number'))

            group['items'].append({
                'date': (row.get('transaction_date') or '')[:10],
                'code': row.get('print_code_snapshot')
                or ((row.get('flower_name_snapshot') or 'F')[:1].upper()),
                'flower': row.get('flower_name_snapshot') or '',
                'gross': _num(row.get('original_quantity')),
                'less': _num(row.get('reduction_quantity')),
                'net': _num(row.get('billable_quantity')),
                'rate': _num(row.get('rate_per_unit')),
                'amount': _num(row.get('amount')),
                'transaction_number': row.get('transaction_number'),
                'serial': row.get('dealer_serial_no'),
            })
        return groups

    # ---------------------------------------------------------------- freezing
    def freeze_cycle(
        self,
        cycle_key: Optional[str] = None,
        triggered_by: str = 'OWNER',
        dispatch: bool = True,
    ) -> Dict[str, Any]:
        """Freezes every dealer's cycle bill and stores an immutable PDF.

        Safe to call repeatedly. A completed run is returned untouched; a run
        interrupted part-way is resumed only for dealers that have no frozen
        row yet. Existing rows/PDFs are never rewritten.
        """
        with self._freeze_lock:
            info = (
                parse_cycle_key(cycle_key)
                if cycle_key
                else latest_completed_cycle()
            )
            if not info:
                raise ValueError("No completed billing cycle is available to freeze.")
            key = info['cycle_key']

            existing_run = self._get_run(key)
            if existing_run and existing_run.get('status') == 'COMPLETED':
                if dispatch:
                    self.dispatch_pending(key)
                self._upsert_cycle_ready_notification(key)
                return self._run_summary(key)

            self._claim_run(key, info, triggered_by)
            rows, dealers = self._ledger_rows(info['period_start'], info['period_end'])
            groups = self._group_by_dealer(rows, dealers)
            frozen = self._existing_dispatches(key)
            sender = self._sender()

            created = 0
            for dealer_key, group in sorted(
                groups.items(), key=lambda kv: (kv[1]['dealer_name'] or '').upper()
            ):
                if not group['items']:
                    continue
                if any(d.get('dealer_id') == group['dealer_id'] for d in frozen):
                    continue
                self._freeze_one(key, info, group, triggered_by, sender)
                created += 1

            self._complete_run(key)
            if dispatch:
                self.dispatch_pending(key)
            self._upsert_cycle_ready_notification(key)
            summary = self._run_summary(key)
            summary['frozen_now'] = created
            return summary

    def _freeze_one(self, key, info, group, triggered_by, sender) -> None:
        frozen_at = now_iso()
        numbers = [n for n in group['transaction_numbers'] if n is not None]
        bill_no = str(numbers[0]) if numbers else (
            f"{_slug(group['dealer_name'], 'DEALER').upper()}-{key}"
        )
        payload = {
            'cycle_key': key,
            'cycle_display': info['display_name'],
            'period_start': info['period_start'],
            'period_end': info['period_end'],
            'bill_no': bill_no,
            'dealer': {
                'dealer_id': group['dealer_id'],
                'dealer_name': group['dealer_name'],
                'phone': group['phone'],
                'location': group['location'],
            },
            'items': group['items'],
            'totals': {
                'gross': round(sum(i['gross'] for i in group['items']), 3),
                'less': round(sum(i['less'] for i in group['items']), 3),
                'net': round(sum(i['net'] for i in group['items']), 3),
                'amount': round(sum(i['amount'] for i in group['items']), 2),
            },
            'frozen_at': frozen_at,
            'frozen_by': triggered_by,
            'timezone': timezone_name(),
            'issuer': 'NMS FLORA, Hosur',
        }
        digest = payload_digest(payload)
        payload['payload_sha256'] = digest

        pdf_bytes, renderer = render_cycle_bill_pdf(payload)
        pdf_sha = hashlib.sha256(pdf_bytes).hexdigest()
        pdf_path = self._pdf_path(key, group['dealer_name'], bill_no, group['dealer_id'])
        _atomic_write(pdf_path, pdf_bytes)

        recipient = normalize_phone(group['phone'])
        if not recipient:
            initial = STATUS_MISSING_PHONE
            initial_error = 'Dealer WhatsApp number is missing or invalid.'
        elif not sender.configured:
            initial = STATUS_PENDING_CONFIG
            initial_error = 'WhatsApp Cloud API is not configured on this host.'
        else:
            initial = STATUS_QUEUED
            initial_error = None

        dispatch_id = _uuid()
        record = {
            'dispatch_id': dispatch_id,
            'cycle_key': key,
            'period_start': info['period_start'],
            'period_end': info['period_end'],
            'dealer_id': group['dealer_id'],
            'dealer_name': group['dealer_name'],
            'dealer_phone': group['phone'],
            'recipient': recipient,
            'bill_no': bill_no,
            'frozen_at': frozen_at,
            'frozen_by': triggered_by,
            'payload_json': _canonical(payload),
            'payload_sha256': digest,
            'pdf_path': pdf_path,
            'pdf_sha256': pdf_sha,
            'pdf_bytes': len(pdf_bytes),
            'channel': 'WHATSAPP',
            'provider': getattr(sender, 'provider', 'whatsapp_cloud_api'),
            'status': initial,
            'last_error': initial_error,
            'created_at': frozen_at,
        }

        def work(conn):
            cursor = conn.cursor()
            cursor.execute(
                "SELECT dispatch_id FROM cycle_dispatches "
                "WHERE cycle_key = ? AND dealer_id = ?",
                (key, group['dealer_id']),
            )
            if cursor.fetchone():
                return  # a concurrent freeze won the race; never overwrite it
            cursor.execute(
                """
                INSERT INTO cycle_dispatches (
                    dispatch_id, cycle_key, period_start, period_end, dealer_id,
                    dealer_name, dealer_phone, recipient, bill_no, frozen_at,
                    frozen_by, payload_json, payload_sha256, pdf_path, pdf_sha256,
                    pdf_bytes, channel, provider, status, attempts, last_error,
                    created_at
                ) VALUES (
                    :dispatch_id, :cycle_key, :period_start, :period_end, :dealer_id,
                    :dealer_name, :dealer_phone, :recipient, :bill_no, :frozen_at,
                    :frozen_by, :payload_json, :payload_sha256, :pdf_path, :pdf_sha256,
                    :pdf_bytes, :channel, :provider, :status, 0, :last_error,
                    :created_at
                )
                """,
                record,
            )
            self.db._log_audit(
                conn, 'CYCLE_BILL_FROZEN', 'DISPATCH', dispatch_id,
                f"Frozen {key} bill {bill_no} for {group['dealer_name']} "
                f"({len(group['items'])} lines, PDF {len(pdf_bytes)} bytes, "
                f"{renderer} renderer, sha256 {digest[:16]}...)",
                actor=triggered_by,
            )

        self.db.run_write(work)

    def _pdf_path(self, cycle_key, dealer_name, bill_no, dealer_id) -> str:
        folder = os.path.join(self.bills_dir, _slug(cycle_key, 'cycle'))
        os.makedirs(folder, exist_ok=True)
        short = hashlib.sha256(str(dealer_id).encode('utf-8')).hexdigest()[:8]
        name = f"{_slug(dealer_name)}_{_slug(bill_no, 'bill')}_{short}.pdf"
        return os.path.join(folder, name)

    # -------------------------------------------------------------------- runs
    def _claim_run(self, key, info, triggered_by) -> None:
        started = now_iso()

        def work(conn):
            cursor = conn.cursor()
            cursor.execute("SELECT status FROM cycle_dispatch_runs WHERE cycle_key = ?", (key,))
            row = cursor.fetchone()
            if not row:
                cursor.execute(
                    """
                    INSERT INTO cycle_dispatch_runs (
                        cycle_key, period_start, period_end, display_name, status,
                        triggered_by, started_at
                    ) VALUES (?, ?, ?, ?, 'RUNNING', ?, ?)
                    """,
                    (key, info['period_start'], info['period_end'],
                     info['display_name'], triggered_by, started),
                )
                self.db._log_audit(
                    conn, 'CYCLE_FREEZE_STARTED', 'CYCLE', key,
                    f"Started freezing {info['display_name']} dealer bills",
                    actor=triggered_by,
                )

        self.db.run_write(work)

    def _complete_run(self, key) -> None:
        completed = now_iso()

        def work(conn):
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) AS total, "
                "SUM(CASE WHEN status = 'SENT' THEN 1 ELSE 0 END) AS sent, "
                "SUM(CASE WHEN status = 'FAILED' THEN 1 ELSE 0 END) AS failed "
                "FROM cycle_dispatches WHERE cycle_key = ?",
                (key,),
            )
            counts = cursor.fetchone()
            total = counts['total'] or 0
            sent = counts['sent'] or 0
            failed = counts['failed'] or 0
            cursor.execute(
                """
                UPDATE cycle_dispatch_runs
                SET status = 'COMPLETED', completed_at = ?, dealer_count = ?,
                    sent_count = ?, failed_count = ?
                WHERE cycle_key = ?
                """,
                (completed, total, sent, failed, key),
            )

        self.db.run_write(work)

    def _existing_dispatches(self, key) -> List[Dict[str, Any]]:
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT dispatch_id, dealer_id, dealer_name, status, pdf_path "
                "FROM cycle_dispatches WHERE cycle_key = ?",
                (key,),
            )
            return [dict(r) for r in cursor.fetchall()]

    def _get_run(self, key) -> Optional[Dict[str, Any]]:
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM cycle_dispatch_runs WHERE cycle_key = ?", (key,)
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def _latest_run(self) -> Optional[Dict[str, Any]]:
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM cycle_dispatch_runs ORDER BY started_at DESC LIMIT 1"
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def _run_summary(self, key) -> Dict[str, Any]:
        run = self._get_run(key) or {}
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT status, COUNT(*) AS n FROM cycle_dispatches "
                "WHERE cycle_key = ? GROUP BY status",
                (key,),
            )
            counts = {r['status']: r['n'] for r in cursor.fetchall()}
        run = dict(run)
        run['status_counts'] = counts
        run['bills_dir'] = os.path.join(self.bills_dir, _slug(key))
        return run

    # ---------------------------------------------------------------- dispatch
    def dispatch_pending(
        self,
        cycle_key: Optional[str] = None,
        dispatch_ids: Optional[Sequence[str]] = None,
        force: bool = False,
    ) -> Dict[str, Any]:
        """Attempts to send every queued/failed bill for a cycle.

        Sending is claimed under a serialized write (``SENDING``) before the
        external call, so two operators can never send the same bill twice.
        On any failure the row becomes ``FAILED`` with a safe error message and
        the stored PDF is left intact for a later retry.
        """
        with self._dispatch_lock:
            sender = self._sender()
            targets = self._targets(cycle_key, dispatch_ids, force)
            result = {'attempted': 0, 'sent': 0, 'failed': 0, 'skipped': 0, 'results': []}

            for target in targets:
                if target['status'] in COMPLETED_STATUSES:
                    result['skipped'] += 1
                    continue

                phone = target.get('dealer_phone')
                recipient = normalize_phone(phone)
                if not recipient and target.get('dealer_id'):
                    # The dealer may have supplied their WhatsApp number after
                    # the bill was frozen. The bill itself stays unchanged; only
                    # the delivery recipient is refreshed.
                    with self.db.get_connection() as conn:
                        cursor = conn.cursor()
                        cursor.execute(
                            "SELECT phone FROM dealers WHERE dealer_id = ?",
                            (target['dealer_id'],),
                        )
                        row = cursor.fetchone()
                    if row and row['phone']:
                        phone = row['phone']
                        recipient = normalize_phone(phone)
                if not recipient:
                    self._mark(target['dispatch_id'], STATUS_MISSING_PHONE,
                               'Dealer WhatsApp number is missing or invalid.')
                    result['results'].append({
                        'dispatch_id': target['dispatch_id'],
                        'dealer_name': target['dealer_name'],
                        'status': STATUS_MISSING_PHONE,
                    })
                    continue

                if not sender.configured:
                    self._mark(
                        target['dispatch_id'], STATUS_PENDING_CONFIG,
                        'WhatsApp Cloud API is not configured on this host.',
                    )
                    result['results'].append({
                        'dispatch_id': target['dispatch_id'],
                        'dealer_name': target['dealer_name'],
                        'status': STATUS_PENDING_CONFIG,
                    })
                    continue

                if not self._claim(target['dispatch_id']):
                    result['skipped'] += 1
                    continue

                result['attempted'] += 1
                try:
                    pdf_bytes, filename = self._verified_pdf(target)
                    cached_media_id = self._get_cached_media_id(target.get('pdf_sha256'))
                    if hasattr(sender, 'send_cycle_bill_template'):
                        payload_obj = {}
                        try:
                            payload_obj = json.loads(target.get('payload_json') or '{}')
                        except Exception:
                            payload_obj = {}
                        net_amt = (payload_obj.get('totals') or {}).get('amount', 0)
                        cycle_label = format_cycle_label(target.get('cycle_key') or '')
                        response = sender.send_cycle_bill_template(
                            recipient,
                            target.get('dealer_name') or 'Dealer',
                            cycle_label,
                            net_amt,
                            pdf_bytes,
                            filename,
                            media_id=cached_media_id,
                        )
                    else:
                        response = sender.send_document(
                            recipient,
                            pdf_bytes,
                            filename,
                            caption=(
                                f"NMS Flora - Dealer Bill {target['bill_no']} "
                                f"for {target['cycle_key']}"
                            ),
                        )
                except (WhatsAppError, ValueError, OSError) as exc:
                    final_status = self._record_send_failure(
                        target['dispatch_id'],
                        str(exc)[:800],
                        error_code=getattr(exc, 'error_code', None),
                    )
                    result['failed'] += 1
                    result['results'].append({
                        'dispatch_id': target['dispatch_id'],
                        'dealer_name': target['dealer_name'],
                        'status': final_status,
                        'error': str(exc)[:300],
                    })
                    continue
                except Exception as exc:  # never crash the scheduler
                    logger.exception("Unexpected dispatch failure")
                    self._record_send_failure(
                        target['dispatch_id'],
                        f"Unexpected error: {exc}"[:800],
                    )
                    result['failed'] += 1
                    continue

                returned_media_id = (response or {}).get('media_id') or cached_media_id
                if returned_media_id and target.get('pdf_sha256'):
                    self._cache_media_id(
                        target['pdf_sha256'], returned_media_id, filename
                    )
                self._mark(
                    target['dispatch_id'], STATUS_SENT, None,
                    recipient=recipient,
                    provider_message_id=(response or {}).get('message_id'),
                    media_id=returned_media_id,
                )
                result['sent'] += 1
                result['results'].append({
                    'dispatch_id': target['dispatch_id'],
                    'dealer_name': target['dealer_name'],
                    'status': STATUS_SENT,
                    'media_id': returned_media_id,
                })

            if cycle_key:
                self._complete_run_if_has_bills(cycle_key)
                self._upsert_cycle_ready_notification(cycle_key)
                result['cycle'] = self._run_summary(cycle_key)
            else:
                for ck in {t.get('cycle_key') for t in targets if t.get('cycle_key')}:
                    self._upsert_cycle_ready_notification(ck)
            return result

    def _targets(self, cycle_key, dispatch_ids, force) -> List[Dict[str, Any]]:
        clauses = []
        params: List[Any] = []
        if dispatch_ids:
            clauses.append(
                "dispatch_id IN (%s)" % ','.join('?' for _ in dispatch_ids)
            )
            params.extend(list(dispatch_ids))
        if cycle_key:
            clauses.append("cycle_key = ?")
            params.append(cycle_key)

        allowed = list(ACTIVE_STATUSES if force else (STATUS_QUEUED, STATUS_FAILED))
        if not force and not dispatch_ids:
            # Once credentials are configured, bills that were parked waiting
            # for WhatsApp setup become sendable without a manual click.
            try:
                if self._sender().configured:
                    allowed.append(STATUS_PENDING_CONFIG)
            except Exception:
                pass
            clauses.append("status IN (%s)" % ','.join('?' for _ in allowed))
            params.extend(allowed)

        query = "SELECT * FROM cycle_dispatches"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY dealer_name ASC"

        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            rows = [dict(r) for r in cursor.fetchall()]

        if not force and not dispatch_ids:
            max_attempts = _env_int('NMS_FLORA_DISPATCH_MAX_ATTEMPTS', DEFAULT_MAX_ATTEMPTS)
            now_str = now_iso()
            rows = [
                r for r in rows
                if (r.get('attempts') or 0) < max_attempts
                and (not r.get('next_retry_at') or r.get('next_retry_at') <= now_str)
            ]
        return rows

    def _claim(self, dispatch_id: str) -> bool:
        claimed = {'ok': False}
        stamp = now_iso()
        stale_before = (
            clock_now() - timedelta(minutes=STALE_SENDING_MINUTES)
        ).isoformat()

        def work(conn):
            cursor = conn.cursor()
            cursor.execute(
                "SELECT status FROM cycle_dispatches WHERE dispatch_id = ?",
                (dispatch_id,),
            )
            row = cursor.fetchone()
            if not row or row['status'] in COMPLETED_STATUSES:
                return
            # A SENDING row is only re-claimable if its attempt is stale, so
            # two operators/processes can never both send the same bill.
            cursor.execute(
                "UPDATE cycle_dispatches SET status = ?, attempts = attempts + 1, "
                "last_attempt_at = ?, last_error = NULL, next_retry_at = NULL "
                "WHERE dispatch_id = ? AND ("
                "  status IN (?, ?, ?, ?) OR "
                "  (status = ? AND (last_attempt_at IS NULL OR last_attempt_at < ?))"
                ")",
                (
                    STATUS_SENDING, stamp, dispatch_id,
                    STATUS_QUEUED, STATUS_FAILED, STATUS_FAILED_MANUAL, STATUS_PENDING_CONFIG,
                    STATUS_SENDING, stale_before,
                ),
            )
            claimed['ok'] = cursor.rowcount == 1

        self.db.run_write(work)
        return claimed['ok']

    def _get_cached_media_id(self, pdf_sha256: Optional[str]) -> Optional[str]:
        if not pdf_sha256:
            return None
        with self.db.get_connection() as conn:
            row = conn.execute(
                "SELECT media_id FROM whatsapp_media_cache WHERE pdf_sha256 = ?",
                (pdf_sha256,),
            ).fetchone()
            return row['media_id'] if row else None

    def _cache_media_id(self, pdf_sha256: str, media_id: str, filename: str) -> None:
        if not pdf_sha256 or not media_id:
            return
        stamp = now_iso()

        def work(conn):
            conn.execute(
                "INSERT OR REPLACE INTO whatsapp_media_cache (pdf_sha256, media_id, filename, created_at) "
                "VALUES (?, ?, ?, ?)",
                (pdf_sha256, media_id, filename, stamp),
            )

        self.db.run_write(work)

    def _record_send_failure(
        self,
        dispatch_id: str,
        error: str,
        error_code: Optional[str] = None,
    ) -> str:
        max_attempts = _env_int('NMS_FLORA_DISPATCH_MAX_ATTEMPTS', DEFAULT_MAX_ATTEMPTS)
        info = {'status': STATUS_FAILED, 'dealer_name': '', 'cycle_key': '', 'bill_no': ''}

        def work(conn):
            cur = conn.cursor()
            cur.execute(
                "SELECT attempts, dealer_name, cycle_key, bill_no FROM cycle_dispatches WHERE dispatch_id = ?",
                (dispatch_id,),
            )
            row = cur.fetchone()
            attempts = int((row['attempts'] if row else 1) or 1)
            if row:
                info['dealer_name'] = row['dealer_name']
                info['cycle_key'] = row['cycle_key']
                info['bill_no'] = row['bill_no']
            if attempts >= max_attempts:
                status = STATUS_FAILED_MANUAL
                next_retry = None
            else:
                status = STATUS_FAILED
                backoff_secs = 60 * (2 ** max(0, attempts - 1))
                next_retry = (clock_now() + timedelta(seconds=backoff_secs)).isoformat()
            info['status'] = status
            cur.execute(
                "UPDATE cycle_dispatches SET status = ?, last_error = ?, error_code = ?, "
                "next_retry_at = ? WHERE dispatch_id = ?",
                (status, error, error_code, next_retry, dispatch_id),
            )
            if status == STATUS_FAILED_MANUAL:
                self.db._log_audit(
                    conn, 'DISPATCH_FAILED_MANUAL', 'DISPATCH', dispatch_id,
                    f"Bill {info['bill_no']} for {info['dealer_name']} marked FAILED_MANUAL after {attempts} attempts: {error}",
                    actor='DISPATCH',
                )

        self.db.run_write(work)
        if info['status'] == STATUS_FAILED_MANUAL:
            self._notify_owner_manual_failure(info, error)
        return info['status']

    def _notify_owner_manual_failure(self, info: Dict[str, Any], error: str) -> None:
        owner_phone = normalize_phone(get_owner_whatsapp_number())
        if not owner_phone:
            return
        sender = self._sender()
        if not getattr(sender, 'configured', False) or not hasattr(sender, 'send_text'):
            return
        msg = (
            f"[NMS Flora WhatsApp Alert]\n"
            f"Delivery permanently failed (FAILED_MANUAL) for {info.get('dealer_name')} "
            f"(Bill #{info.get('bill_no')}, Cycle {info.get('cycle_key')}).\n"
            f"Error: {error[:250]}"
        )
        try:
            sender.send_text(owner_phone, msg)
        except Exception as exc:
            logger.error("Owner alert on FAILED_MANUAL failed: %s", exc)

    def _mark(
        self,
        dispatch_id: str,
        status: str,
        error: Optional[str],
        recipient: Optional[str] = None,
        provider_message_id: Optional[str] = None,
        media_id: Optional[str] = None,
    ) -> None:
        stamp = now_iso()

        def work(conn):
            cursor = conn.cursor()
            if status == STATUS_SENT:
                cursor.execute(
                    "UPDATE cycle_dispatches SET status = ?, delivery_status = 'SENT', sent_at = ?, "
                    "last_error = NULL, error_code = NULL, next_retry_at = NULL, "
                    "recipient = COALESCE(?, recipient), "
                    "provider_message_id = COALESCE(?, provider_message_id), "
                    "media_id = COALESCE(?, media_id) "
                    "WHERE dispatch_id = ?",
                    (status, stamp, recipient, provider_message_id, media_id, dispatch_id),
                )
            else:
                cursor.execute(
                    "UPDATE cycle_dispatches SET status = ?, last_error = ?, "
                    "recipient = COALESCE(?, recipient) WHERE dispatch_id = ?",
                    (status, error, recipient, dispatch_id),
                )

        self.db.run_write(work)

    def _verified_pdf(self, target: Dict[str, Any]):
        path = target.get('pdf_path') or ''
        if not path or not os.path.isfile(path):
            raise ValueError("Stored bill PDF is missing; the issued bill was not sent.")
        with open(path, 'rb') as handle:
            data = handle.read()
        expected = target.get('pdf_sha256') or ''
        actual = hashlib.sha256(data).hexdigest()
        if expected and actual != expected:
            raise ValueError(
                "Stored bill PDF failed its SHA-256 integrity check; nothing was sent."
            )
        filename = f"NMS_Flora_Bill_{_slug(target.get('bill_no'), 'bill')}.pdf"
        return data, filename

    def retry_dispatch(self, dispatch_id: str) -> Dict[str, Any]:
        """Re-queues one bill and attempts it again immediately."""
        if not dispatch_id:
            raise ValueError("dispatch_id is required.")

        def work(conn):
            cursor = conn.cursor()
            cursor.execute(
                "SELECT status FROM cycle_dispatches WHERE dispatch_id = ?",
                (dispatch_id,),
            )
            row = cursor.fetchone()
            if not row:
                raise ValueError("Unknown dispatch id.")
            if row['status'] in COMPLETED_STATUSES:
                return
            cursor.execute(
                "UPDATE cycle_dispatches SET status = ?, last_error = NULL, error_code = NULL, next_retry_at = NULL "
                "WHERE dispatch_id = ?",
                (STATUS_QUEUED, dispatch_id),
            )

        self.db.run_write(work)
        return self.dispatch_pending(dispatch_ids=[dispatch_id], force=True)

    def _complete_run_if_has_bills(self, cycle_key: str) -> None:
        self._complete_run(cycle_key)

    # ------------------------------------------------------------------ queries
    def list_dispatches(self, cycle_key: Optional[str] = None) -> Dict[str, Any]:
        query = (
            "SELECT dispatch_id, cycle_key, period_start, period_end, dealer_id, "
            "dealer_name, dealer_phone, recipient, bill_no, frozen_at, frozen_by, "
            "payload_json, payload_sha256, pdf_path, pdf_sha256, pdf_bytes, channel, provider, "
            "status, attempts, last_attempt_at, sent_at, provider_message_id, "
            "media_id, delivery_status, error_code, next_retry_at, delivered_at, read_at, "
            "last_error, COALESCE(print_status, 'NOT_PRINTED') AS print_status, "
            "printed_at, created_at "
            "FROM cycle_dispatches"
        )
        params: List[Any] = []
        if cycle_key:
            parse_cycle_key(cycle_key)
            query += " WHERE cycle_key = ?"
            params.append(cycle_key)
        query += " ORDER BY dealer_name ASC"
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            rows = []
            for r in cursor.fetchall():
                d = dict(r)
                if not d.get('print_status'):
                    d['print_status'] = PRINT_STATUS_NOT_PRINTED
                if d.get('payload_json'):
                    try:
                        d['payload'] = json.loads(d['payload_json'])
                    except Exception:
                        d['payload'] = None
                rows.append(d)
        return {
            'cycle_key': cycle_key,
            'run': self._get_run(cycle_key) if cycle_key else self._latest_run(),
            'dispatches': rows,
        }

    def get_dispatch(self, dispatch_id: str) -> Dict[str, Any]:
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM cycle_dispatches WHERE dispatch_id = ?",
                (dispatch_id,),
            )
            row = cursor.fetchone()
        if not row:
            raise ValueError("Unknown dispatch id.")
        record = dict(row)
        if not record.get('print_status'):
            record['print_status'] = PRINT_STATUS_NOT_PRINTED
        record.pop('payload_json', None)
        return record

    # ---------------------------------------------------- cycle_ready & print
    def _upsert_cycle_ready_notification(self, cycle_key: str) -> Optional[Dict[str, Any]]:
        """Creates or refreshes the 'cycle_ready' owner notification for a cycle."""
        if not cycle_key:
            return None
        stamp = now_iso()
        notif_id = f"cycle_ready:{cycle_key}"

        def work(conn):
            cursor = conn.cursor()
            cursor.execute(
                "SELECT dispatch_id, dealer_id, dealer_name, bill_no, status, "
                "COALESCE(print_status, 'NOT_PRINTED') AS print_status, payload_json "
                "FROM cycle_dispatches WHERE cycle_key = ? ORDER BY dealer_name ASC",
                (cycle_key,),
            )
            rows = cursor.fetchall()
            pending = []
            for r in rows:
                is_sent = r['status'] in COMPLETED_STATUSES
                is_printed = (r['print_status'] or PRINT_STATUS_NOT_PRINTED) == PRINT_STATUS_PRINTED
                if not is_sent and not is_printed:
                    net_amt = 0.0
                    try:
                        p = json.loads(r['payload_json'] or '{}')
                        net_amt = float((p.get('totals') or {}).get('amount') or 0)
                    except Exception:
                        pass
                    pending.append({
                        'dispatch_id': r['dispatch_id'],
                        'dealer_id': r['dealer_id'],
                        'dealer_name': r['dealer_name'],
                        'bill_no': r['bill_no'],
                        'status': r['status'],
                        'print_status': r['print_status'] or PRINT_STATUS_NOT_PRINTED,
                        'amount': net_amt,
                    })

            pending_json = json.dumps(pending, ensure_ascii=False)
            title = f"Cycle {cycle_key} Ready ({len(pending)} pending)"
            message = (
                f"{len(pending)} dealer bill(s) for {cycle_key} are not yet printed or sent on WhatsApp."
                if pending
                else f"All dealer bills for {cycle_key} have been printed or sent."
            )
            new_status = 'UNREAD' if pending else 'READ'

            cursor.execute(
                "SELECT status FROM owner_notifications WHERE notification_id = ?",
                (notif_id,),
            )
            existing = cursor.fetchone()
            if existing:
                eff_status = existing['status']
                if eff_status == 'DISMISSED' and not pending:
                    eff_status = 'DISMISSED'
                elif not pending:
                    eff_status = 'READ'
                elif eff_status != 'DISMISSED':
                    eff_status = 'UNREAD'
                cursor.execute(
                    """
                    UPDATE owner_notifications
                    SET title = ?, message = ?, pending_dealers_json = ?,
                        status = ?, updated_at = ?
                    WHERE notification_id = ?
                    """,
                    (title, message, pending_json, eff_status, stamp, notif_id),
                )
            else:
                cursor.execute(
                    """
                    INSERT INTO owner_notifications (
                        notification_id, notification_type, cycle_key, title, message,
                        pending_dealers_json, status, created_at, updated_at
                    ) VALUES (?, 'cycle_ready', ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (notif_id, cycle_key, title, message, pending_json, new_status, stamp, stamp),
                )
            return {
                'notification_id': notif_id,
                'notification_type': 'cycle_ready',
                'cycle_key': cycle_key,
                'pending_count': len(pending),
                'pending_dealers': pending,
            }

        return self.db.run_write(work)

    def list_owner_notifications(self, include_read: bool = False) -> Dict[str, Any]:
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            if include_read:
                cursor.execute(
                    "SELECT * FROM owner_notifications ORDER BY updated_at DESC"
                )
            else:
                cursor.execute(
                    "SELECT * FROM owner_notifications WHERE status != 'DISMISSED' ORDER BY updated_at DESC"
                )
            items = []
            unread_count = 0
            for r in cursor.fetchall():
                d = dict(r)
                try:
                    d['pending_dealers'] = json.loads(d.get('pending_dealers_json') or '[]')
                except Exception:
                    d['pending_dealers'] = []
                d['pending_count'] = len(d['pending_dealers'])
                if d.get('status') == 'UNREAD' and (d['pending_count'] > 0 or d.get('notification_type') != 'cycle_ready'):
                    unread_count += 1
                items.append(d)
        return {'notifications': items, 'unread_count': unread_count}

    def acknowledge_notification(self, notification_id: str, actor: str = 'OWNER') -> Dict[str, Any]:
        stamp = now_iso()

        def work(conn):
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE owner_notifications SET status = 'DISMISSED', updated_at = ? WHERE notification_id = ?",
                (stamp, notification_id),
            )
            if cursor.rowcount == 0:
                raise ValueError(f"Notification {notification_id} not found.")
            self.db._log_audit(
                conn, 'ACK_NOTIFICATION', 'NOTIFICATION', notification_id,
                f"Owner notification dismissed by {actor}", actor=actor,
            )

        self.db.run_write(work)
        return {'success': True, 'notification_id': notification_id, 'status': 'DISMISSED'}

    def mark_printed(
        self,
        cycle_key: Optional[str] = None,
        dispatch_ids: Optional[Sequence[str]] = None,
        actor: str = 'OWNER',
    ) -> Dict[str, Any]:
        """Marks frozen dealer bills as PRINTED and refreshes cycle_ready notification."""
        if not cycle_key and not dispatch_ids:
            raise ValueError("cycle_key or dispatch_ids is required.")
        if cycle_key:
            parse_cycle_key(cycle_key)
        stamp = now_iso()
        affected_cycles = set()

        def work(conn):
            cursor = conn.cursor()
            if dispatch_ids:
                placeholders = ','.join('?' for _ in dispatch_ids)
                cursor.execute(
                    f"SELECT dispatch_id, cycle_key FROM cycle_dispatches WHERE dispatch_id IN ({placeholders})",
                    list(dispatch_ids),
                )
                rows = cursor.fetchall()
                for r in rows:
                    if r['cycle_key']:
                        affected_cycles.add(r['cycle_key'])
                cursor.execute(
                    f"UPDATE cycle_dispatches SET print_status = ?, printed_at = ? WHERE dispatch_id IN ({placeholders})",
                    [PRINT_STATUS_PRINTED, stamp] + list(dispatch_ids),
                )
                updated = cursor.rowcount
            else:
                affected_cycles.add(cycle_key)
                cursor.execute(
                    "UPDATE cycle_dispatches SET print_status = ?, printed_at = ? WHERE cycle_key = ?",
                    (PRINT_STATUS_PRINTED, stamp, cycle_key),
                )
                updated = cursor.rowcount

            self.db._log_audit(
                conn, 'CYCLE_BILLS_PRINTED', 'CYCLE', cycle_key or ','.join(dispatch_ids or []),
                f"Marked {updated} cycle bill(s) PRINTED", actor=actor,
            )
            return updated

        updated_count = self.db.run_write(work)
        for ck in affected_cycles:
            self._upsert_cycle_ready_notification(ck)
        return {'success': True, 'updated': updated_count, 'print_status': PRINT_STATUS_PRINTED}

    def build_print_pack_pdf(
        self,
        cycle_key: str,
        mark_printed: bool = True,
        actor: str = 'OWNER',
    ):
        """Builds ONE duplex-safe merged A4 PDF for all dealer bills in cycle_key."""
        info = parse_cycle_key(cycle_key)
        key = info['cycle_key']
        dispatches = self.list_dispatches(key).get('dispatches') or []
        if not dispatches:
            # Freeze existing ledger rows if any exist for this cycle
            self.freeze_cycle(key, triggered_by=actor, dispatch=False)
            dispatches = self.list_dispatches(key).get('dispatches') or []

        payloads = []
        for d in dispatches:
            if d.get('payload'):
                payloads.append(d['payload'])
            elif d.get('payload_json'):
                payloads.append(json.loads(d['payload_json']))

        pdf_bytes, renderer = render_cycle_print_pack_pdf(payloads)
        if mark_printed and dispatches:
            self.mark_printed(cycle_key=key, actor=actor)
        filename = f"NMS_Flora_Print_Pack_{_slug(key, 'cycle')}.pdf"
        return pdf_bytes, filename, len(payloads), renderer

    def download_pdf(self, dispatch_id: str):
        """Returns (bytes, filename, sha256) for a frozen bill PDF."""
        with self.db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT bill_no, dealer_name, pdf_path, pdf_sha256 "
                "FROM cycle_dispatches WHERE dispatch_id = ?",
                (dispatch_id,),
            )
            row = cursor.fetchone()
        if not row:
            raise ValueError("Unknown dispatch id.")
        path = row['pdf_path'] or ''
        if not os.path.isfile(path):
            raise ValueError("Stored bill PDF is missing.")
        with open(path, 'rb') as handle:
            data = handle.read()
        actual = hashlib.sha256(data).hexdigest()
        if row['pdf_sha256'] and actual != row['pdf_sha256']:
            raise ValueError("Stored bill PDF failed its integrity check.")
        filename = (
            f"NMS_Flora_{_slug(row['dealer_name'])}_{_slug(row['bill_no'], 'bill')}.pdf"
        )
        return data, filename, actual

    # ----------------------------------------------------- webhooks & costs
    @staticmethod
    def _estimate_message_cost(pricing: Optional[Dict[str, Any]]) -> tuple:
        """Calculates category and Decimal estimated cost from Meta webhook pricing."""
        pricing = pricing if isinstance(pricing, dict) else {}
        category = str(pricing.get('category') or 'utility').strip().lower() or 'utility'
        billable = bool(pricing.get('billable', True))
        currency = str(pricing.get('currency') or 'INR').strip().upper() or 'INR'
        pricing_model = str(pricing.get('pricing_model') or 'PMP').strip()

        if 'cost' in pricing and pricing['cost'] is not None:
            try:
                cost = Decimal(str(pricing['cost'])).quantize(Decimal('0.0001'))
                return category, pricing_model, billable, cost, currency
            except (InvalidOperation, ValueError):
                pass
        if not billable:
            return category, pricing_model, False, Decimal('0.0000'), currency

        # Default Meta India per-message rates (INR) configurable via env
        rate_map = {
            'utility': Decimal(os.environ.get('NMS_FLORA_COST_UTILITY_INR', '0.115')),
            'authentication': Decimal(os.environ.get('NMS_FLORA_COST_AUTH_INR', '0.115')),
            'marketing': Decimal(os.environ.get('NMS_FLORA_COST_MARKETING_INR', '0.78')),
            'service': Decimal(os.environ.get('NMS_FLORA_COST_SERVICE_INR', '0.00')),
        }
        cost = rate_map.get(category, Decimal('0.115')).quantize(Decimal('0.0001'))
        return category, pricing_model, billable, cost, currency

    def ingest_whatsapp_webhook(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Ingests Meta WhatsApp Cloud API delivery & pricing webhooks."""
        if not isinstance(payload, dict):
            raise ValueError("Webhook payload must be a JSON object.")

        max_attempts = _env_int('NMS_FLORA_DISPATCH_MAX_ATTEMPTS', DEFAULT_MAX_ATTEMPTS)
        updated = 0
        costs_logged = 0
        manual_failures: List[tuple] = []

        def work(conn):
            nonlocal updated, costs_logged
            cur = conn.cursor()
            stamp = now_iso()

            for entry in (payload.get('entry') or []):
                for change in (entry.get('changes') or []):
                    val = change.get('value') or {}
                    for st in (val.get('statuses') or []):
                        msg_id = (st.get('id') or '').strip()
                        raw_status = (st.get('status') or '').strip().lower()
                        recipient = st.get('recipient_id') or ''
                        if not msg_id:
                            continue

                        cur.execute(
                            "SELECT * FROM cycle_dispatches WHERE provider_message_id = ?",
                            (msg_id,),
                        )
                        row = cur.fetchone()
                        dispatch_id = row['dispatch_id'] if row else None

                        errors = st.get('errors') or []
                        err_code = None
                        err_msg = None
                        if errors and isinstance(errors[0], dict):
                            err_code = str(errors[0].get('code') or '')
                            err_msg = str(
                                errors[0].get('title')
                                or errors[0].get('message')
                                or errors[0].get('error_data', {}).get('details', '')
                                or f"Error {err_code}"
                            )[:800]

                        if row:
                            if raw_status == 'sent':
                                cur.execute(
                                    "UPDATE cycle_dispatches SET status = ?, delivery_status = 'SENT', "
                                    "sent_at = COALESCE(sent_at, ?) WHERE dispatch_id = ? AND status NOT IN ('DELIVERED', 'READ')",
                                    (STATUS_SENT, stamp, dispatch_id),
                                )
                            elif raw_status == 'delivered':
                                cur.execute(
                                    "UPDATE cycle_dispatches SET status = ?, delivery_status = 'DELIVERED', "
                                    "delivered_at = COALESCE(delivered_at, ?), last_error = NULL, error_code = NULL "
                                    "WHERE dispatch_id = ? AND status != 'READ'",
                                    (STATUS_DELIVERED, stamp, dispatch_id),
                                )
                            elif raw_status == 'read':
                                cur.execute(
                                    "UPDATE cycle_dispatches SET status = ?, delivery_status = 'READ', "
                                    "delivered_at = COALESCE(delivered_at, ?), read_at = COALESCE(read_at, ?), "
                                    "last_error = NULL, error_code = NULL WHERE dispatch_id = ?",
                                    (STATUS_READ, stamp, stamp, dispatch_id),
                                )
                            elif raw_status == 'failed':
                                attempts = int(row['attempts'] or 1)
                                if attempts >= max_attempts:
                                    new_st = STATUS_FAILED_MANUAL
                                    next_retry = None
                                    manual_failures.append((
                                        {
                                            'dealer_name': row['dealer_name'],
                                            'bill_no': row['bill_no'],
                                            'cycle_key': row['cycle_key'],
                                        },
                                        err_msg or f"Webhook failure code {err_code}",
                                    ))
                                else:
                                    new_st = STATUS_FAILED
                                    backoff = 60 * (2 ** max(0, attempts - 1))
                                    next_retry = (clock_now() + timedelta(seconds=backoff)).isoformat()
                                cur.execute(
                                    "UPDATE cycle_dispatches SET status = ?, delivery_status = 'FAILED', "
                                    "error_code = ?, last_error = COALESCE(?, last_error), next_retry_at = ? "
                                    "WHERE dispatch_id = ?",
                                    (new_st, err_code, err_msg, next_retry, dispatch_id),
                                )
                            updated += 1
                            self.db._log_audit(
                                conn, 'WHATSAPP_WEBHOOK_STATUS', 'DISPATCH', dispatch_id,
                                f"Webhook status={raw_status} msg_id={msg_id} error_code={err_code or '-'}",
                                actor='META_WEBHOOK',
                            )

                        # Log per-message pricing metadata if provided (avoid duplicate per msg_id + category)
                        pricing = st.get('pricing')
                        if isinstance(pricing, dict):
                            category, model, billable, cost_dec, currency = self._estimate_message_cost(pricing)
                            existing_cost = cur.execute(
                                "SELECT cost_id FROM messaging_costs WHERE provider_message_id = ? AND category = ?",
                                (msg_id, category),
                            ).fetchone()
                            if not existing_cost:
                                billing_month = stamp[:7]
                                cur.execute(
                                    """
                                    INSERT INTO messaging_costs (
                                        cost_id, dispatch_id, provider_message_id, recipient,
                                        category, pricing_model, billable, estimated_cost,
                                        currency, billing_month, raw_pricing_json, created_at
                                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                    """,
                                    (
                                        _uuid(), dispatch_id, msg_id, recipient,
                                        category, model, 1 if billable else 0, float(cost_dec),
                                        currency, billing_month, json.dumps(pricing), stamp,
                                    ),
                                )
                                costs_logged += 1

        self.db.run_write(work)
        for info, err in manual_failures:
            self._notify_owner_manual_failure(info, err)
        return {'success': True, 'updated': updated, 'costs_logged': costs_logged}

    def get_monthly_messaging_costs(self, year_month: Optional[str] = None) -> Dict[str, Any]:
        month_val = (year_month or now_iso()[:7]).strip()
        with self.db.get_connection() as conn:
            rows = conn.execute(
                """
                SELECT category, currency, COUNT(*) AS message_count,
                       SUM(CASE WHEN billable = 1 THEN 1 ELSE 0 END) AS billable_count,
                       COALESCE(SUM(estimated_cost), 0) AS total_cost
                FROM messaging_costs
                WHERE billing_month = ?
                GROUP BY category, currency
                ORDER BY category ASC
                """,
                (month_val,),
            ).fetchall()
        total_dec = Decimal('0.00')
        total_msgs = 0
        by_category = []
        currency = 'INR'
        for r in rows:
            cat_cost = Decimal(str(r['total_cost'] or 0)).quantize(Decimal('0.0001'))
            total_dec += cat_cost
            total_msgs += int(r['message_count'] or 0)
            currency = r['currency'] or currency
            by_category.append({
                'category': r['category'],
                'currency': currency,
                'message_count': int(r['message_count'] or 0),
                'billable_count': int(r['billable_count'] or 0),
                'total_cost': float(cat_cost),
            })
        return {
            'month': month_val,
            'currency': currency,
            'total_messages': total_msgs,
            'total_cost': float(total_dec.quantize(Decimal('0.01'))),
            'by_category': by_category,
        }

    # ---------------------------------------------------------------- scheduler
    def auto_dispatch_due(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        """Scheduler entry point: freezes/sends only the latest closed cycle."""
        if not auto_dispatch_enabled():
            return {'auto': False, 'reason': 'NMS_FLORA_AUTO_DISPATCH is off.'}
        info = latest_completed_cycle(now=now)
        if not info:
            return {'auto': True, 'reason': 'No completed cycle is due yet.'}
        run = self._get_run(info['cycle_key'])
        if not run:
            logger.info("Auto-freezing completed cycle %s", info['cycle_key'])
            result = self.freeze_cycle(info['cycle_key'], triggered_by='AUTO')
        else:
            result = self.dispatch_pending(info['cycle_key'])
        result['auto'] = True
        result['cycle_key'] = info['cycle_key']
        return result


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _uuid() -> str:
    import uuid
    return str(uuid.uuid4())


def _atomic_write(path: str, data: bytes) -> None:
    """Writes the PDF once, via a temp file + atomic rename."""
    directory = os.path.dirname(path) or '.'
    os.makedirs(directory, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix='.bill_', suffix='.pdf', dir=directory)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except Exception:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


class DispatchScheduler:
    """Daemon thread that freezes/sends the latest closed cycle automatically."""

    def __init__(self, manager: CycleDispatchManager, interval: Optional[int] = None):
        self.manager = manager
        self.interval = interval or _env_int(
            'NMS_FLORA_DISPATCH_INTERVAL', DEFAULT_INTERVAL_SECONDS
        )
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> 'DispatchScheduler':
        if self._thread and self._thread.is_alive():
            return self
        self._thread = threading.Thread(
            target=self._run, name='nms-flora-dispatch', daemon=True
        )
        self._thread.start()
        logger.info("Cycle bill dispatch scheduler started (every %ss)", self.interval)
        return self

    def _run(self) -> None:
        # A brief initial delay lets the HTTP server finish opening the ledger.
        if self._stop.wait(3):
            return
        while not self._stop.is_set():
            try:
                self.manager.auto_dispatch_due()
            except Exception:
                logger.exception("Cycle dispatch scheduler iteration failed")
            if self._stop.wait(self.interval):
                break

    def stop(self) -> None:
        self._stop.set()


def start_dispatch_scheduler(manager: CycleDispatchManager, interval: Optional[int] = None):
    if not auto_dispatch_enabled():
        logger.info("Automatic cycle dispatch disabled by NMS_FLORA_AUTO_DISPATCH=0")
        return None
    return DispatchScheduler(manager, interval=interval).start()
