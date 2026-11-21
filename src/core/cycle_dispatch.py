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
from typing import Any, Dict, List, Optional, Sequence

from core.billing_cycle import BillingCycleManager
from core.clock import get_timezone, now as clock_now, now_iso, timezone_name
from core.pdf_render import render_cycle_bill_pdf
from core.whatsapp import WhatsAppCloudSender, WhatsAppError, normalize_phone

logger = logging.getLogger("nms_flora.cycle_dispatch")

CYCLE_RE = re.compile(r'^(\d{4})-(\d{2})-(H1|H2)$')
DEFAULT_GRACE_MINUTES = 5
DEFAULT_INTERVAL_SECONDS = 60
DEFAULT_MAX_ATTEMPTS = 5
STALE_SENDING_MINUTES = 10

STATUS_QUEUED = 'QUEUED'
STATUS_SENDING = 'SENDING'
STATUS_SENT = 'SENT'
STATUS_FAILED = 'FAILED'
STATUS_PENDING_CONFIG = 'PENDING_CONFIG'
STATUS_MISSING_PHONE = 'MISSING_PHONE'

ACTIVE_STATUSES = (STATUS_QUEUED, STATUS_FAILED, STATUS_PENDING_CONFIG, STATUS_SENDING)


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
                if target['status'] == STATUS_SENT:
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
                    self._mark(target['dispatch_id'], STATUS_FAILED, str(exc)[:800])
                    result['failed'] += 1
                    result['results'].append({
                        'dispatch_id': target['dispatch_id'],
                        'dealer_name': target['dealer_name'],
                        'status': STATUS_FAILED,
                        'error': str(exc)[:300],
                    })
                    continue
                except Exception as exc:  # never crash the scheduler
                    logger.exception("Unexpected dispatch failure")
                    self._mark(
                        target['dispatch_id'], STATUS_FAILED,
                        f"Unexpected error: {exc}"[:800],
                    )
                    result['failed'] += 1
                    continue

                self._mark(
                    target['dispatch_id'], STATUS_SENT, None,
                    recipient=recipient,
                    provider_message_id=(response or {}).get('message_id'),
                )
                result['sent'] += 1
                result['results'].append({
                    'dispatch_id': target['dispatch_id'],
                    'dealer_name': target['dealer_name'],
                    'status': STATUS_SENT,
                })

            if cycle_key:
                self._complete_run_if_has_bills(cycle_key)
                result['cycle'] = self._run_summary(cycle_key)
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
            rows = [r for r in rows if (r.get('attempts') or 0) < max_attempts]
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
            if not row or row['status'] == STATUS_SENT:
                return
            # A SENDING row is only re-claimable if its attempt is stale, so
            # two operators/processes can never both send the same bill.
            cursor.execute(
                "UPDATE cycle_dispatches SET status = ?, attempts = attempts + 1, "
                "last_attempt_at = ?, last_error = NULL "
                "WHERE dispatch_id = ? AND ("
                "  status IN (?, ?, ?) OR "
                "  (status = ? AND (last_attempt_at IS NULL OR last_attempt_at < ?))"
                ")",
                (
                    STATUS_SENDING, stamp, dispatch_id,
                    STATUS_QUEUED, STATUS_FAILED, STATUS_PENDING_CONFIG,
                    STATUS_SENDING, stale_before,
                ),
            )
            claimed['ok'] = cursor.rowcount == 1

        self.db.run_write(work)
        return claimed['ok']

    def _mark(
        self,
        dispatch_id: str,
        status: str,
        error: Optional[str],
        recipient: Optional[str] = None,
        provider_message_id: Optional[str] = None,
    ) -> None:
        stamp = now_iso()

        def work(conn):
            cursor = conn.cursor()
            if status == STATUS_SENT:
                cursor.execute(
                    "UPDATE cycle_dispatches SET status = ?, sent_at = ?, "
                    "last_error = NULL, recipient = COALESCE(?, recipient), "
                    "provider_message_id = COALESCE(?, provider_message_id) "
                    "WHERE dispatch_id = ?",
                    (status, stamp, recipient, provider_message_id, dispatch_id),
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
            if row['status'] == STATUS_SENT:
                return
            cursor.execute(
                "UPDATE cycle_dispatches SET status = ?, last_error = NULL "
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
            "last_error, created_at "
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
        record.pop('payload_json', None)
        return record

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
