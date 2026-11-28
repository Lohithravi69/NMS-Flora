"""
NMS Flora - Web Application & REST API Server
Built with Python standard library http.server (no external dependencies needed).
Provides:
- Autocomplete search APIs (Customers, Dealers, Flower Varieties)
- Live calculation preview endpoint (strict 10-kg block rule)
- Daily transaction recording & Lot distribution
- Bill acknowledgment and permanent void (nothing is ever deleted)
- Specific Dealer Print view (A4 2-dealers per sheet with duplex)
- 15-Day Cycle CSV Snapshot Exports (Master, Customer, Dealer with SHA-256)
- Owner Approval Queue for Billing Change Requests
- Permanent transaction revision history and audit-chain verification
"""

import http.server
from http.server import HTTPServer, ThreadingHTTPServer
import socketserver
import json
import urllib.parse
import os
import re
import socket
import sys
import io
import csv
import hashlib
import logging
import traceback
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from storage.database import DatabaseManager, StaleRowError
from storage.archive import ArchiveManager
from core.approvals import ApprovalManager
from core.backup import NightlyBackupManager, start_backup_scheduler
from core.calculation import calculate_line_item, parse_bag_weights
from core.lot_allocation import LotAllocationManager
from core.billing_cycle import BillingCycleManager
from core.clock import now, now_iso, today_str, month_str, timezone_name
from core.cycle_dispatch import (
    CycleDispatchManager,
    parse_cycle_key,
    start_dispatch_scheduler,
)
from core.daily_reminder import DailyReminderManager, start_daily_reminder_scheduler
from core.preflight import PreflightConfigError, validate_preflight_env
from core.whatsapp import normalize_phone

PORT = int(os.environ.get('PORT', '8080'))
ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '../..'))
DB_FILE = os.environ.get(
    'NMS_FLORA_DB',
    os.path.abspath(os.path.join(os.path.dirname(__file__), '../../nms_flora.db')),
)
if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
    STATIC_DIR = os.path.join(sys._MEIPASS, 'web', 'static')
    if not os.path.exists(STATIC_DIR):
        STATIC_DIR = os.path.join(sys._MEIPASS, 'static')
else:
    STATIC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), 'static'))
ARCHIVE_DIR = os.environ.get(
    'NMS_FLORA_ARCHIVE',
    os.path.abspath(os.path.join(os.path.dirname(__file__), '../../archive')),
)
LOCAL_DIR = os.environ.get(
    'NMS_FLORA_LOCAL_DIR',
    os.path.abspath(os.path.join(os.path.dirname(__file__), '../../local_data')),
)

MAX_BODY_BYTES = 2 * 1024 * 1024  # 2 MB is plenty for a daily entry payload.

logger = logging.getLogger("nms_flora")

# Module-level fallback used only when a handler is constructed without a
# configured server (e.g. an ad-hoc call). The real server always attaches
# one shared set of managers in run_server(), so no per-request DB objects.
_default_managers = {}


def _fallback_managers():
    if not _default_managers:
        db = DatabaseManager(DB_FILE, local_dir=LOCAL_DIR)
        _default_managers['db'] = db
        _default_managers['archive'] = ArchiveManager(db, archive_dir=ARCHIVE_DIR)
        _default_managers['approvals'] = ApprovalManager(db)
        _default_managers['dispatch'] = CycleDispatchManager(db)
        _default_managers['backup'] = NightlyBackupManager(db, archive_dir=ARCHIVE_DIR)
        _default_managers['reminder'] = DailyReminderManager(db)
    return _default_managers


def _csv_safe(value):
    """Neutralises spreadsheet formula injection in free-text cells."""
    if isinstance(value, str) and value and value[0] in ('=', '+', '-', '@', '\t', '\r'):
        return "'" + value
    return value


def _safe_filename(name: str, fallback: str = "download.csv") -> str:
    cleaned = re.sub(r'[^A-Za-z0-9._-]+', '_', name or '').strip('._')
    return cleaned or fallback


def get_public_base_url(headers=None) -> str:
    """Returns canonical base URL from NMS_FLORA_PUBLIC_URL or host/LAN fallback."""
    configured = (os.environ.get('NMS_FLORA_PUBLIC_URL') or '').strip().rstrip('/')
    if configured:
        if not configured.startswith(('http://', 'https://')):
            configured = 'https://' + configured
        return configured

    tunnel = (os.environ.get('NMS_FLORA_TUNNEL_URL') or '').strip().rstrip('/')
    if tunnel:
        return tunnel

    if headers is not None:
        host = (headers.get('X-Forwarded-Host') or headers.get('Host') or '').strip()
        if host:
            proto = (headers.get('X-Forwarded-Proto') or '').strip() or ('https' if host.endswith('.trycloudflare.com') else 'http')
            return f"{proto}://{host}"

    port = int(os.environ.get('PORT', '8080'))
    lan = _lan_addresses(port)
    return lan[0] if lan else f"http://localhost:{port}"


class NMSFloraHandler(http.server.SimpleHTTPRequestHandler):

    server_version = "NMSFlora/2.0"

    def __init__(self, *args, **kwargs):
        server = kwargs.get('server') or (args[2] if len(args) > 2 else None)
        managers = None
        if server is not None and getattr(server, 'db', None) is not None:
            managers = {
                'db': server.db,
                'archive': getattr(server, 'archive', None),
                'approvals': getattr(server, 'approvals', None),
                'dispatch': getattr(server, 'dispatch', None),
                'backup': getattr(server, 'backup', None),
                'reminder': getattr(server, 'reminder', None),
            }
        if managers is None:
            managers = _fallback_managers()
        self.db = managers['db']
        self.archive = managers['archive']
        self.approvals = managers['approvals']
        self.dispatch = managers.get('dispatch')
        self.backup = managers.get('backup') or NightlyBackupManager(self.db, archive_dir=ARCHIVE_DIR)
        self.reminder = managers.get('reminder')
        super().__init__(*args, directory=STATIC_DIR, **kwargs)

    # ---------------------------------------------------------------- helpers
    def _dispatch(self):
        d = getattr(self, 'dispatch', None)
        if d is None:
            d = getattr(getattr(self, 'server', None), 'dispatch', None)
        if d is None:
            d = CycleDispatchManager(self.db)
            self.dispatch = d
        return d

    def _backup(self):
        b = getattr(self, 'backup', None)
        if b is None:
            b = getattr(getattr(self, 'server', None), 'backup', None)
        if b is None:
            arch_dir = getattr(getattr(self, 'archive', None), 'archive_dir', None) or ARCHIVE_DIR
            b = NightlyBackupManager(self.db, archive_dir=arch_dir)
            self.backup = b
        return b

    def _reminder(self):
        r = getattr(self, 'reminder', None)
        if r is None:
            r = getattr(getattr(self, 'server', None), 'reminder', None)
        if r is None:
            r = DailyReminderManager(self.db)
            self.reminder = r
        return r

    def log_message(self, fmt, *args):
        logger.info("%s - %s", self.address_string(), fmt % args)

    def end_headers(self):
        # The service worker, manifest, and HTML app shell must never be served
        # stale, otherwise devices keep an outdated offline shell or old cache.
        path = urllib.parse.urlparse(getattr(self, 'path', '')).path
        if path in ('/sw.js', '/manifest.json', '/index.html', '/', '') or path.endswith('.html'):
            self.send_header('Cache-Control', 'no-cache, no-store, must-revalidate, max-age=0')
            self.send_header('Pragma', 'no-cache')
            self.send_header('Expires', '0')
        if path in ('/sw.js', '/manifest.json'):
            self.send_header('Service-Worker-Allowed', '/')
        super().end_headers()

    def _send_json(self, data, status: int = 200):
        body = json.dumps(data, default=str).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, PUT, DELETE, PATCH, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Cache-Control', 'no-cache, no-store, must-revalidate, max-age=0')
        self.send_header('Pragma', 'no-cache')
        self.send_header('Expires', '0')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, exc: Exception, status: int = 400):
        if isinstance(exc, StaleRowError):
            self._send_json({'error': 'stale', 'server_row': exc.server_row}, status=409)
        elif isinstance(exc, (ValueError, KeyError, TypeError)):
            self._send_json({'error': str(exc)}, status=400)
        else:
            logger.error("Unhandled API error: %s\n%s", exc, traceback.format_exc())
            self._send_json(
                {'error': 'Internal server error. The operation was rolled back.'},
                status=500,
            )

    def _read_json_body(self):
        try:
            length = int(self.headers.get('Content-Length', 0) or 0)
        except (TypeError, ValueError):
            raise ValueError("Invalid Content-Length header.")
        if length > MAX_BODY_BYTES:
            raise ValueError("Request body is too large.")
        raw = self.rfile.read(length) if length else b''
        if not raw:
            return {}
        try:
            parsed = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("Request body must be valid UTF-8 JSON.")
        if not isinstance(parsed, dict):
            raise ValueError("Request body must be a JSON object.")
        return parsed

    @staticmethod
    def _tx_id_from_path(path: str):
        parts = [p for p in path.split('/') if p]
        # /api/transactions/<tx_id>[/action]
        if len(parts) >= 3 and parts[0] == 'api' and parts[1] == 'transactions':
            return urllib.parse.unquote(parts[2]), parts[3] if len(parts) > 3 else None
        return None, None

    # -------------------------------------------------------------- HTTP verbs
    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, PUT, DELETE, PATCH, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Content-Length', '0')
        self.end_headers()

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        path = url.path
        query = urllib.parse.parse_qs(url.query)

        if path.startswith('/api/'):
            try:
                self._handle_api_get(path, query)
            except Exception as exc:
                self._send_error_json(exc)
        elif path == '/manifest.json':
            self._serve_dynamic_manifest()
        elif path == '/sw.js':
            self._serve_dynamic_sw()
        else:
            if path in ('/', ''):
                self.path = '/index.html'
            super().do_GET()

    def _serve_dynamic_manifest(self):
        manifest_path = os.path.join(STATIC_DIR, 'manifest.json')
        with open(manifest_path, 'r', encoding='utf-8') as f:
            manifest = json.load(f)
        base_url = get_public_base_url(self.headers)
        parsed = urllib.parse.urlparse(base_url)
        prefix = parsed.path.rstrip('/')
        scope = (prefix + '/') if prefix else '/'
        manifest['scope'] = scope
        manifest['start_url'] = scope
        manifest['id'] = base_url + '/'
        body = json.dumps(manifest, indent=2, ensure_ascii=False).encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/manifest+json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _serve_dynamic_sw(self):
        sw_path = os.path.join(STATIC_DIR, 'sw.js')
        with open(sw_path, 'r', encoding='utf-8') as f:
            sw_text = f.read()
        base_url = get_public_base_url(self.headers)
        digest = hashlib.sha256(base_url.encode('utf-8')).hexdigest()[:10]
        sw_text = re.sub(
            r"const CACHE_NAME\s*=\s*['\"][^'\"]+['\"];",
            f"const CACHE_NAME = 'nms-flora-cache-{digest}-v6';",
            sw_text,
            count=1,
        )
        body = sw_text.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/javascript; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path.startswith('/api/'):
            try:
                data = self._read_json_body()
                self._handle_api_post(path, data)
            except Exception as exc:
                self._send_error_json(exc)
        else:
            self.send_error(404, "Not Found")

    def do_PUT(self):
        path = urllib.parse.urlparse(self.path).path
        if not path.startswith('/api/'):
            self.send_error(404, "Not Found")
            return
        try:
            data = self._read_json_body()
            if path == '/api/transactions/update':
                tx_id = data.get('transaction_id')
            else:
                tx_id, action = self._tx_id_from_path(path)
                if action not in (None, 'update'):
                    raise ValueError("Unknown transaction action.")
            if not tx_id:
                raise ValueError("transaction_id is required.")
            res = self.db.update_transaction_entry(
                transaction_id=tx_id,
                line_id=data.get('line_id'),
                serial_no=data.get('serial_no') or data.get('dealer_serial_no'),
                dealer_name=data.get('dealer_name'),
                dealer_id=data.get('dealer_id'),
                flower_name=data.get('flower_name'),
                flower_id=data.get('flower_id'),
                print_code=data.get('print_code'),
                quantity=data.get('quantity'),
                rate=data.get('rate'),
                payment_type=data.get('payment_type'),
                reason=data.get('reason', ''),
                apply_reduction=True,
                operator=data.get('operator', 'OPERATOR'),
                expected_row_version=data.get('row_version', data.get('expected_row_version')),
                expected_line_version=data.get('line_row_version', data.get('expected_line_version')),
            )
            self._send_json({'success': True, 'transaction': res})
        except Exception as exc:
            self._send_error_json(exc)

    def do_PATCH(self):
        path = urllib.parse.urlparse(self.path).path
        if not path.startswith('/api/'):
            self.send_error(404, "Not Found")
            return
        try:
            data = self._read_json_body()
            tx_id, action = self._tx_id_from_path(path)
            if action != 'acknowledge' or not tx_id:
                self.send_error(404, "Endpoint not found")
                return
            success = self.db.acknowledge_bill(
                tx_id,
                data.get('acknowledged_by', 'OPERATOR_ACK'),
                expected_row_version=data.get('row_version', data.get('expected_row_version')),
            )
            self._send_json({'success': success, 'transaction_id': tx_id})
        except Exception as exc:
            self._send_error_json(exc)

    def do_DELETE(self):
        url = urllib.parse.urlparse(self.path)
        if not url.path.startswith('/api/'):
            self.send_error(404, "Not Found")
            return
        try:
            tx_id, action = self._tx_id_from_path(url.path)
            if not tx_id or action not in (None, 'void'):
                raise ValueError("Unknown transaction endpoint.")
            query = urllib.parse.parse_qs(url.query)
            reason = query.get('reason', [''])[0]
            operator = query.get('operator', ['OPERATOR'])[0]
            success = self.db.void_transaction(tx_id, operator, reason)
            self._send_json({
                'success': success,
                'transaction_id': tx_id,
                'voided': success,
                'message': 'Record marked CANCELLED; nothing was deleted.',
            })
        except Exception as exc:
            self._send_error_json(exc)

    # ---------------------------------------------------------------- GET API
    def _handle_api_get(self, path: str, query: dict):
        if path in ('/api/health', '/api/ping'):
            self._send_json({
                'status': 'ok',
                'service': 'NMS Flora',
                'server_time': now_iso(),
                'timezone': timezone_name(),
                'dual_storage': bool(getattr(self.db, 'mirror', None)),
                'startup_health': getattr(self.db, 'startup_health', None),
            })

        elif path == '/api/backup/status':
            self._send_json(self._backup().status())

        elif path == '/api/reminders/status':
            self._send_json(self._reminder().status())

        elif path == '/api/server-time':
            current = now()
            self._send_json({
                'iso': current.isoformat(),
                'date': current.strftime('%Y-%m-%d'),
                'month': current.strftime('%Y-%m'),
                'time': current.strftime('%H:%M:%S'),
                'epoch_ms': int(current.timestamp() * 1000),
                'timezone': timezone_name(),
                'utc_offset_seconds': int(current.utcoffset().total_seconds()),
            })

        elif path == '/api/sync/state':
            date_val = query.get('date', [''])[0].strip() or None
            state = self.db.get_sync_state(date_val)
            self._send_json(state)

        elif path == '/api/system/network':
            ips = []
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                try:
                    s.connect(('8.8.8.8', 80))
                    primary = s.getsockname()[0]
                    if primary and primary != '127.0.0.1':
                        ips.append(primary)
                except Exception:
                    pass
                finally:
                    s.close()
                hostname = socket.gethostname()
                for ip in socket.gethostbyname_ex(hostname)[2]:
                    if ip not in ips and not ip.startswith('127.'):
                        ips.append(ip)
            except Exception:
                pass
            port = int(os.environ.get('PORT', 8080))
            tunnel_url = os.environ.get('NMS_FLORA_TUNNEL_URL', '').strip()
            if not tunnel_url:
                local_dir = getattr(self.db, 'local_dir', 'local_data')
                url_file = os.path.join(local_dir, 'tunnel_url.txt')
                if os.path.isfile(url_file):
                    try:
                        with open(url_file, 'r', encoding='utf-8') as f:
                            tunnel_url = f.read().strip()
                    except Exception:
                        pass
            if not tunnel_url:
                log_file = os.path.join(ROOT_DIR, 'backups', 'tunnel.log')
                if os.path.isfile(log_file):
                    try:
                        import re
                        with open(log_file, 'r', encoding='utf-8') as f:
                            content = f.read()
                            matches = re.findall(r'https://[-a-zA-Z0-9\.]*\.trycloudflare\.com', content)
                            if matches:
                                tunnel_url = matches[-1]
                    except Exception:
                        pass

            public_url = (os.environ.get('NMS_FLORA_PUBLIC_URL') or '').strip().rstrip('/')
            if public_url and not public_url.startswith(('http://', 'https://')):
                public_url = 'https://' + public_url
            canonical_url = public_url or get_public_base_url(self.headers)
            if not tunnel_url and public_url:
                tunnel_url = public_url

            self._send_json({
                'lan_ips': ips,
                'port': port,
                'urls': [public_url] if public_url else [f'http://{ip}:{port}' for ip in ips],
                'local_url': f'http://localhost:{port}',
                'hostname': socket.gethostname(),
                'tunnel_url': tunnel_url,
                'public_url': public_url or canonical_url,
                'canonical_base_url': canonical_url,
            })

        elif path == '/api/system/qrcode':
            text = query.get('text', [''])[0].strip()
            if not text:
                text = get_public_base_url(self.headers)
            from core.qr_svg import generate_qr_svg
            try:
                svg_content = generate_qr_svg(text)
            except Exception as e:
                svg_content = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 60"><text x="10" y="35" fill="red">QR Error: {e}</text></svg>'
            encoded = svg_content.encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'image/svg+xml; charset=utf-8')
            self.send_header('Content-Length', str(len(encoded)))
            self.send_header('Cache-Control', 'public, max-age=3600')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            self.wfile.write(encoded)
            return

        elif path == '/api/mirror/status':
            mirror = getattr(self.db, 'mirror', None)
            if mirror is None:
                self._send_json({'enabled': False, 'error': 'Local mirror is not available.'})
            else:
                status = mirror.status()
                status['enabled'] = True
                self._send_json(status)

        elif path == '/api/mirror/download':
            mirror = getattr(self.db, 'mirror', None)
            if mirror is None or not os.path.exists(mirror.snapshot_path):
                self.send_error(404, "Local snapshot not found")
                return
            with open(mirror.snapshot_path, 'rb') as f:
                content = f.read()
            filename = f"NMS_Flora_Snapshot_{today_str()}.db"
            self.send_response(200)
            self.send_header('Content-Type', 'application/vnd.sqlite3')
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
            self.send_header('Content-Length', str(len(content)))
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(content)

        elif path == '/api/transactions':

            date_filter = query.get('date', [None])[0]
            if date_filter:
                records = self.db.get_daily_dealer_records(date_filter)
                self._send_json({
                    'date': date_filter,
                    'count': len(records),
                    'total_gross': sum(float(r.get('original_quantity') or 0) for r in records),
                    'total_reduction': sum(float(r.get('reduction_quantity') or 0) for r in records),
                    'total_net': sum(float(r.get('billable_quantity') or 0) for r in records),
                    'total_amount': sum(float(r.get('amount') or 0) for r in records),
                    'records': records,
                })
            else:
                party_type = query.get('type', ['DEALER'])[0].upper()
                party_id = query.get('party_id', [None])[0]
                self._send_json(self.db.get_register(party_type, party_id))

        elif path == '/api/daily-batch':
            date_filter = query.get('date', [today_str()])[0]
            sections = self.db.get_daily_dealer_sections(date_filter)
            records = self.db.get_daily_dealer_records(date_filter)
            self._send_json({
                'batch': self.db.get_daily_batch(date_filter),
                'sections': sections,
                'records': records,
                'summary': {
                    'dealer_count': len(sections),
                    'item_count': len(records),
                    'total_gross': sum(float(s['total_gross']) for s in sections),
                    'total_less': sum(float(s['total_less']) for s in sections),
                    'total_net': sum(float(s['total_net']) for s in sections),
                    'total_amount': sum(float(s['total_amount']) for s in sections),
                },
            })

        elif path in ('/api/dealers/next-serial', '/api/serial/next'):
            date_filter = query.get('date', [today_str()])[0]
            next_sl = self.db.get_next_serial_no(date_filter)
            self._send_json({
                'date': date_filter,
                'next_serial_no': next_sl,
                'next_dealer_serial_no': next_sl,
            })

        elif path == '/api/customers':
            q = query.get('q', [''])[0].lower()
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                if q:
                    cursor.execute(
                        "SELECT * FROM customers WHERE LOWER(customer_name) LIKE ? OR LOWER(location) LIKE ? "
                        "ORDER BY customer_name",
                        (f"%{q}%", f"%{q}%"),
                    )
                else:
                    cursor.execute("SELECT * FROM customers ORDER BY customer_name")
                rows = [dict(r) for r in cursor.fetchall()]
            self._send_json(rows)

        elif path == '/api/dealers':
            q = query.get('q', [''])[0].strip().lower()
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                if q:
                    cursor.execute(
                        "SELECT * FROM dealers WHERE LOWER(dealer_name) LIKE ? OR LOWER(location) LIKE ? "
                        "ORDER BY dealer_name",
                        (f"%{q}%", f"%{q}%"),
                    )
                else:
                    cursor.execute("SELECT * FROM dealers ORDER BY dealer_name")
                rows = [dict(r) for r in cursor.fetchall()]
            self._send_json(rows)

        elif path in ('/api/cycle/status', '/api/dispatch/status'):
            self._send_json(self._dispatch().status())

        elif path == '/api/cycle/dispatches':
            self._send_json(
                self._dispatch().list_dispatches(query.get('cycle_key', [None])[0])
            )

        elif path == '/api/cycle/print-pack':
            cycle_key = (query.get('cycle_key', [''])[0] or '').strip()
            if not cycle_key:
                raise ValueError("cycle_key is required.")
            mark_printed = str(query.get('mark_printed', ['1'])[0]).strip() != '0'
            pdf_bytes, filename, _count, _renderer = self._dispatch().build_print_pack_pdf(
                cycle_key, mark_printed=mark_printed
            )
            self.send_response(200)
            self.send_header('Content-Type', 'application/pdf')
            self.send_header('Content-Disposition', f'inline; filename="{filename}"')
            self.send_header('Content-Length', str(len(pdf_bytes)))
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(pdf_bytes)
            return

        elif path == '/api/owner/notifications':
            include_read = str(query.get('all', ['0'])[0]).strip() == '1'
            self._send_json(self._dispatch().list_owner_notifications(include_read=include_read))

        elif path == '/api/messaging/costs':
            month_val = query.get('month', [''])[0].strip() or None
            self._send_json(self._dispatch().get_monthly_messaging_costs(month_val))

        elif path == '/api/webhooks/whatsapp':
            mode = query.get('hub.mode', [''])[0]
            token = query.get('hub.verify_token', [''])[0]
            challenge = query.get('hub.challenge', [''])[0]
            expected = os.environ.get('NMS_FLORA_WHATSAPP_VERIFY_TOKEN', '').strip()
            if mode == 'subscribe' and (not expected or token == expected):
                body = challenge.encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'text/plain; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_error(403, "Webhook verification failed")
            return

        elif path.startswith('/api/cycle/dispatch/'):
            parts = [p for p in path.split('/') if p]
            dispatch_id = urllib.parse.unquote(parts[3]) if len(parts) > 3 else ''
            if not dispatch_id:
                raise ValueError("dispatch_id is required.")
            if len(parts) >= 5 and parts[4] == 'pdf':
                data, filename, _sha = self._dispatch().download_pdf(dispatch_id)
                self.send_response(200)
                self.send_header('Content-Type', 'application/pdf')
                self.send_header(
                    'Content-Disposition', f'attachment; filename="{filename}"'
                )
                self.send_header('Content-Length', str(len(data)))
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.end_headers()
                self.wfile.write(data)
            else:
                self._send_json(self._dispatch().get_dispatch(dispatch_id))

        elif path == '/api/flowers':
            q = query.get('q', [''])[0].strip().lower()
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                if q:
                    cursor.execute(
                        "SELECT * FROM flower_varieties WHERE LOWER(flower_name) LIKE ? "
                        "OR LOWER(print_code) LIKE ? ORDER BY flower_name",
                        (f"%{q}%", f"%{q}%"),
                    )
                else:
                    cursor.execute("SELECT * FROM flower_varieties ORDER BY flower_name")
                rows = [dict(r) for r in cursor.fetchall()]
            self._send_json(rows)

        elif path == '/api/registers':
            party_type = query.get('type', ['DEALER'])[0].upper()
            party_id = query.get('party_id', [None])[0]
            date_filter = query.get('date', [None])[0]
            start_date = query.get('start_date', [None])[0]
            end_date = query.get('end_date', [None])[0]
            cycle_half = query.get('cycle_half', [None])[0]
            year_month = query.get('month', [None])[0]

            if year_month and cycle_half:
                try:
                    y, m = [int(x) for x in year_month.split('-')]
                    import calendar
                    _, last_day = calendar.monthrange(y, m)
                    if cycle_half == 'H1':
                        start_date = f"{year_month}-01"
                        end_date = f"{year_month}-15"
                    else:
                        start_date = f"{year_month}-16"
                        end_date = f"{year_month}-{last_day:02d}"
                except Exception:
                    raise ValueError("month must be YYYY-MM and cycle_half must be H1 or H2.")

            self._send_json(self.db.get_register(
                party_type, party_id, tx_date=date_filter,
                start_date=start_date, end_date=end_date,
            ))

        elif path == '/api/revisions':
            tx_id = query.get('transaction_id', [''])[0]
            if not tx_id:
                raise ValueError("transaction_id is required.")
            self._send_json({
                'transaction_id': tx_id,
                'revisions': self.db.get_transaction_revisions(tx_id),
            })

        elif path == '/api/audit/verify':
            self._send_json(self.db.verify_audit_chain())

        elif path == '/api/monthly-bill/csv':
            year_month = query.get('month', [month_str()])[0]
            rows = [
                r for r in self.db.get_monthly_bill_rows(year_month)
                if r.get('bill_status') != 'CANCELLED'
            ]

            output = io.StringIO()
            writer = csv.writer(output)
            writer.writerow([
                'Serial No', 'Bill Number', 'Date', 'Dealer Name',
                'Particulars (Variety)', 'Print Code', 'Gross Qty (kg)',
                'Less (kg)', 'Net Qty (kg)', 'Rate (Rs/kg)', 'Amount (Rs)',
                'Payment Type', 'Committed At',
            ])
            for idx, r in enumerate(rows, start=1):
                name = r.get('flower_name_snapshot') or ''
                pcode = r.get('print_code_snapshot') or (name[0].upper() if name else 'F')
                writer.writerow([
                    idx,
                    r.get('transaction_number') or '',
                    r.get('transaction_date') or '',
                    _csv_safe(r.get('party_name_snapshot') or ''),
                    _csv_safe(name),
                    _csv_safe(pcode),
                    f"{float(r.get('original_quantity') or 0):.3f}",
                    f"{float(r.get('reduction_quantity') or 0):.3f}",
                    f"{float(r.get('billable_quantity') or 0):.3f}",
                    f"{float(r.get('rate_per_unit') or 0):.2f}",
                    f"{float(r.get('amount') or 0):.2f}",
                    _csv_safe(r.get('payment_type') or 'CREDIT'),
                    r.get('created_at') or '',
                ])
            content = output.getvalue().encode('utf-8')
            filename = _safe_filename(
                f"NMS_Flora_Monthly_Bill_{year_month.replace('-', '_')}.csv",
                "NMS_Flora_Monthly_Bill.csv",
            )

            self.send_response(200)
            self.send_header('Content-Type', 'text/csv; charset=utf-8')
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
            self.send_header('Content-Length', str(len(content)))
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(content)

        elif path == '/api/monthly-bill/summary':
            year_month = query.get('month', [month_str()])[0]
            rows = [
                r for r in self.db.get_monthly_bill_rows(year_month)
                if r.get('bill_status') != 'CANCELLED'
            ]
            self._send_json({
                'month': year_month,
                'total_records': len(rows),
                'unique_dealers': len({r.get('party_name_snapshot') for r in rows}),
                'total_quantity_kg': round(sum(float(r.get('original_quantity') or 0) for r in rows), 3),
                'total_net_quantity_kg': round(sum(float(r.get('billable_quantity') or 0) for r in rows), 3),
                'total_amount_inr': round(sum(float(r.get('amount') or 0) for r in rows), 2),
            })

        elif path == '/api/data/retention':
            self._send_json(self.db.get_retention_status())

        elif path == '/api/approvals':
            self._send_json(self.approvals.get_pending_requests())

        elif path == '/api/archive/list':
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT * FROM csv_exports ORDER BY created_at DESC, version DESC")
                rows = [dict(r) for r in cursor.fetchall()]
            self._send_json(rows)

        elif path == '/api/archive/verify':
            export_id = query.get('id', [''])[0]
            if not export_id:
                raise ValueError("Archive export id is required.")
            self._send_json({
                'export_id': export_id,
                'valid': self.archive.verify_file_integrity(export_id),
            })

        elif path == '/api/archive/download':
            export_id = query.get('id', [''])[0]
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT file_name, file_path FROM csv_exports WHERE export_id = ?",
                    (export_id,),
                )
                row = cursor.fetchone()
            if not row or not os.path.exists(row['file_path']):
                self.send_error(404, "Archive file not found")
                return
            with open(row['file_path'], 'rb') as f:
                content = f.read()
            filename = _safe_filename(row['file_name'], "archive.csv")
            self.send_response(200)
            self.send_header('Content-Type', 'text/csv; charset=utf-8')
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
            self.send_header('Content-Length', str(len(content)))
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(content)

        elif path == '/api/stats':
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT COUNT(*), COALESCE(SUM(total_amount), 0) FROM transactions "
                    "WHERE party_type='CUSTOMER' AND bill_status != 'CANCELLED'"
                )
                cust_cnt, cust_amt = cursor.fetchone()
                cursor.execute(
                    "SELECT COUNT(*), COALESCE(SUM(total_amount), 0) FROM transactions "
                    "WHERE party_type='DEALER' AND bill_status != 'CANCELLED'"
                )
                dealer_cnt, dealer_amt = cursor.fetchone()
                cursor.execute(
                    "SELECT COUNT(*) FROM transactions WHERE bill_status='PENDING'"
                )
                pending_cnt = cursor.fetchone()[0]
                cursor.execute(
                    "SELECT COUNT(*) FROM change_requests WHERE status='PENDING'"
                )
                pending_approvals = cursor.fetchone()[0]
                cursor.execute(
                    "SELECT COUNT(*) FROM transactions WHERE bill_status='CANCELLED'"
                )
                voided_cnt = cursor.fetchone()[0]
            self._send_json({
                'customer_count': cust_cnt, 'customer_total': cust_amt,
                'dealer_count': dealer_cnt, 'dealer_total': dealer_amt,
                'pending_acknowledgments': pending_cnt,
                'pending_approvals': pending_approvals,
                'voided_count': voided_cnt,
            })

        elif path in ('/api/calculate', '/api/calc/preview'):
            qty = query.get('qty', query.get('quantity', ['0']))[0]
            rate = query.get('rate', ['0'])[0]
            calc = calculate_line_item(qty, rate, apply_reduction=True)
            self._send_json({k: float(v) if hasattr(v, 'as_tuple') else v for k, v in calc.items()})

        else:
            self.send_error(404, "Endpoint not found")

    # --------------------------------------------------------------- POST API
    def _handle_api_post(self, path: str, data: dict):
        if path in ('/api/calculate', '/api/calc/preview'):
            calc = calculate_line_item(
                data.get('quantity', 0), data.get('rate', 0), apply_reduction=True
            )
            self._send_json({k: float(v) if hasattr(v, 'as_tuple') else v for k, v in calc.items()})

        elif path == '/api/dealers':
            name = (data.get('name') or data.get('dealer_name') or '').strip().upper()
            res = self.db.get_or_create_dealer(
                name, location=data.get('location') or 'Hosur', phone=data.get('phone') or ''
            )
            self._send_json({'success': True, 'dealer': res})

        elif path == '/api/flowers':
            res = self.db.get_or_create_flower(
                data.get('name') or data.get('flower_name') or '',
                unit=data.get('unit') or 'kg',
                print_code=data.get('print_code'),
                suggested_rate=data.get('suggested_rate'),
            )
            self._send_json({'success': True, 'flower': res})

        elif path in ('/api/transactions', '/api/transactions/direct'):
            if 'quantity' not in data or 'rate' not in data:
                raise ValueError("quantity and rate are required.")
            result = self.db.record_direct_transaction(
                party_type=data.get('party_type', 'DEALER'),
                party_id=data.get('dealer_id') or data.get('party_id'),
                tx_date=data.get('transaction_date') or data.get('date'),
                flower_id=data.get('flower_id'),
                quantity_input=data['quantity'],
                rate=data['rate'],
                payment_type=data.get('payment_type', 'CREDIT'),
                serial_no=data.get('serial_no') or data.get('dealer_serial_no'),
                dealer_serial_no=data.get('serial_no') or data.get('dealer_serial_no'),
                dealer_name=data.get('dealer_name'),
                flower_name=data.get('flower_name'),
                print_code=data.get('print_code'),
                # The 10-kg block reduction is the confirmed business rule and
                # is always enforced; a client cannot bypass it.
                apply_reduction=True,
                operator=data.get('operator', 'OPERATOR'),
            )
            result['calculation'] = {
                k: float(v) if hasattr(v, 'as_tuple') else v
                for k, v in result['calculation'].items()
            }
            self._send_json(result)

        elif path == '/api/sync/push':
            operations = data.get('operations', [])
            client_id = data.get('client_id', 'offline_device')
            id_map = {}
            processed_count = 0
            for op in operations:
                action = (op.get('action') or '').upper()
                if action == 'CREATE':
                    p = op.get('payload', {})
                    temp_id = op.get('temp_id')
                    tx_date = p.get('transaction_date') or p.get('date') or today_str()
                    d_name = (p.get('dealer_name') or '').strip().upper()
                    f_name = (p.get('flower_name') or '').strip()
                    sl_val = p.get('serial_no') or p.get('dealer_serial_no')

                    # Check whether this data is already stored in the DB:
                    existing_id = None
                    with self.db.get_connection() as conn:
                        cursor = conn.cursor()
                        # 1. Check if audit events already recorded this offline_id
                        if temp_id:
                            cursor.execute(
                                "SELECT entity_id FROM audit_events WHERE actor LIKE ? OR details LIKE ? LIMIT 1",
                                (f"%offline_id:{temp_id}%", f"%offline_id:{temp_id}%")
                            )
                            found = cursor.fetchone()
                            if found:
                                existing_id = found[0]

                        # 2. Check if a bill matching this date, dealer, serial, flower already exists
                        if not existing_id and d_name and f_name and sl_val:
                            try:
                                sl_int = int(sl_val)
                                cursor.execute("""
                                    SELECT t.transaction_id
                                    FROM transactions t
                                    JOIN transaction_lines tl ON t.transaction_id = tl.transaction_id
                                    WHERE t.transaction_date = ?
                                      AND UPPER(t.party_name_snapshot) = ?
                                      AND t.dealer_serial_no = ?
                                      AND tl.flower_name_snapshot = ?
                                      AND t.bill_status != 'CANCELLED'
                                    LIMIT 1
                                """, (tx_date, d_name, sl_int, f_name))
                                found_match = cursor.fetchone()
                                if found_match:
                                    existing_id = found_match[0]
                            except (ValueError, TypeError):
                                pass

                    if existing_id:
                        # DATA ALREADY STORED: map id and skip creating duplicate
                        if temp_id:
                            id_map[temp_id] = existing_id
                        processed_count += 1
                        continue

                    # DATA NOT STORED YET: write in database
                    op_tag = f"SYNC:{client_id} offline_id:{temp_id}" if temp_id else f"SYNC:{client_id}"
                    res = self.db.record_direct_transaction(
                        party_type=p.get('party_type', 'DEALER'),
                        party_id=p.get('dealer_id') or p.get('party_id'),
                        tx_date=tx_date,
                        flower_id=p.get('flower_id'),
                        quantity_input=p.get('quantity'),
                        rate=p.get('rate'),
                        payment_type=p.get('payment_type', 'CREDIT'),
                        serial_no=sl_val,
                        dealer_serial_no=sl_val,
                        dealer_name=p.get('dealer_name'),
                        flower_name=p.get('flower_name'),
                        print_code=p.get('print_code'),
                        apply_reduction=True,
                        operator=op_tag,
                    )
                    if temp_id and res.get('transaction_id'):
                        id_map[temp_id] = res['transaction_id']
                    processed_count += 1
                elif action == 'UPDATE':
                    target_id = op.get('transaction_id')
                    real_id = id_map.get(target_id, target_id)
                    p = op.get('payload', {})
                    expected_rv = op.get('row_version', op.get('expected_row_version', p.get('row_version', p.get('expected_row_version'))))
                    expected_lv = op.get('line_row_version', op.get('expected_line_version', p.get('line_row_version', p.get('expected_line_version'))))
                    self.db.update_transaction_entry(
                        transaction_id=real_id,
                        serial_no=p.get('serial_no') or p.get('dealer_serial_no'),
                        dealer_name=p.get('dealer_name'),
                        dealer_id=p.get('dealer_id'),
                        flower_name=p.get('flower_name'),
                        print_code=p.get('print_code'),
                        quantity=p.get('quantity'),
                        rate=p.get('rate'),
                        apply_reduction=True,
                        operator=p.get('operator', f"SYNC:{client_id}"),
                        reason=op.get('reason') or p.get('reason') or 'Offline update sync',
                        expected_row_version=expected_rv,
                        expected_line_version=expected_lv,
                    )
                    processed_count += 1
                elif action == 'VOID':
                    target_id = op.get('transaction_id')
                    real_id = id_map.get(target_id, target_id)
                    reason = op.get('reason') or 'Offline void sync'
                    expected_rv = op.get('row_version', op.get('expected_row_version'))
                    self.db.void_transaction(
                        real_id,
                        operator=f"SYNC:{client_id}",
                        reason=reason,
                        expected_row_version=expected_rv,
                    )
                    processed_count += 1
            sync_info = self.db.get_sync_state()
            self._send_json({
                'success': True,
                'synced_count': processed_count,
                'id_map': id_map,
                'version': sync_info['version'],
                'active_transactions': sync_info['active_transactions'],
            })

        elif path in ('/api/transactions/update', '/api/transactions/edit'):
            tx_id = data.get('transaction_id')
            if not tx_id:
                raise ValueError("transaction_id is required.")
            res = self.db.update_transaction_entry(
                transaction_id=tx_id,
                line_id=data.get('line_id'),
                serial_no=data.get('serial_no') or data.get('dealer_serial_no'),
                dealer_name=data.get('dealer_name'),
                dealer_id=data.get('dealer_id'),
                flower_name=data.get('flower_name'),
                flower_id=data.get('flower_id'),
                print_code=data.get('print_code'),
                quantity=data.get('quantity'),
                rate=data.get('rate'),
                payment_type=data.get('payment_type'),
                reason=data.get('reason', ''),
                apply_reduction=True,
                operator=data.get('operator', 'OPERATOR'),
                expected_row_version=data.get('row_version', data.get('expected_row_version')),
                expected_line_version=data.get('line_row_version', data.get('expected_line_version')),
            )
            self._send_json({'success': True, 'transaction': res})

        elif path == '/api/daily-batch/save':
            batch = self.db.save_daily_batch(
                data.get('date', today_str()),
                data.get('operator', 'OPERATOR'),
            )
            self._send_json({'success': True, 'batch': batch})

        elif path == '/api/daily-batch/authenticate':
            batch = self.db.authenticate_daily_batch(
                data.get('date', today_str()),
                data.get('owner', 'OWNER'),
            )
            self._send_json({'success': True, 'batch': batch})

        elif path == '/api/transactions/reassign':
            if 'transaction_id' not in data or 'new_dealer_id' not in data:
                raise ValueError("transaction_id and new_dealer_id are required.")
            success = self.db.reassign_transaction_dealer(
                data['transaction_id'], data['new_dealer_id'],
                data.get('owner', 'OWNER'), data.get('reason', ''),
            )
            self._send_json({'success': success, 'transaction_id': data['transaction_id']})

        elif path == '/api/transactions/split':
            required = ('customer_id', 'flower_id', 'transaction_date', 'dealer_allocations')
            missing = [k for k in required if not data.get(k)]
            if missing:
                raise ValueError(f"Missing required fields: {', '.join(missing)}.")
            split_res = LotAllocationManager.process_lot_split(
                customer_id=data['customer_id'],
                customer_name=data.get('customer_name', ''),
                flower_id=data['flower_id'],
                flower_name=data.get('flower_name', ''),
                inward_quantity_input=data.get('inward_quantity', 0),
                dealer_allocations=data['dealer_allocations'],
                auto_balance_unsold=True,
            )
            result = self.db.record_lot_split(
                customer_id=data['customer_id'],
                customer_name=split_res['customer_name'],
                flower_id=data['flower_id'],
                flower_name=split_res['flower_name'],
                tx_date=data['transaction_date'],
                split_result=split_res,
                operator=data.get('operator', 'OPERATOR'),
            )
            self._send_json({
                'success': True,
                'transaction_id': result['transaction_id'],
                'transaction_number': result['transaction_number'],
                'dealer_transaction_ids': result['dealer_transaction_ids'],
                'customer_realization': result['customer_realization'],
            })

        elif path in ('/api/approvals', '/api/change-requests/submit'):
            res = self.approvals.submit_change_request(
                transaction_id=data['transaction_id'],
                field_name=data['field_name'],
                proposed_value=data['proposed_value'],
                reason=data['reason'],
                requested_by=data.get('requested_by', 'OPERATOR'),
                line_id=data.get('line_id'),
            )
            self._send_json(res)

        elif path == '/api/approvals/review':
            res = self.approvals.review_request(
                request_id=data['request_id'],
                decision=data['decision'],
                approver=data.get('approver', 'OWNER'),
                comments=data.get('comments', ''),
            )
            self._send_json(res)

        elif path == '/api/archive/export':
            res = self.archive.export_cycle(
                data.get('date', today_str()),
                operator=data.get('operator', 'OWNER'),
            )
            self._send_json(res)

        elif path == '/api/mirror/snapshot':
            mirror = getattr(self.db, 'mirror', None)
            if mirror is None:
                raise ValueError("Local mirror is not available.")
            self._send_json({'success': True, 'mirror': mirror.force_snapshot()})

        elif path == '/api/webhooks/whatsapp':
            res = self._dispatch().ingest_whatsapp_webhook(data)
            self._send_json(res)

        elif path == '/api/cycle/mark-printed':
            res = self._dispatch().mark_printed(
                cycle_key=(data.get('cycle_key') or '').strip() or None,
                dispatch_ids=data.get('dispatch_ids'),
                actor=data.get('actor') or 'OWNER',
            )
            self._send_json(res)

        elif path == '/api/owner/notifications/ack':
            notif_id = (data.get('notification_id') or '').strip()
            if not notif_id:
                raise ValueError("notification_id is required.")
            self._send_json(
                self._dispatch().acknowledge_notification(
                    notif_id, actor=data.get('actor') or 'OWNER'
                )
            )

        elif path == '/api/cycle/dispatch':
            cycle_key = (data.get('cycle_key') or '').strip() or None
            if cycle_key:
                parse_cycle_key(cycle_key)
            result = self._dispatch().freeze_cycle(
                cycle_key,
                triggered_by=data.get('triggered_by') or 'OWNER',
                dispatch=bool(data.get('send', True)),
            )
            self._send_json({'success': True, 'result': result})

        elif path == '/api/cycle/retry':
            dispatch_id = (data.get('dispatch_id') or '').strip()
            cycle_key = (data.get('cycle_key') or '').strip() or None
            if dispatch_id:
                result = self._dispatch().retry_dispatch(dispatch_id)
            elif cycle_key:
                parse_cycle_key(cycle_key)
                result = self._dispatch().dispatch_pending(
                    cycle_key, force=bool(data.get('force', True))
                )
            else:
                raise ValueError("dispatch_id or cycle_key is required.")
            self._send_json({'success': True, 'result': result})

        elif path == '/api/dealers/update':
            dealer_id = (data.get('dealer_id') or '').strip()
            dealer_name = (data.get('dealer_name') or '').strip()
            if not dealer_id and dealer_name:
                with self.db.get_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute(
                        "SELECT dealer_id FROM dealers WHERE UPPER(dealer_name) = UPPER(?)",
                        (dealer_name,),
                    )
                    row = cursor.fetchone()
                    if row:
                        dealer_id = row['dealer_id']
            if not dealer_id:
                raise ValueError("dealer_id or valid dealer_name is required.")
            phone_val = (data.get('phone') or '').strip()
            result = self.db.update_dealer_phone(
                dealer_id,
                phone_val,
                actor=data.get('actor') or 'OWNER',
            )
            # Synchronize updated phone to cycle_dispatches table
            dispatch_mgr = self._dispatch()
            if dispatch_mgr:
                norm = normalize_phone(phone_val)
                def update_cd(conn):
                    c = conn.cursor()
                    c.execute(
                        "UPDATE cycle_dispatches SET dealer_phone = ?, recipient = ? WHERE dealer_id = ?",
                        (phone_val, norm, dealer_id),
                    )
                self.db.run_write(update_cd)

            dispatch_result = None
            if bool(data.get('send', False)) and dispatch_mgr:
                cycle_key = (data.get('cycle_key') or '').strip() or None
                if cycle_key:
                    try:
                        dispatch_mgr.freeze_cycle(
                            cycle_key,
                            triggered_by=data.get('actor') or 'OWNER',
                            dispatch=False,
                        )
                    except Exception:
                        pass
                dispatches = dispatch_mgr.list_dispatches(cycle_key)
                for d in dispatches.get('dispatches', []):
                    if d.get('dealer_id') == dealer_id and d.get('status') != 'SENT':
                        dispatch_result = dispatch_mgr.retry_dispatch(d['dispatch_id'])
                        break
            self._send_json({
                'success': True,
                'dealer': result,
                'dispatch': dispatch_result,
            })

        elif path == '/api/cycle/send-all':
            cycle_key = (data.get('cycle_key') or '').strip() or None
            if cycle_key:
                parse_cycle_key(cycle_key)
            dispatch_mgr = self._dispatch()
            freeze_res = dispatch_mgr.freeze_cycle(
                cycle_key,
                triggered_by=data.get('triggered_by') or 'OWNER',
                dispatch=False,
            )
            dispatch_res = dispatch_mgr.dispatch_pending(
                cycle_key, force=bool(data.get('force', False))
            )
            dispatches = dispatch_mgr.list_dispatches(cycle_key)
            self._send_json({
                'success': True,
                'cycle_key': cycle_key,
                'freeze': freeze_res,
                'dispatch': dispatch_res,
                'dispatches': dispatches.get('dispatches', []),
            })

        elif path == '/api/backup/run':
            res = self._backup().run_backup_once(
                triggered_by=data.get('triggered_by', 'MANUAL')
            )
            self._send_json(res)

        elif path == '/api/reminders/check':
            self._send_json(self._reminder().check_and_send())

        elif path == '/api/data/purge-old':
            # Permanently disabled. Returning 410 makes the removal explicit.
            self._send_json({
                'error': 'Permanent retention is enabled. Ledger records cannot be purged or deleted.'
            }, status=410)

        else:
            self.send_error(404, "Endpoint not found")


def _lan_addresses(port: int):
    """Best-effort list of URLs other devices on the same WiFi/hotspot can open."""
    addresses = set()
    hostname = socket.gethostname()
    try:
        addresses.add(socket.gethostbyname(hostname))
    except OSError:
        pass
    try:
        # No packets are sent; this only asks the OS which local interface
        # would be used to reach the internet.
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(('8.8.8.8', 80))
            addresses.add(probe.getsockname()[0])
        finally:
            probe.close()
    except OSError:
        pass
    return [f"http://{ip}:{port}" for ip in sorted(addresses) if ip and not ip.startswith('127.')]


def run_server(port=PORT):
    import time

    try:
        preflight = validate_preflight_env()
        if not preflight["ok"]:
            logger.warning(
                "Pre-flight check (non-strict): missing=%s invalid=%s",
                preflight["missing"],
                preflight["invalid"],
            )
    except PreflightConfigError as exc:
        logger.error("%s", exc)
        print(str(exc), file=sys.stderr)
        sys.exit(1)

    ThreadingHTTPServer.allow_reuse_address = True
    ThreadingHTTPServer.daemon_threads = True

    # One shared set of managers for the lifetime of the server. Handlers never
    # open their own DatabaseManager per request.
    db = DatabaseManager(DB_FILE, local_dir=LOCAL_DIR)
    archive = ArchiveManager(db, archive_dir=ARCHIVE_DIR)
    approvals = ApprovalManager(db)
    dispatch = CycleDispatchManager(db)
    backup = NightlyBackupManager(db, archive_dir=ARCHIVE_DIR)
    reminder = DailyReminderManager(db)
    start_dispatch_scheduler(dispatch)
    start_backup_scheduler(backup)
    start_daily_reminder_scheduler(reminder)

    while True:
        try:
            with ThreadingHTTPServer(("", port), NMSFloraHandler) as httpd:
                httpd.db = db
                httpd.archive = archive
                httpd.approvals = approvals
                httpd.dispatch = dispatch
                httpd.backup = backup
                httpd.reminder = reminder
                print(f"NMS Flora Web Server running on http://localhost:{port}")
                print(f"Database:     {DB_FILE}")
                print(f"Local mirror: {LOCAL_DIR}")
                print(f"Archive:      {ARCHIVE_DIR}")
                print(f"Cycle bills:  {dispatch.bills_dir}")
                print(f"Timezone:     {timezone_name()} (server clock is authoritative)")
                lan = _lan_addresses(port)
                if lan:
                    print("Open on phones/tablets on the same WiFi/hotspot:")
                    for url in lan:
                        print(f"  {url}")
                else:
                    print("No LAN address detected. Connect this device to WiFi or a hotspot.")
                httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nShutting down NMS Flora server cleanly...")
            break
        except Exception as exc:
            logger.error("Server error: %s. Restarting in 2 seconds.", exc)
            time.sleep(2)


if __name__ == '__main__':
    logging.basicConfig(
        level=os.environ.get('NMS_FLORA_LOG_LEVEL', 'INFO'),
        format='%(asctime)s %(levelname)s %(name)s: %(message)s',
    )
    run_server()
