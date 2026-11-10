"""
NMS Flora - Web Application & REST API Server
Built with Python standard library http.server (no external dependencies needed).
Provides:
- Autocomplete search APIs (Customers, Dealers, Flower Varieties)
- Live calculation preview endpoint
- Daily transaction recording & Lot distribution
- Bill acknowledgment
- Specific Dealer Print view (A4 2-dealers per sheet with duplex)
- 15-Day Cycle CSV Snapshot Exports (Master, Customer, Dealer with SHA-256)
- Owner Approval Queue for Billing Change Requests
"""

import http.server
from http.server import HTTPServer, ThreadingHTTPServer
import socketserver
import json
import urllib.parse
import os
import sys
import io
import csv
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from storage.database import DatabaseManager
from storage.archive import ArchiveManager
from core.approvals import ApprovalManager
from core.calculation import calculate_line_item, parse_bag_weights
from core.lot_allocation import LotAllocationManager
from core.billing_cycle import BillingCycleManager

PORT = 8080
DB_FILE = os.path.abspath(os.path.join(os.path.dirname(__file__), '../../nms_flora.db'))
STATIC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), 'static'))
ARCHIVE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '../../archive'))


class NMSFloraHandler(http.server.SimpleHTTPRequestHandler):

    def __init__(self, *args, **kwargs):
        server = kwargs.get('server') or (args[2] if len(args) > 2 else None)
        self.db = getattr(server, 'db', None) or DatabaseManager(DB_FILE)
        self.archive = getattr(server, 'archive', None) or ArchiveManager(self.db, archive_dir=ARCHIVE_DIR)
        self.approvals = getattr(server, 'approvals', None) or ApprovalManager(self.db)
        super().__init__(*args, directory=STATIC_DIR, **kwargs)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        path = url.path
        query = urllib.parse.parse_qs(url.query)

        if path.startswith('/api/'):
            self._handle_api_get(path, query)
        else:
            if path == '/' or path == '':
                self.path = '/index.html'
            super().do_GET()

    def do_POST(self):
        url = urllib.parse.urlparse(self.path)
        path = url.path
        content_length = int(self.headers.get('Content-Length', 0))
        body = self.rfile.read(content_length).decode('utf-8')
        try:
            data = json.loads(body) if body else {}
        except Exception:
            data = {}

        if path.startswith('/api/'):
            self._handle_api_post(path, data)
        else:
            self.send_error(404, "Not Found")

    def do_PUT(self):
        url = urllib.parse.urlparse(self.path)
        path = url.path
        content_length = int(self.headers.get('Content-Length', 0))
        body = self.rfile.read(content_length).decode('utf-8')
        try:
            data = json.loads(body) if body else {}
        except Exception:
            data = {}

        if path.startswith('/api/transactions/'):
            tx_id = path.split('/')[3]
            try:
                apply_red = data.get('apply_reduction', False) if 'apply_reduction' in data else False
                res = self.db.update_transaction_entry(
                    transaction_id=tx_id,
                    serial_no=data.get('serial_no') or data.get('dealer_serial_no'),
                    dealer_name=data.get('dealer_name'),
                    dealer_id=data.get('dealer_id'),
                    flower_name=data.get('flower_name'),
                    flower_id=data.get('flower_id'),
                    print_code=data.get('print_code'),
                    quantity=data.get('quantity'),
                    rate=data.get('rate'),
                    apply_reduction=apply_red,
                    operator=data.get('operator', 'OPERATOR')
                )
                self._send_json({'success': True, 'transaction': res})
            except Exception as e:
                self._send_json({'error': str(e)}, status=400)
        else:
            self.send_error(404, "Not Found")

    def do_PATCH(self):
        url = urllib.parse.urlparse(self.path)
        path = url.path
        if path.startswith('/api/transactions/') and path.endswith('/acknowledge'):
            tx_id = path.split('/')[3]
            success = self.db.acknowledge_bill(tx_id, "OPERATOR_ACK")
            self._send_json({'success': success, 'transaction_id': tx_id})
        else:
            self.send_error(404, "Not Found")

    def do_DELETE(self):
        url = urllib.parse.urlparse(self.path)
        path = url.path
        if path.startswith('/api/transactions/'):
            tx_id = path.split('/')[3]
            success = self.db.delete_transaction(tx_id, "OPERATOR")
            self._send_json({'success': success, 'transaction_id': tx_id})
        else:
            self.send_error(404, "Not Found")

    def _handle_api_get(self, path: str, query: dict):
        if path == '/api/transactions':
            date_filter = query.get('date', [None])[0]
            if date_filter:
                records = self.db.get_daily_dealer_records(date_filter)
                total_gross = sum(r['original_quantity'] for r in records if r.get('original_quantity'))
                total_red = sum(r['reduction_quantity'] for r in records if r.get('reduction_quantity'))
                total_net = sum(r['billable_quantity'] for r in records if r.get('billable_quantity'))
                total_amt = sum(r['amount'] for r in records if r.get('amount'))
                self._send_json({
                    'date': date_filter,
                    'count': len(records),
                    'total_gross': total_gross,
                    'total_reduction': total_red,
                    'total_net': total_net,
                    'total_amount': total_amt,
                    'records': records
                })
            else:
                party_type = query.get('type', ['DEALER'])[0].upper()
                party_id = query.get('party_id', [None])[0]
                records = self.db.get_register(party_type, party_id)
                self._send_json(records)

        elif path == '/api/daily-batch':
            date_filter = query.get('date', [datetime.now().strftime('%Y-%m-%d')])[0]
            batch_info = self.db.get_daily_batch(date_filter)
            sections = self.db.get_daily_dealer_sections(date_filter)
            records = self.db.get_daily_dealer_records(date_filter)
            total_gross = sum(s['total_gross'] for s in sections)
            total_less = sum(s['total_less'] for s in sections)
            total_net = sum(s['total_net'] for s in sections)
            total_amount = sum(s['total_amount'] for s in sections)
            self._send_json({
                'batch': batch_info,
                'sections': sections,
                'records': records,
                'summary': {
                    'dealer_count': len(sections),
                    'item_count': len(records),
                    'total_gross': total_gross,
                    'total_less': total_less,
                    'total_net': total_net,
                    'total_amount': total_amount
                }
            })

        elif path in ('/api/dealers/next-serial', '/api/serial/next'):
            date_filter = query.get('date', [datetime.now().strftime('%Y-%m-%d')])[0]
            next_sl = self.db.get_next_serial_no(date_filter)
            self._send_json({'date': date_filter, 'next_serial_no': next_sl, 'next_dealer_serial_no': next_sl})

        elif path == '/api/customers':
            q = query.get('q', [''])[0].lower()
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                if q:
                    cursor.execute("SELECT * FROM customers WHERE LOWER(customer_name) LIKE ? OR LOWER(location) LIKE ?", (f"%{q}%", f"%{q}%"))
                else:
                    cursor.execute("SELECT * FROM customers ORDER BY customer_name")
                rows = [dict(r) for r in cursor.fetchall()]
            self._send_json(rows)

        elif path == '/api/dealers':
            q = query.get('q', [''])[0].strip().lower()
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                if q:
                    cursor.execute("SELECT * FROM dealers WHERE LOWER(dealer_name) LIKE ? OR LOWER(location) LIKE ? ORDER BY dealer_name", (f"%{q}%", f"%{q}%"))
                else:
                    cursor.execute("SELECT * FROM dealers ORDER BY dealer_name")
                rows = [dict(r) for r in cursor.fetchall()]
            self._send_json(rows)

        elif path == '/api/flowers':
            q = query.get('q', [''])[0].strip().lower()
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                if q:
                    cursor.execute("SELECT * FROM flower_varieties WHERE LOWER(flower_name) LIKE ? OR LOWER(print_code) LIKE ? ORDER BY flower_name", (f"%{q}%", f"%{q}%"))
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
            cycle_half = query.get('cycle_half', [None])[0] # 'H1' or 'H2'
            year_month = query.get('month', [None])[0]      # 'YYYY-MM'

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
                    pass

            entries = self.db.get_register(
                party_type, party_id, tx_date=date_filter,
                start_date=start_date, end_date=end_date
            )
            self._send_json(entries)

        elif path == '/api/monthly-bill/csv':
            year_month = query.get('month', [datetime.now().strftime('%Y-%m')])[0]
            rows = self.db.get_monthly_bill_rows(year_month)

            output = io.StringIO()
            writer = csv.writer(output)
            # Mandi Wholesale Bill Monthly CSV Header
            writer.writerow([
                'Serial No', 'Bill Number', 'Date', 'Dealer Name',
                'Particulars (Variety)', 'Print Code', 'Quantity (kg)',
                'Rate (Rs/kg)', 'Amount (Rs)', 'Payment Type', 'Committed At'
            ])
            for idx, r in enumerate(rows, start=1):
                pcode = r.get('print_code_snapshot') or (r.get('flower_name_snapshot')[0].upper() if r.get('flower_name_snapshot') else 'F')
                writer.writerow([
                    idx,
                    r.get('transaction_number') or '',
                    r.get('transaction_date') or '',
                    r.get('party_name_snapshot') or '',
                    r.get('flower_name_snapshot') or '',
                    pcode,
                    f"{float(r.get('original_quantity') or 0):.1f}",
                    f"{float(r.get('rate_per_unit') or 0):.2f}",
                    f"{float(r.get('amount') or 0):.2f}",
                    r.get('payment_type') or 'CREDIT',
                    r.get('created_at') or ''
                ])
            content = output.getvalue().encode('utf-8')
            filename = f"NMS_Flora_Monthly_Bill_{year_month.replace('-', '_')}.csv"

            self.send_response(200)
            self.send_header('Content-Type', 'text/csv; charset=utf-8')
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
            self.send_header('Content-Length', str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return

        elif path == '/api/monthly-bill/summary':
            year_month = query.get('month', [datetime.now().strftime('%Y-%m')])[0]
            rows = self.db.get_monthly_bill_rows(year_month)
            total_qty = sum(float(r.get('original_quantity') or 0) for r in rows)
            total_amt = sum(float(r.get('amount') or 0) for r in rows)
            dealers_set = set(r.get('party_name_snapshot') for r in rows)
            self._send_json({
                'month': year_month,
                'total_records': len(rows),
                'unique_dealers': len(dealers_set),
                'total_quantity_kg': round(total_qty, 1),
                'total_amount_inr': round(total_amt, 2)
            })

        elif path == '/api/data/retention':
            status = self.db.get_retention_status()
            self._send_json(status)

        elif path == '/api/approvals':
            # Pending change requests for owner review
            reqs = self.approvals.get_pending_requests()
            self._send_json(reqs)

        elif path == '/api/archive/list':
            # List all exported CSV snapshots
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT * FROM csv_exports ORDER BY created_at DESC, version DESC")
                rows = [dict(r) for r in cursor.fetchall()]
            self._send_json(rows)

        elif path == '/api/archive/download':
            export_id = query.get('id', [''])[0]
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT file_name, file_path FROM csv_exports WHERE export_id = ?", (export_id,))
                row = cursor.fetchone()
                if not row or not os.path.exists(row['file_path']):
                    self.send_error(404, "Archive file not found")
                    return

                with open(row['file_path'], 'rb') as f:
                    content = f.read()

                self.send_response(200)
                self.send_header('Content-Type', 'text/csv')
                self.send_header('Content-Disposition', f'attachment; filename="{row["file_name"]}"')
                self.send_header('Content-Length', str(len(content)))
                self.end_headers()
                self.wfile.write(content)

        elif path == '/api/stats':
            with self.db.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT COUNT(*), COALESCE(SUM(total_amount), 0) FROM transactions WHERE party_type='CUSTOMER'")
                cust_cnt, cust_amt = cursor.fetchone()
                cursor.execute("SELECT COUNT(*), COALESCE(SUM(total_amount), 0) FROM transactions WHERE party_type='DEALER'")
                dealer_cnt, dealer_amt = cursor.fetchone()
                cursor.execute("SELECT COUNT(*) FROM transactions WHERE bill_status='PENDING'")
                pending_cnt = cursor.fetchone()[0]
                cursor.execute("SELECT COUNT(*) FROM change_requests WHERE status='PENDING'")
                pending_approvals = cursor.fetchone()[0]
            self._send_json({
                'customer_count': cust_cnt, 'customer_total': cust_amt,
                'dealer_count': dealer_cnt, 'dealer_total': dealer_amt,
                'pending_acknowledgments': pending_cnt,
                'pending_approvals': pending_approvals
            })

        elif path in ('/api/calculate', '/api/calc/preview'):
            qty = query.get('qty', query.get('quantity', [0]))[0]
            rate = query.get('rate', [0])[0]
            apply_red = query.get('apply_reduction', ['false'])[0].lower() in ('true', '1')
            try:
                calc = calculate_line_item(qty, rate, apply_reduction=apply_red)
                resp = {k: float(v) if hasattr(v, 'as_tuple') else v for k, v in calc.items()}
                self._send_json(resp)
            except Exception as e:
                self._send_json({'error': str(e)}, status=400)

        else:
            self.send_error(404, "Endpoint not found")

    def _handle_api_post(self, path: str, data: dict):
        if path in ('/api/calculate', '/api/calc/preview'):
            try:
                apply_red = data.get('apply_reduction', False) if 'apply_reduction' in data else False
                calc = calculate_line_item(data.get('quantity', 0), data.get('rate', 0), apply_reduction=apply_red)
                resp = {k: float(v) if hasattr(v, 'as_tuple') else v for k, v in calc.items()}
                self._send_json(resp)
            except Exception as e:
                self._send_json({'error': str(e)}, status=400)

        elif path == '/api/dealers':
            try:
                name = (data.get('name') or data.get('dealer_name') or '').strip().upper()
                location = data.get('location') or 'Hosur'
                phone = data.get('phone') or ''
                res = self.db.get_or_create_dealer(name, location=location, phone=phone)
                self._send_json({'success': True, 'dealer': res})
            except Exception as e:
                self._send_json({'error': str(e)}, status=400)

        elif path == '/api/flowers':
            try:
                name = data.get('name') or data.get('flower_name') or ''
                unit = data.get('unit') or 'kg'
                print_code = data.get('print_code')
                suggested_rate = data.get('suggested_rate')
                res = self.db.get_or_create_flower(name, unit=unit, print_code=print_code, suggested_rate=suggested_rate)
                self._send_json({'success': True, 'flower': res})
            except Exception as e:
                self._send_json({'error': str(e)}, status=400)

        elif path in ('/api/transactions', '/api/transactions/direct'):
            try:
                apply_red = data.get('apply_reduction', False) if 'apply_reduction' in data else False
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
                    apply_reduction=apply_red,
                    operator=data.get('operator', 'OPERATOR')
                )
                c = result['calculation']
                result['calculation'] = {k: float(v) if hasattr(v, 'as_tuple') else v for k, v in c.items()}
                self._send_json(result)
            except Exception as e:
                self._send_json({'error': str(e)}, status=400)

        elif path == '/api/transactions/update' or (path.startswith('/api/transactions/') and path.endswith('/update')):
            try:
                tx_id = data.get('transaction_id') or (path.split('/')[3] if len(path.split('/')) > 3 else None)
                apply_red = data.get('apply_reduction', False) if 'apply_reduction' in data else False
                res = self.db.update_transaction_entry(
                    transaction_id=tx_id,
                    serial_no=data.get('serial_no') or data.get('dealer_serial_no'),
                    dealer_name=data.get('dealer_name'),
                    dealer_id=data.get('dealer_id'),
                    flower_name=data.get('flower_name'),
                    flower_id=data.get('flower_id'),
                    print_code=data.get('print_code'),
                    quantity=data.get('quantity'),
                    rate=data.get('rate'),
                    apply_reduction=apply_red,
                    operator=data.get('operator', 'OPERATOR')
                )
                self._send_json({'success': True, 'transaction': res})
            except Exception as e:
                self._send_json({'error': str(e)}, status=400)

        elif path == '/api/daily-batch/save':
            try:
                date_val = data.get('date', datetime.now().strftime('%Y-%m-%d'))
                operator = data.get('operator', 'OPERATOR')
                batch = self.db.save_daily_batch(date_val, operator)
                self._send_json({'success': True, 'batch': batch})
            except Exception as e:
                self._send_json({'error': str(e)}, status=400)

        elif path == '/api/daily-batch/authenticate':
            try:
                date_val = data.get('date', datetime.now().strftime('%Y-%m-%d'))
                owner = data.get('owner', 'OWNER')
                batch = self.db.authenticate_daily_batch(date_val, owner)
                self._send_json({'success': True, 'batch': batch})
            except Exception as e:
                self._send_json({'error': str(e)}, status=400)

        elif path == '/api/transactions/reassign':
            try:
                tx_id = data['transaction_id']
                new_dealer_id = data['new_dealer_id']
                owner = data.get('owner', 'OWNER')
                reason = data.get('reason', '')
                success = self.db.reassign_transaction_dealer(tx_id, new_dealer_id, owner, reason)
                self._send_json({'success': success, 'transaction_id': tx_id})
            except Exception as e:
                self._send_json({'error': str(e)}, status=400)

        elif path == '/api/transactions/split':
            try:
                split_res = LotAllocationManager.process_lot_split(
                    customer_id=data['customer_id'],
                    customer_name=data['customer_name'],
                    flower_id=data['flower_id'],
                    flower_name=data['flower_name'],
                    inward_quantity_input=data['inward_quantity'],
                    dealer_allocations=data['dealer_allocations'],
                    auto_balance_unsold=True
                )
                with self.db.get_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("SELECT COALESCE(MAX(transaction_number), 1700) + 1 FROM transactions")
                    tx_num = cursor.fetchone()[0]

                    import uuid
                    tx_id = str(uuid.uuid4())
                    now = datetime.now().isoformat()
                    cycle_info = BillingCycleManager.get_cycle_info(data['transaction_date'])

                    cursor.execute("""
                    INSERT INTO transactions (
                        transaction_id, transaction_number, transaction_date, party_type,
                        customer_id, party_name_snapshot, billing_period_id, payment_type,
                        bill_status, total_amount, created_at
                    ) VALUES (?, ?, ?, 'CUSTOMER', ?, ?, ?, 'CREDIT', 'PENDING', ?, ?)
                    """, (
                        tx_id, tx_num, data['transaction_date'], data['customer_id'],
                        data['customer_name'], cycle_info['cycle_id'],
                        float(split_res['customer_realization_amount']), now
                    ))

                    line_id = str(uuid.uuid4())
                    cursor.execute("""
                    INSERT INTO transaction_lines (
                        line_id, transaction_id, flower_id, flower_name_snapshot,
                        original_quantity, reduction_quantity, billable_quantity,
                        rate_per_unit, amount, calculation_policy
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 0.0, ?, 'WHOLE_10KG_BLOCK_FLOOR_V1')
                    """, (
                        line_id, tx_id, data['flower_id'], data['flower_name'],
                        float(split_res['total_inward_quantity']),
                        float(split_res['customer_reduction']),
                        float(split_res['customer_net_quantity']),
                        float(split_res['customer_realization_amount'])
                    ))

                    for d in split_res['dealer_allocations']:
                        if d['is_unsold']:
                            continue
                        alloc_id = str(uuid.uuid4())
                        cursor.execute("""
                        INSERT INTO lot_allocations (
                            allocation_id, inward_transaction_id, dealer_id,
                            dealer_name_snapshot, allocated_quantity, dealer_reduction,
                            dealer_billable_qty, rate_per_unit, amount, payment_type,
                            bill_status, is_unsold, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', 0, ?)
                        """, (
                            alloc_id, tx_id, d['dealer_id'], d['dealer_name'],
                            float(d['allocated_quantity']), float(d['dealer_reduction']),
                            float(d['dealer_billable_qty']), float(d['rate_per_unit']),
                            float(d['amount']), d['payment_type'], now
                        ))

                        d_tx_id = str(uuid.uuid4())
                        cursor.execute("SELECT COALESCE(MAX(transaction_number), 1700) + 1 FROM transactions")
                        d_tx_num = cursor.fetchone()[0]
                        cursor.execute("""
                        INSERT INTO transactions (
                            transaction_id, transaction_number, transaction_date, party_type,
                            dealer_id, party_name_snapshot, billing_period_id, payment_type,
                            bill_status, total_amount, created_at
                        ) VALUES (?, ?, ?, 'DEALER', ?, ?, ?, ?, 'PENDING', ?, ?)
                        """, (
                            d_tx_id, d_tx_num, data['transaction_date'], d['dealer_id'],
                            d['dealer_name'], cycle_info['cycle_id'], d['payment_type'],
                            float(d['amount']), now
                        ))
                        d_line_id = str(uuid.uuid4())
                        cursor.execute("""
                        INSERT INTO transaction_lines (
                            line_id, transaction_id, flower_id, flower_name_snapshot,
                            original_quantity, reduction_quantity, billable_quantity,
                            rate_per_unit, amount, calculation_policy
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'WHOLE_10KG_BLOCK_FLOOR_V1')
                        """, (
                            d_line_id, d_tx_id, data['flower_id'], data['flower_name'],
                            float(d['allocated_quantity']), float(d['dealer_reduction']),
                            float(d['dealer_billable_qty']), float(d['rate_per_unit']),
                            float(d['amount'])
                        ))

                    conn.commit()

                self._send_json({'success': True, 'transaction_number': tx_num, 'customer_realization': float(split_res['customer_realization_amount'])})
            except Exception as e:
                self._send_json({'error': str(e)}, status=400)

        elif path in ('/api/approvals', '/api/change-requests/submit'):
            # Submit change request
            try:
                res = self.approvals.submit_change_request(
                    transaction_id=data['transaction_id'],
                    field_name=data['field_name'],
                    proposed_value=data['proposed_value'],
                    reason=data['reason'],
                    requested_by=data.get('requested_by', 'OPERATOR')
                )
                self._send_json(res)
            except Exception as e:
                self._send_json({'error': str(e)}, status=400)

        elif path == '/api/approvals/review':
            # Owner approves or rejects
            try:
                res = self.approvals.review_request(
                    request_id=data['request_id'],
                    decision=data['decision'],
                    approver=data.get('approver', 'OWNER'),
                    comments=data.get('comments', '')
                )
                self._send_json(res)
            except Exception as e:
                self._send_json({'error': str(e)}, status=400)

        elif path == '/api/archive/export':
            # Trigger 15-day CSV export
            try:
                date_input = data.get('date', datetime.now().strftime('%Y-%m-%d'))
                res = self.archive.export_cycle(date_input, operator=data.get('operator', 'OWNER'))
                self._send_json(res)
            except Exception as e:
                self._send_json({'error': str(e)}, status=400)

        elif path == '/api/data/purge-old':
            try:
                res = self.db.purge_old_data(ARCHIVE_DIR, operator=data.get('operator', 'OWNER'))
                self._send_json(res)
            except Exception as e:
                self._send_json({'error': str(e)}, status=400)

        else:
            self.send_error(404, "Endpoint not found")

    def _send_json(self, data, status: int = 200):
        body = json.dumps(data, default=str).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, PUT, DELETE, PATCH, OPTIONS')
        self.end_headers()
        self.wfile.write(body)


def run_server(port=PORT):
    import time
    ThreadingHTTPServer.allow_reuse_address = True
    ThreadingHTTPServer.daemon_threads = True
    while True:
        try:
            with ThreadingHTTPServer(("", port), NMSFloraHandler) as httpd:
                print(f"NMS Flora Web Server running in multi-threaded production mode on http://localhost:{port}")
                httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nShutting down NMS Flora server cleanly...")
            break
        except Exception as e:
            print(f"⚠️ Server error: {e}. Auto-recovering in 2 seconds...")
            time.sleep(2)


if __name__ == '__main__':
    run_server()
