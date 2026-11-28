"""
NMS Flora - Printable Dealer Bill PDF Renderer

Renders an immutable cycle bill into a real PDF file with **no third-party
Python packages**:

1. Preferred: a locally installed headless Chromium-based browser (Brave,
   Chromium, Chrome, Edge). The browser prints a self-contained A4 HTML bill
   to PDF. This produces the shop's normal printed layout.
2. Fallback: a small built-in PDF writer (Helvetica, A4, multi-page) so the
   feature still works on a machine with no browser.

The PDF is generated only from the frozen bill payload. It is never rendered
from live database rows, so a later ledger edit cannot change an already
issued bill.
"""

import base64
import html
import os
import shutil
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

A4_WIDTH = 595.28
A4_HEIGHT = 841.89
MARGIN = 36.0

_LOGO_PATH = (
    Path(__file__).resolve().parent.parent
    / 'web' / 'static' / 'img' / 'lagumamma_devi_official.png'
)
_logo_cache: Optional[bytes] = None

_BROWSER_ENV = 'NMS_FLORA_PDF_BROWSER'
_ENGINE_ENV = 'NMS_FLORA_PDF_ENGINE'
_browser_cache: Optional[str] = None
_browser_unusable = False


def _browser_timeout() -> int:
    try:
        return max(5, int(os.environ.get('NMS_FLORA_PDF_BROWSER_TIMEOUT', '20')))
    except (TypeError, ValueError):
        return 20


def _browser_disabled() -> bool:
    return (os.environ.get(_ENGINE_ENV) or '').strip().lower() in (
        'builtin', 'fallback', 'off', 'none',
    )


def _find_browser() -> Optional[str]:
    """Returns the first headless-capable browser executable, if any."""
    global _browser_cache
    if _browser_disabled():
        return None
    if _browser_cache is not None:
        return _browser_cache or None

    candidates = []
    configured = os.environ.get(_BROWSER_ENV, '').strip()
    if configured:
        candidates.append(configured)
    candidates.extend([
        'brave-browser',
        'brave',
        '/opt/brave.com/brave/brave',
        'chromium',
        'chromium-browser',
        'google-chrome',
        'google-chrome-stable',
        '/usr/bin/google-chrome',
        'microsoft-edge',
        'microsoft-edge-stable',
        'msedge',
    ])
    for candidate in candidates:
        path = candidate if os.path.sep in candidate else shutil.which(candidate)
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            _browser_cache = path
            return path
    _browser_cache = ''
    return None


def browser_available() -> bool:
    return _find_browser() is not None


# --------------------------------------------------------------------------- logo
def _logo_png_bytes() -> bytes:
    """Returns the deity logo PNG, or b'' when the asset is unavailable."""
    global _logo_cache
    if _logo_cache is None:
        try:
            _logo_cache = _LOGO_PATH.read_bytes()
        except OSError:
            _logo_cache = b''
    return _logo_cache


def _logo_data_uri() -> str:
    data = _logo_png_bytes()
    if not data:
        return ''
    return 'data:image/png;base64,' + base64.b64encode(data).decode('ascii')


def _png_decode_rgba(data: bytes) -> Optional[Tuple[int, int, bytes, bytes]]:
    """Minimal PNG decoder for the logo: 8-bit RGB/RGBA, non-interlaced.

    Returns (width, height, rgb_bytes, alpha_bytes) or None. Only the stdlib is
    used so the built-in PDF writer keeps working on a machine with no Pillow.
    """
    if not data.startswith(b'\x89PNG\r\n\x1a\n'):
        return None
    pos = 8
    width = height = bit_depth = color_type = interlace = 0
    raw = bytearray()
    try:
        while pos + 8 <= len(data):
            length = struct.unpack('>I', data[pos:pos + 4])[0]
            chunk_type = data[pos + 4:pos + 8]
            chunk = data[pos + 8:pos + 8 + length]
            pos += 12 + length
            if chunk_type == b'IHDR':
                width, height, bit_depth, color_type, _, _, interlace = struct.unpack(
                    '>IIBBBBB', chunk
                )
            elif chunk_type == b'IDAT':
                raw.extend(chunk)
            elif chunk_type == b'IEND':
                break
    except struct.error:
        return None
    if bit_depth != 8 or interlace != 0:
        return None
    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(color_type)
    if not channels or width <= 0 or height <= 0:
        return None
    try:
        pixels = zlib.decompress(bytes(raw))
    except zlib.error:
        return None
    stride = width * channels
    if len(pixels) < height * (stride + 1):
        return None

    def paeth(a: int, b: int, c: int) -> int:
        p = a + b - c
        pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
        if pa <= pb and pa <= pc:
            return a
        return b if pb <= pc else c

    out = bytearray(height * stride)
    prev = bytearray(stride)
    src = 0
    dst = 0
    for _ in range(height):
        filt = pixels[src]
        src += 1
        row = bytearray(pixels[src:src + stride])
        src += stride
        if filt == 1:
            for i in range(channels, stride):
                row[i] = (row[i] + row[i - channels]) & 0xFF
        elif filt == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif filt == 3:
            for i in range(stride):
                left = row[i - channels] if i >= channels else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif filt == 4:
            for i in range(stride):
                left = row[i - channels] if i >= channels else 0
                up = prev[i]
                up_left = prev[i - channels] if i >= channels else 0
                row[i] = (row[i] + paeth(left, up, up_left)) & 0xFF
        elif filt != 0:
            return None
        out[dst:dst + stride] = row
        dst += stride
        prev = row

    rgb = bytearray(width * height * 3)
    alpha = bytearray(width * height)
    for i in range(width * height):
        base = i * channels
        if color_type == 0:
            gray = out[base]
            rgb[i * 3] = rgb[i * 3 + 1] = rgb[i * 3 + 2] = gray
            alpha[i] = 255
        elif color_type == 4:
            gray = out[base]
            rgb[i * 3] = rgb[i * 3 + 1] = rgb[i * 3 + 2] = gray
            alpha[i] = out[base + 1]
        elif color_type == 2:
            rgb[i * 3:i * 3 + 3] = out[base:base + 3]
            alpha[i] = 255
        else:
            rgb[i * 3:i * 3 + 3] = out[base:base + 3]
            alpha[i] = out[base + 3]
    return width, height, bytes(rgb), bytes(alpha)


def _pdf_image_objects(
    writer: '_PdfWriter', data: bytes,
) -> Optional[Tuple[int, int, int]]:
    """Adds a PNG image XObject (RGB + alpha SMask). Returns (ref, width, height)."""
    decoded = _png_decode_rgba(data)
    if not decoded:
        return None
    width, height, rgb, alpha = decoded
    rgb_z = zlib.compress(rgb, 9)
    alpha_z = zlib.compress(alpha, 9)
    smask = writer.add(
        (
            f"<< /Type /XObject /Subtype /Image /Width {width} /Height {height} "
            f"/ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode "
            f"/Length {len(alpha_z)} >>\nstream\n"
        ).encode('ascii') + alpha_z + b"\nendstream"
    )
    image = writer.add(
        (
            f"<< /Type /XObject /Subtype /Image /Width {width} /Height {height} "
            f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode "
            f"/SMask {smask} 0 R /Length {len(rgb_z)} >>\nstream\n"
        ).encode('ascii') + rgb_z + b"\nendstream"
    )
    return image, width, height


# --------------------------------------------------------------------------- HTML
def _esc(value: Any) -> str:
    return html.escape('' if value is None else str(value), quote=True)


def _money(value: Any) -> str:
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return "0.00"


def _qty(value: Any) -> str:
    try:
        return f"{float(value):,.3f}"
    except (TypeError, ValueError):
        return "0.000"


def _bill_html(payload: Dict[str, Any]) -> str:
    dealer = payload.get('dealer') or {}
    items = payload.get('items') or []
    totals = payload.get('totals') or {}

    rows = []
    for idx, item in enumerate(items, start=1):
        rows.append(
            "<tr>"
            f"<td class='num'>{idx}</td>"
            f"<td>{_esc(item.get('date'))}</td>"
            f"<td class='mono'>{_esc(item.get('code'))}</td>"
            f"<td>{_esc(item.get('flower'))}</td>"
            f"<td class='num'>{_qty(item.get('gross'))}</td>"
            f"<td class='num'>{_qty(item.get('less'))}</td>"
            f"<td class='num'>{_qty(item.get('net'))}</td>"
            f"<td class='num'>{_money(item.get('rate'))}</td>"
            f"<td class='num'>{_money(item.get('amount'))}</td>"
            "</tr>"
        )
    if not rows:
        rows.append("<tr><td colspan='9' class='empty'>No billable lines in this cycle.</td></tr>")

    hash_short = str(payload.get('payload_sha256') or '')[:16]
    logo_uri = _logo_data_uri()
    logo_html = (
        f'<img class="logo" src="{logo_uri}" alt="Shree Lagumamma Devi Prasanna">'
        if logo_uri else ''
    )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>NMS Flora Bill {_esc(payload.get('bill_no'))}</title>
<style>
  @page {{ size: A4; margin: 12mm; }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: "Helvetica Neue", Arial, sans-serif; color: #0f172a;
         font-size: 10.5px; margin: 0; }}
  .head {{ display: flex; justify-content: space-between; align-items: center;
           border-bottom: 3px solid #14532d; padding-bottom: 8px; }}
  .brand {{ display: flex; align-items: center; gap: 10px; }}
  .brand .logo {{ height: 60px; width: auto; display: block; }}
  .brand h1 {{ margin: 0; font-size: 24px; letter-spacing: 2px; color: #14532d; }}
  .brand p {{ margin: 2px 0 0; font-size: 10px; color: #475569; }}
  .doc {{ text-align: right; }}
  .doc h2 {{ margin: 0; font-size: 17px; color: #14532d; letter-spacing: 1px; }}
  .doc p {{ margin: 2px 0 0; font-size: 10px; color: #475569; }}
  .meta {{ display: grid; grid-template-columns: 1fr 1fr; gap: 6px 24px;
           margin: 12px 0; padding: 10px 12px; background: #f8fafc;
           border: 1px solid #e2e8f0; border-radius: 4px; }}
  .meta div {{ font-size: 10.5px; }}
  .meta .k {{ color: #64748b; font-size: 9px; text-transform: uppercase;
              letter-spacing: .5px; }}
  .meta .v {{ font-weight: 700; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 4px; }}
  thead th {{ background: #14532d; color: #fff; font-size: 9.5px; padding: 6px 5px;
              text-align: left; }}
  tbody td {{ padding: 5px; border-bottom: 1px solid #e2e8f0; }}
  tbody tr:nth-child(even) td {{ background: #f8fafc; }}
  .num {{ text-align: right; white-space: nowrap; }}
  .mono {{ font-family: "Courier New", monospace; font-weight: 700; }}
  .empty {{ text-align: center; color: #64748b; padding: 18px; }}
  .totals {{ margin-top: 10px; display: flex; justify-content: flex-end; }}
  .totals table {{ width: 62%; }}
  .totals td {{ padding: 5px 8px; border: none; }}
  .totals .label {{ color: #475569; }}
  .totals .grand {{ font-size: 13px; font-weight: 800; color: #14532d;
                    border-top: 2px solid #14532d; }}
  .note {{ margin-top: 14px; padding: 8px 10px; border-left: 3px solid #14532d;
           background: #f0fdf4; font-size: 9.5px; color: #334155; }}
  .foot {{ margin-top: 16px; padding-top: 6px; border-top: 1px solid #cbd5e1;
           display: flex; justify-content: space-between; font-size: 8.5px;
           color: #64748b; }}
  .hash {{ font-family: "Courier New", monospace; }}
</style></head>
<body>
  <div class="head">
    <div class="brand">
      {logo_html}
      <div>
        <h1>NMS FLORA</h1>
        <p>Wholesale Flower Mandi &middot; Hosur &middot; Tamil Nadu</p>
      </div>
    </div>
    <div class="doc">
      <h2>DEALER BILL</h2>
      <p>{_esc(payload.get('cycle_display'))}</p>
      <p>Bill No: <strong>{_esc(payload.get('bill_no'))}</strong></p>
    </div>
  </div>

  <div class="meta">
    <div><div class="k">Dealer</div><div class="v">{_esc(dealer.get('dealer_name'))}</div></div>
    <div><div class="k">WhatsApp / Phone</div><div class="v">{_esc(dealer.get('phone') or 'Not recorded')}</div></div>
    <div><div class="k">Location</div><div class="v">{_esc(dealer.get('location') or '-')}</div></div>
    <div><div class="k">Cycle Period</div><div class="v">{_esc(payload.get('period_start'))} to {_esc(payload.get('period_end'))}</div></div>
    <div><div class="k">Frozen At (server time)</div><div class="v">{_esc(payload.get('frozen_at'))}</div></div>
    <div><div class="k">Timezone</div><div class="v">{_esc(payload.get('timezone'))}</div></div>
  </div>

  <table>
    <thead><tr>
      <th style="width:26px">#</th>
      <th style="width:70px">Date</th>
      <th style="width:34px">Code</th>
      <th>Variety</th>
      <th class="num" style="width:60px">Gross kg</th>
      <th class="num" style="width:52px">Less</th>
      <th class="num" style="width:56px">Net kg</th>
      <th class="num" style="width:58px">Rate</th>
      <th class="num" style="width:72px">Amount</th>
    </tr></thead>
    <tbody>
      {''.join(rows)}
    </tbody>
  </table>

  <div class="totals"><table>
    <tr><td class="label">Total Gross</td><td class="num">{_qty(totals.get('gross'))} kg</td></tr>
    <tr><td class="label">Total Less (10-kg rule)</td><td class="num">{_qty(totals.get('less'))} kg</td></tr>
    <tr><td class="label">Total Net</td><td class="num">{_qty(totals.get('net'))} kg</td></tr>
    <tr><td class="label grand">Total Amount</td><td class="num grand">Rs. {_money(totals.get('amount'))}</td></tr>
  </table></div>

  <div class="note">
    <strong>Final cycle bill.</strong> This bill was frozen from the ledger after the cycle
    closed. The values above cannot be edited or replaced. Any later correction is kept
    separately in the permanent revision history and never changes this document.
  </div>

  <div class="foot">
    <span>Computer-generated by NMS Flora &middot; {_esc(payload.get('issuer'))}</span>
    <span class="hash">SHA-256 {_esc(hash_short)}&hellip;</span>
  </div>
</body></html>"""


# ---------------------------------------------------------------------- browser
def _render_with_browser(html_doc: str) -> Optional[bytes]:
    global _browser_unusable
    if _browser_unusable or _browser_disabled():
        return None
    exe = _find_browser()
    if not exe:
        return None
    with tempfile.TemporaryDirectory(prefix='nms_flora_pdf_') as tmp:
        html_path = os.path.join(tmp, 'bill.html')
        pdf_path = os.path.join(tmp, 'bill.pdf')
        profile = os.path.join(tmp, 'profile')
        with open(html_path, 'w', encoding='utf-8') as f:
            f.write(html_doc)
        base_cmd = [
            exe,
            '--disable-gpu',
            '--no-sandbox',
            '--disable-dev-shm-usage',
            '--no-first-run',
            '--no-default-browser-check',
            '--disable-extensions',
            '--disable-background-networking',
            f'--user-data-dir={profile}',
            '--print-to-pdf-no-header',
            f'--print-to-pdf={pdf_path}',
            Path(html_path).as_uri(),
        ]
        for headless in ('--headless=new', '--headless'):
            cmd = [exe, headless] + base_cmd[1:]
            try:
                subprocess.run(
                    cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=_browser_timeout(), check=False,
                )
            except subprocess.TimeoutExpired:
                # A hung browser will hang every bill; stop after one timeout.
                _browser_unusable = True
                return None
            except (OSError, subprocess.SubprocessError):
                continue
            if os.path.exists(pdf_path) and os.path.getsize(pdf_path) > 200:
                with open(pdf_path, 'rb') as f:
                    data = f.read()
                if data.startswith(b'%PDF'):
                    return data
    # A browser that cannot print is worse than no browser: remember this and
    # use the fast built-in writer for the rest of the process lifetime.
    _browser_unusable = True
    return None


# --------------------------------------------------------------- builtin writer
def _pdf_escape(text: Any) -> str:
    value = str(text if text is not None else '')
    value = value.replace('\u20b9', 'Rs. ')
    value = value.encode('latin-1', errors='replace').decode('latin-1')
    return (
        value.replace('\\', '\\\\')
        .replace('(', '\\(')
        .replace(')', '\\)')
        .replace('\r', ' ')
        .replace('\n', ' ')
    )


def _text(x: float, y: float, value: Any, size: float = 10, bold: bool = False) -> str:
    return (
        f"BT /{'F2' if bold else 'F1'} {size:.2f} Tf "
        f"1 0 0 1 {x:.2f} {y:.2f} Tm ({_pdf_escape(value)}) Tj ET\n"
    )


def _right(x_right: float, y: float, value: Any, size: float = 10, bold: bool = False) -> str:
    text = '' if value is None else str(value)
    width = len(text) * size * (0.56 if bold else 0.52)
    return _text(x_right - width, y, text, size, bold)


def _rule(x1: float, y: float, x2: float, gray: float = 0.65, width: float = 0.6) -> str:
    return f"{gray:.2f} G {width:.2f} w {x1:.2f} {y:.2f} m {x2:.2f} {y:.2f} l S\n"


class _PdfWriter:
    def __init__(self):
        self._objects: List[Optional[bytes]] = [None]

    def reserve(self) -> int:
        self._objects.append(None)
        return len(self._objects) - 1

    def set(self, number: int, body: bytes) -> None:
        self._objects[number] = body

    def add(self, body: bytes) -> int:
        self._objects.append(body)
        return len(self._objects) - 1

    def build(self, root: int) -> bytes:
        out = bytearray(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n')
        offsets = [0] * len(self._objects)
        for number in range(1, len(self._objects)):
            offsets[number] = len(out)
            out += f"{number} 0 obj\n".encode('ascii')
            out += self._objects[number] or b'null'
            out += b"\nendobj\n"
        xref = len(out)
        out += f"xref\n0 {len(self._objects)}\n".encode('ascii')
        out += b"0000000000 65535 f \n"
        for number in range(1, len(self._objects)):
            out += f"{offsets[number]:010d} 00000 n \n".encode('ascii')
        out += (
            f"trailer\n<< /Size {len(self._objects)} /Root {root} 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n"
        ).encode('ascii')
        return bytes(out)


def _table_columns() -> List[Tuple[str, float, str]]:
    # (alignment, x, ...) -> column x anchors
    return [
        ('left', 36.0),
        ('left', 58.0),
        ('left', 122.0),
        ('left', 154.0),
        ('right', 352.0),
        ('right', 398.0),
        ('right', 446.0),
        ('right', 496.0),
        ('right', 559.0),
    ]


def _table_header(y: float) -> str:
    cols = _table_columns()
    out = _rule(36, y - 4, 559, gray=0.2, width=1.0)
    labels = ['#', 'Date', 'Code', 'Variety', 'Gross', 'Less', 'Net', 'Rate', 'Amount']
    for (align, x), label in zip(cols, labels):
        if align == 'right':
            out += _right(x, y, label, size=8.5, bold=True)
        else:
            out += _text(x, y, label, size=8.5, bold=True)
    out += _rule(36, y - 10, 559, gray=0.45, width=0.6)
    return out


def _row(y: float, idx: int, item: Dict[str, Any]) -> str:
    cols = _table_columns()
    values = [
        str(idx),
        str(item.get('date') or ''),
        str(item.get('code') or ''),
        str(item.get('flower') or ''),
        _qty(item.get('gross')),
        _qty(item.get('less')),
        _qty(item.get('net')),
        _money(item.get('rate')),
        _money(item.get('amount')),
    ]
    out = ''
    for (align, x), value in zip(cols, values):
        size = 8.5
        if align == 'right':
            out += _right(x, y, value, size=size)
        else:
            # Keep the variety readable inside its column.
            text = value if len(value) <= 34 else value[:31] + '...'
            out += _text(x, y, text, size=size)
    out += _rule(36, y - 4, 559, gray=0.88, width=0.4)
    return out


def _page_header(
    payload: Dict[str, Any],
    continued: bool,
    logo_dims: Optional[Tuple[int, int]] = None,
) -> str:
    dealer = payload.get('dealer') or {}
    brand_x = 36.0
    out = ''
    if logo_dims and logo_dims[1]:
        img_w, img_h = logo_dims
        draw_h = 40.0
        draw_w = draw_h * img_w / float(img_h)
        out += f"q {draw_w:.2f} 0 0 {draw_h:.2f} 36 776 cm /Im0 Do Q\n"
        brand_x = 36.0 + draw_w + 8.0
    out += _text(brand_x, 808, 'NMS FLORA', size=20, bold=True)
    out += _text(brand_x, 792, 'Wholesale Flower Mandi - Hosur', size=8.5)
    out += _right(559, 808, 'DEALER BILL', size=14, bold=True)
    out += _right(559, 792, str(payload.get('cycle_display') or ''), size=8.5)
    out += _rule(36, 772, 559, gray=0.2, width=1.2)

    if continued:
        out += _text(36, 758, f"Bill {payload.get('bill_no')} - continued", size=9, bold=True)
        out += _text(36, 744, f"Dealer: {dealer.get('dealer_name') or ''}", size=9)
        return out

    left = 36.0
    right = 340.0
    out += _text(left, 754, 'Dealer', size=7.5)
    out += _text(left, 742, str(dealer.get('dealer_name') or ''), size=10, bold=True)
    out += _text(right, 754, 'Bill No', size=7.5)
    out += _text(right, 742, str(payload.get('bill_no') or ''), size=10, bold=True)
    out += _text(left, 726, 'Phone / WhatsApp', size=7.5)
    out += _text(left, 714, str(dealer.get('phone') or 'Not recorded'), size=9)
    out += _text(right, 726, 'Cycle Period', size=7.5)
    out += _text(
        right, 714,
        f"{payload.get('period_start') or ''} to {payload.get('period_end') or ''}",
        size=9,
    )
    out += _text(left, 698, 'Location', size=7.5)
    out += _text(left, 686, str(dealer.get('location') or '-'), size=9)
    out += _text(right, 698, 'Frozen at (server time)', size=7.5)
    out += _text(right, 686, str(payload.get('frozen_at') or ''), size=9)
    out += _table_header(668)
    return out


def _totals_block(y: float, payload: Dict[str, Any]) -> str:
    totals = payload.get('totals') or {}
    out = _rule(320, y, 559, gray=0.2, width=0.9)
    rows = [
        ('Total Gross', f"{_qty(totals.get('gross'))} kg", False),
        ('Total Less (10-kg rule)', f"{_qty(totals.get('less'))} kg", False),
        ('Total Net', f"{_qty(totals.get('net'))} kg", False),
        ('TOTAL AMOUNT', f"Rs. {_money(totals.get('amount'))}", True),
    ]
    for label, value, bold in rows:
        out += _text(326, y - 14, label, size=9, bold=bold)
        out += _right(559, y - 14, value, size=10 if bold else 9, bold=bold)
        y -= 16
    return out


def _render_builtin(payload: Dict[str, Any]) -> bytes:
    items = payload.get('items') or []
    per_first = 30
    per_next = 40
    pages: List[List[Dict[str, Any]]] = []
    if len(items) <= per_first:
        pages.append(items)
    else:
        pages.append(items[:per_first])
        rest = items[per_first:]
        for start in range(0, len(rest), per_next):
            pages.append(rest[start:start + per_next])
    if not pages:
        pages = [[]]

    writer = _PdfWriter()
    catalog = writer.reserve()
    pages_obj = writer.reserve()
    font_regular = writer.add(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
        b"/Encoding /WinAnsiEncoding >>"
    )
    font_bold = writer.add(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold "
        b"/Encoding /WinAnsiEncoding >>"
    )

    logo_ref = None
    logo_dims: Optional[Tuple[int, int]] = None
    logo_png = _logo_png_bytes()
    if logo_png:
        added = _pdf_image_objects(writer, logo_png)
        if added:
            logo_ref, logo_dims = added[0], (added[1], added[2])

    page_refs = []
    row_number = 1
    total_pages = len(pages)
    for page_index, page_items in enumerate(pages):
        continued = page_index > 0
        content = _page_header(payload, continued=continued, logo_dims=logo_dims)
        y = 652.0 if not continued else 728.0
        if not page_items and page_index == 0:
            content += _text(36, y - 16, 'No billable lines in this cycle.', size=9)
        for item in page_items:
            content += _row(y, row_number, item)
            row_number += 1
            y -= 15.5
        if page_index == total_pages - 1:
            content += _totals_block(y - 10, payload)
            content += _text(
                36, 74,
                'FINAL CYCLE BILL - values are frozen and cannot be edited or replaced.',
                size=8, bold=True,
            )
            content += _text(
                36, 62,
                'Any later correction is stored separately in the permanent revision '
                'history and never changes this document.',
                size=7.5,
            )
        content += _rule(36, 44, 559, gray=0.7, width=0.4)
        content += _text(36, 32, 'Computer-generated by NMS Flora', size=7.5)
        content += _right(559, 32, f"Page {page_index + 1} of {total_pages}", size=7.5)
        content += _text(
            36, 20,
            f"SHA-256 {str(payload.get('payload_sha256') or '')[:32]}",
            size=6.5,
        )

        stream = content.encode('latin-1', errors='replace')
        content_obj = writer.add(
            f"<< /Length {len(stream)} >>\nstream\n".encode('ascii')
            + stream
            + b"\nendstream"
        )
        xobjects = ''
        if logo_ref:
            xobjects = f"/XObject << /Im0 {logo_ref} 0 R >> "
        page_obj = writer.add(
            (
                f"<< /Type /Page /Parent {pages_obj} 0 R "
                f"/MediaBox [0 0 {A4_WIDTH:.2f} {A4_HEIGHT:.2f}] "
                f"/Resources << /Font << /F1 {font_regular} 0 R "
                f"/F2 {font_bold} 0 R >> {xobjects}>> "
                f"/Contents {content_obj} 0 R >>"
            ).encode('ascii')
        )
        page_refs.append(page_obj)

    writer.set(catalog, f"<< /Type /Catalog /Pages {pages_obj} 0 R >>".encode('ascii'))
    kids = ' '.join(f"{ref} 0 R" for ref in page_refs)
    writer.set(
        pages_obj,
        f"<< /Type /Pages /Kids [{kids}] /Count {len(page_refs)} >>".encode('ascii'),
    )
    return writer.build(catalog)


# ------------------------------------------------------------------------ public
def render_cycle_bill_pdf(payload: Dict[str, Any]) -> Tuple[bytes, str]:
    """Renders the frozen bill to PDF bytes and returns (bytes, renderer_name)."""
    try:
        browser_pdf = _render_with_browser(_bill_html(payload))
        if browser_pdf:
            return browser_pdf, 'chromium'
    except Exception:
        pass
    return _render_builtin(payload), 'builtin'


def _draw_half_slip_header(
    x_left: float,
    x_right: float,
    payload: Dict[str, Any],
    continued: bool = False,
) -> str:
    dealer = payload.get('dealer') or {}
    y_top = 560.0
    out = [
        _text(x_left, y_top, 'NMS FLORA', size=12, bold=True),
        _right(x_right, y_top, f"Bill #{payload.get('bill_no') or '-'}", size=9.5, bold=True),
        _text(x_left, y_top - 12, 'Wholesale Flower Mandi, Hosur', size=7.2),
        _right(x_right, y_top - 12, str(payload.get('cycle_display') or payload.get('cycle_key') or ''), size=7.2),
        _rule(x_left, y_top - 18, x_right, gray=0.2, width=0.8),
        _text(x_left, y_top - 30, f"Dealer: {dealer.get('dealer_name') or 'UNKNOWN'}", size=8.5, bold=True),
        _right(
            x_right,
            y_top - 30,
            'CONT.' if continued else f"{payload.get('period_start', '')}..{payload.get('period_end', '')}",
            size=7.5,
            bold=continued,
        ),
    ]
    y_hdr = y_top - 46
    out.append(_rule(x_left, y_hdr + 9, x_right, gray=0.35, width=0.6))
    out.append(_text(x_left + 2, y_hdr, '#', size=7.2, bold=True))
    out.append(_text(x_left + 18, y_hdr, 'Date', size=7.2, bold=True))
    out.append(_text(x_left + 68, y_hdr, 'Cd', size=7.2, bold=True))
    out.append(_text(x_left + 88, y_hdr, 'Variety', size=7.2, bold=True))
    out.append(_right(x_left + 225, y_hdr, 'Gross', size=7.2, bold=True))
    out.append(_right(x_left + 258, y_hdr, 'Less', size=7.2, bold=True))
    out.append(_right(x_left + 294, y_hdr, 'Net', size=7.2, bold=True))
    out.append(_right(x_left + 334, y_hdr, 'Rate', size=7.2, bold=True))
    out.append(_right(x_right - 2, y_hdr, 'Amount', size=7.2, bold=True))
    out.append(_rule(x_left, y_hdr - 5, x_right, gray=0.35, width=0.6))
    return ''.join(out)


def _draw_half_slip_row(x_left: float, x_right: float, y: float, idx: int, item: Dict[str, Any]) -> str:
    variety = str(item.get('flower') or '')[:18]
    return (
        _text(x_left + 2, y, str(idx), size=7.2)
        + _text(x_left + 18, y, str(item.get('date') or '')[-5:], size=7.2)
        + _text(x_left + 68, y, str(item.get('code') or '')[:3], size=7.2, bold=True)
        + _text(x_left + 88, y, variety, size=7.2)
        + _right(x_left + 225, y, f"{float(item.get('gross') or 0):.1f}", size=7.2)
        + _right(x_left + 258, y, f"{float(item.get('less') or 0):.1f}", size=7.2)
        + _right(x_left + 294, y, f"{float(item.get('net') or 0):.1f}", size=7.2)
        + _right(x_left + 334, y, f"{float(item.get('rate') or 0):.0f}", size=7.2)
        + _right(x_right - 2, y, _money(item.get('amount')), size=7.2, bold=True)
        + _rule(x_left, y - 4, x_right, gray=0.88, width=0.3)
    )


def _draw_half_slip_totals(x_left: float, x_right: float, y: float, payload: Dict[str, Any]) -> str:
    totals = payload.get('totals') or {}
    return (
        _rule(x_left, y + 6, x_right, gray=0.25, width=0.7)
        + _text(x_left + 2, y - 6, f"Net: {_qty(totals.get('net'))} kg", size=8, bold=True)
        + _right(x_right - 2, y - 6, f"TOTAL: Rs. {_money(totals.get('amount'))}", size=9, bold=True)
        + _text(x_left + 2, 32, f"SHA-256 {str(payload.get('payload_sha256') or '')[:20]}", size=6.2)
    )


def render_cycle_print_pack_pdf(payloads: List[Dict[str, Any]]) -> Tuple[bytes, str]:
    """Renders all dealer bills into ONE duplex-safe A4 landscape print pack PDF.

    Dealers are paired 2-per-A4 sheet (left & right slips). Each dealer pair
    occupies an even number of pages (inserting a duplex blank back page when
    a pair takes an odd number of sheets) so double-sided printing never mixes
    one dealer pair onto the back of another.
    """
    writer = _PdfWriter()
    catalog = writer.reserve()
    pages_obj = writer.reserve()
    font_regular = writer.add(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
        b"/Encoding /WinAnsiEncoding >>"
    )
    font_bold = writer.add(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold "
        b"/Encoding /WinAnsiEncoding >>"
    )

    page_w = A4_HEIGHT  # 841.89 pt (A4 landscape)
    page_h = A4_WIDTH   # 595.28 pt
    mid_x = page_w / 2.0
    left_bounds = (22.0, mid_x - 14.0)
    right_bounds = (mid_x + 14.0, page_w - 22.0)
    rows_per_page = 24

    def _paginate(payload: Dict[str, Any]) -> List[List[Dict[str, Any]]]:
        items = payload.get('items') or []
        if not items:
            return [[]]
        return [items[i:i + rows_per_page] for i in range(0, len(items), rows_per_page)]

    def _add_page(content: str) -> int:
        stream = content.encode('latin-1', errors='replace')
        c_obj = writer.add(
            f"<< /Length {len(stream)} >>\nstream\n".encode('ascii')
            + stream
            + b"\nendstream"
        )
        return writer.add(
            (
                f"<< /Type /Page /Parent {pages_obj} 0 R "
                f"/MediaBox [0 0 {page_w:.2f} {page_h:.2f}] "
                f"/Resources << /Font << /F1 {font_regular} 0 R "
                f"/F2 {font_bold} 0 R >> >> "
                f"/Contents {c_obj} 0 R >>"
            ).encode('ascii')
        )

    page_refs: List[int] = []
    ordered = sorted(
        list(payloads or []),
        key=lambda p: ((p.get('dealer') or {}).get('dealer_name') or '').upper(),
    )

    for idx in range(0, len(ordered), 2):
        pair = ordered[idx:idx + 2]
        left_payload = pair[0]
        right_payload = pair[1] if len(pair) > 1 else None

        left_pages = _paginate(left_payload)
        right_pages = _paginate(right_payload) if right_payload else []
        pair_page_count = max(len(left_pages), len(right_pages) or 1)

        left_row_no = 1
        right_row_no = 1
        for p_i in range(pair_page_count):
            # Center fold/cut divider
            content = (
                f"q 0.65 G 0.5 w [4 4] 0 d {mid_x:.2f} 20 m {mid_x:.2f} {page_h - 20:.2f} l S Q\n"
            )
            if p_i < len(left_pages):
                content += _draw_half_slip_header(left_bounds[0], left_bounds[1], left_payload, continued=(p_i > 0))
                y = 496.0
                for item in left_pages[p_i]:
                    content += _draw_half_slip_row(left_bounds[0], left_bounds[1], y, left_row_no, item)
                    left_row_no += 1
                    y -= 15.0
                if p_i == len(left_pages) - 1:
                    content += _draw_half_slip_totals(left_bounds[0], left_bounds[1], y - 6, left_payload)

            if right_payload and p_i < len(right_pages):
                content += _draw_half_slip_header(right_bounds[0], right_bounds[1], right_payload, continued=(p_i > 0))
                y = 496.0
                for item in right_pages[p_i]:
                    content += _draw_half_slip_row(right_bounds[0], right_bounds[1], y, right_row_no, item)
                    right_row_no += 1
                    y -= 15.0
                if p_i == len(right_pages) - 1:
                    content += _draw_half_slip_totals(right_bounds[0], right_bounds[1], y - 6, right_payload)

            page_refs.append(_add_page(content))

        # Duplex safety: pad odd page count so next dealer pair always starts on front sheet
        if pair_page_count % 2 == 1:
            blank = (
                _text(36, page_h / 2.0 + 8, 'DUPLEX BACK SHEET - INTENTIONALLY BLANK', size=10, bold=True)
                + _text(36, page_h / 2.0 - 8, 'Next dealer pair begins on the front of the next A4 sheet.', size=8)
            )
            page_refs.append(_add_page(blank))

    if not page_refs:
        empty = _text(36, page_h - 60, 'No dealer bills available for this cycle.', size=12, bold=True)
        page_refs.append(_add_page(empty))
        page_refs.append(_add_page(_text(36, page_h / 2.0, 'DUPLEX BACK SHEET', size=9)))

    writer.set(catalog, f"<< /Type /Catalog /Pages {pages_obj} 0 R >>".encode('ascii'))
    kids = ' '.join(f"{ref} 0 R" for ref in page_refs)
    writer.set(
        pages_obj,
        f"<< /Type /Pages /Kids [{kids}] /Count {len(page_refs)} >>".encode('ascii'),
    )
    return writer.build(catalog), 'builtin_print_pack'
