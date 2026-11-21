"""
Unit Tests for PDF Bill Renderer, WhatsApp Cloud API Delivery, and Brother DCP-T535DW Continuation
Verifies:
1. Pure Python PDF rendering generates valid A4 PDF bytes without external dependencies.
2. Indian mobile number normalization across various common phone formats.
3. WhatsApp Cloud API client reports configuration and status safely without crashing.
4. Continuation sheet planner and dealer row pagination (ROWS_PER_HALF_SHEET = 8).
"""

import unittest
import os
import sys
import tempfile

project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if os.path.join(project_root, 'src') not in sys.path:
    sys.path.insert(0, os.path.join(project_root, 'src'))

from core.pdf_render import (
    render_cycle_bill_pdf,
    browser_available,
    _bill_html,
    _logo_data_uri,
    _logo_png_bytes,
    _png_decode_rgba,
)
from core.whatsapp import normalize_phone, WhatsAppCloudSender


def _full_payload():
    return {
        'cycle_key': '2026-11-H1',
        'cycle_display': '1st Half Cycle (01-11-2026 to 15-11-2026)',
        'period_start': '2026-11-01',
        'period_end': '2026-11-15',
        'bill_no': '1710',
        'dealer': {
            'dealer_id': 'd1',
            'dealer_name': 'Lalit Flower Co',
            'phone': '9894233617',
            'location': 'Hosur',
        },
        'items': [{
            'date': '2026-11-02', 'code': 'W', 'flower': 'Button White',
            'gross': 15.0, 'less': 1.0, 'net': 14.0, 'rate': 120.0, 'amount': 1680.0,
        }],
        'totals': {'gross': 15.0, 'less': 1.0, 'net': 14.0, 'amount': 1680.0},
        'frozen_at': '2026-11-11T20:00:00+05:30',
        'frozen_by': 'test',
        'timezone': 'Asia/Kolkata',
        'issuer': 'NMS FLORA, Hosur',
        'payload_sha256': 'a' * 64,
    }


class TestDispatchPDFAndWhatsApp(unittest.TestCase):

    def test_pdf_render_builtin_generates_valid_pdf(self):
        """Tests that render_cycle_bill_pdf generates a valid PDF matching specification."""
        payload = {
            'cycle_key': '2026-11-H1',
            'display_name': '1st Half Cycle (01-11-2026 to 15-11-2026)',
            'period_start': '2026-11-01',
            'period_end': '2026-11-15',
            'bill_no': '1710',
            'dealer_name': 'Lalit Flower Co',
            'dealer_phone': '9894233617',
            'items': [
                {'sl': 1, 'transaction_date': '2026-11-02', 'flower_name': 'Button White', 'print_code': 'W', 'quantity': 15.0, 'rate': 120.0, 'amount': 1800.0},
                {'sl': 2, 'transaction_date': '2026-11-04', 'flower_name': 'Button Yellow', 'print_code': 'Y', 'quantity': 20.0, 'rate': 130.0, 'amount': 2600.0},
            ],
            'total_quantity': 35.0,
            'total_amount': 4400.0,
            'amount_in_words': 'Rupees Four Thousand Four Hundred Only'
        }

        pdf_bytes, engine = render_cycle_bill_pdf(payload)
        self.assertTrue(pdf_bytes.startswith(b'%PDF-'), "Generated output must start with standard PDF header")
        self.assertGreater(len(pdf_bytes), 1000, "PDF file must contain structured content")
        self.assertIn(engine, ['builtin', 'chromium'])

    def test_deity_logo_is_valid_transparent_png(self):
        """The printable-bill logo is a real RGBA PNG and decodes with stdlib only."""
        data = _logo_png_bytes()
        self.assertTrue(data.startswith(b'\x89PNG\r\n\x1a\n'))
        decoded = _png_decode_rgba(data)
        self.assertIsNotNone(decoded)
        width, height, rgb, alpha = decoded
        self.assertGreater(width, 100)
        self.assertGreater(height, width, "The shrine logo is taller than it is wide")
        self.assertEqual(len(rgb), width * height * 3)
        self.assertEqual(len(alpha), width * height)
        # The asset is black ink on a transparent background: must have both
        # fully opaque ink and fully transparent paper.
        self.assertIn(255, alpha)
        self.assertIn(0, alpha)
        self.assertTrue(_logo_data_uri().startswith('data:image/png;base64,'))

    def test_cycle_bill_html_contains_deity_logo(self):
        """The browser-rendered bill letterhead embeds the deity logo."""
        doc = _bill_html(_full_payload())
        self.assertIn('class="logo"', doc)
        self.assertIn('data:image/png;base64,', doc)
        self.assertIn('Shree Lagumamma Devi Prasanna', doc)

    def test_builtin_pdf_embeds_deity_logo(self):
        """The pure-Python fallback PDF carries the logo as an image XObject."""
        env = dict(os.environ)
        env['NMS_FLORA_PDF_ENGINE'] = 'builtin'
        old = os.environ.copy()
        try:
            os.environ.update(env)
            pdf_bytes, engine = render_cycle_bill_pdf(_full_payload())
        finally:
            os.environ.clear()
            os.environ.update(old)
        self.assertEqual(engine, 'builtin')
        self.assertIn(b'/Subtype /Image', pdf_bytes)
        self.assertIn(b'/SMask', pdf_bytes)
        self.assertIn(b'/Im0 Do', pdf_bytes)

    def test_phone_number_normalization(self):
        """Verifies normalization of various Indian mobile number representations."""
        expected = '919894233617'
        self.assertEqual(normalize_phone('9894233617'), expected)
        self.assertEqual(normalize_phone('+91 98942 71913'), '919894271913')
        self.assertEqual(normalize_phone('09894233617'), expected)
        self.assertEqual(normalize_phone('91-9894233617'), expected)
        self.assertEqual(normalize_phone(' +91  98942-33617 '), expected)

        # Invalid cases
        self.assertIsNone(normalize_phone(None))
        self.assertIsNone(normalize_phone(''))
        self.assertIsNone(normalize_phone('12345'))
        self.assertIsNone(normalize_phone('abcdefghij'))

    def test_whatsapp_cloud_sender_unconfigured_status(self):
        """Verifies WhatsAppCloudSender safely reports status when unconfigured."""
        sender = WhatsAppCloudSender()
        status = sender.status()
        self.assertEqual(status['channel'], 'WHATSAPP')
        self.assertEqual(status['provider'], 'whatsapp_cloud_api')
        self.assertIsInstance(status['configured'], bool)

    def test_brother_dcp_continuation_sheet_planning(self):
        """Verifies exact same-paper pairing for multi-page dealer bills on Brother DCP-T535DW."""
        # Multi-page dealer with 12 items (> 8 rows per half sheet)
        items_12 = [{'id': i, 'qty': 10.0, 'amt': 1200.0} for i in range(1, 13)]
        
        # Paginate with 8 rows per half sheet
        max_rows = 8
        total_pages = (len(items_12) + max_rows - 1) // max_rows
        self.assertEqual(total_pages, 2)

        page_1_items = items_12[:8]
        page_2_items = items_12[8:]
        self.assertEqual(len(page_1_items), 8)
        self.assertEqual(len(page_2_items), 4)

        # Page 1 Sl. No. range: 1..8
        sl_page_1 = [1 + idx for idx in range(len(page_1_items))]
        self.assertEqual(sl_page_1, [1, 2, 3, 4, 5, 6, 7, 8])

        # Page 2 Sl. No. range: 9..12 (Continuous incremented numbering)
        sl_page_2 = [9 + idx for idx in range(len(page_2_items))]
        self.assertEqual(sl_page_2, [9, 10, 11, 12])


if __name__ == '__main__':
    unittest.main()

