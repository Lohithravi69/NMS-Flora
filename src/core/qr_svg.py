"""
NMS Flora - Pure Python QR Code SVG Generator
100% Python Standard Library (Zero External Dependencies).
Generates crisp vector SVG QR codes for offline LAN access from Android & Tablets.
"""

from typing import List

# Galois Field GF(256) Tables
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _EXP[_i + 255] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D

def _gmul(a: int, b: int) -> int:
    return _EXP[_LOG[a] + _LOG[b]] if a and b else 0

def _rs_poly(nsym: int) -> List[int]:
    g = [1]
    for i in range(nsym):
        gn = [0] * (len(g) + 1)
        root = _EXP[i]
        for j, c in enumerate(g):
            gn[j] ^= _gmul(c, root)
            gn[j + 1] ^= c
        g = gn
    return list(reversed(g))

def _rs_encode(data: List[int], nsym: int) -> List[int]:
    gen = _rs_poly(nsym)
    res = list(data) + [0] * nsym
    for i in range(len(data)):
        c = res[i]
        if c != 0:
            for j in range(1, len(gen)):
                res[i + j] ^= _gmul(gen[j], c)
    return res[len(data):]

# Version Specs: (size, total_bytes, data_bytes_L, ec_bytes_L, align_coords)
_VERSION_SPECS = {
    1: (21, 26, 19, 7, []),
    2: (25, 44, 34, 10, [18]),
    3: (29, 70, 55, 15, [22]),
    4: (33, 100, 80, 20, [26]),
}

def make_qr_matrix(text: str) -> List[List[int]]:
    raw_bytes = text.encode('utf-8')
    data_len = len(raw_bytes)

    chosen_ver = None
    for ver in (1, 2, 3, 4):
        size, total_b, data_b, ec_b, align = _VERSION_SPECS[ver]
        needed_bits = 4 + 8 + (data_len * 8)
        if (needed_bits + 7) // 8 <= data_b:
            chosen_ver = ver
            break

    if chosen_ver is None:
        raise ValueError(f"Text too long for built-in QR generator ({data_len} bytes)")

    size, total_b, data_b, ec_b, align_coords = _VERSION_SPECS[chosen_ver]

    bits = []
    # Byte mode indicator: 0100
    for b in (0, 1, 0, 0): bits.append(b)
    # Character count indicator: 8 bits
    for i in range(7, -1, -1):
        bits.append((data_len >> i) & 1)
    # Data bytes
    for byte in raw_bytes:
        for i in range(7, -1, -1):
            bits.append((byte >> i) & 1)
    # Terminator (up to 4 zero bits)
    term = min(4, (data_b * 8) - len(bits))
    for _ in range(term):
        bits.append(0)
    # Align to 8 bits
    while len(bits) % 8 != 0:
        bits.append(0)
    # Convert to bytes
    data_codewords = []
    for i in range(0, len(bits), 8):
        val = 0
        for j in range(8):
            val = (val << 1) | bits[i + j]
        data_codewords.append(val)
    # Pad bytes (0xEC, 0x11)
    pad = [0xEC, 0x11]
    pad_idx = 0
    while len(data_codewords) < data_b:
        data_codewords.append(pad[pad_idx % 2])
        pad_idx += 1

    # Error Correction Codewords
    ec_codewords = _rs_encode(data_codewords, ec_b)
    all_codewords = data_codewords + ec_codewords

    # Bit representation of all codewords
    data_bits = []
    for cw in all_codewords:
        for i in range(7, -1, -1):
            data_bits.append((cw >> i) & 1)

    # Matrix: None = unallocated, 0 = light, 1 = dark
    matrix = [[None] * size for _ in range(size)]
    is_function = [[False] * size for _ in range(size)]

    def set_module(r: int, c: int, val: int, is_func: bool = True):
        if 0 <= r < size and 0 <= c < size:
            matrix[r][c] = val
            if is_func:
                is_function[r][c] = True

    # 1. Finder patterns (7x7) + Separators (8x8)
    def place_finder(top_r: int, top_c: int):
        for r in range(-1, 8):
            for c in range(-1, 8):
                pr, pc = top_r + r, top_c + c
                if 0 <= pr < size and 0 <= pc < size:
                    if 0 <= r <= 6 and 0 <= c <= 6:
                        if r in (0, 6) or c in (0, 6) or (2 <= r <= 4 and 2 <= c <= 4):
                            set_module(pr, pc, 1)
                        else:
                            set_module(pr, pc, 0)
                    else:
                        set_module(pr, pc, 0)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    # 2. Timing Patterns
    for i in range(8, size - 8):
        v = 1 if i % 2 == 0 else 0
        set_module(6, i, v)
        set_module(i, 6, v)

    # 3. Alignment Patterns (5x5)
    for ac in align_coords:
        ar = ac
        if not (ar < 9 and ac < 9) and not (ar < 9 and ac > size - 9) and not (ar > size - 9 and ac < 9):
            for r in range(-2, 3):
                for c in range(-2, 3):
                    pr, pc = ar + r, ac + c
                    if abs(r) == 2 or abs(c) == 2 or (r == 0 and c == 0):
                        set_module(pr, pc, 1)
                    else:
                        set_module(pr, pc, 0)

    # 4. Dark Module
    set_module(4 * chosen_ver + 9, 8, 1)

    # 5. Format info reservation
    for i in range(9):
        if not is_function[8][i]: set_module(8, i, 0)
        if not is_function[i][8]: set_module(i, 8, 0)
    for i in range(size - 8, size):
        if not is_function[8][i]: set_module(8, i, 0)
        if not is_function[i][8]: set_module(i, 8, 0)

    # 6. Data Placement in 2-column zig-zag
    bit_idx = 0
    c = size - 1
    up = True
    while c > 0:
        if c == 6:
            c -= 1
        cols = [c, c - 1]
        rows = list(range(size - 1, -1, -1)) if up else list(range(size))
        for r in rows:
            for col in cols:
                if not is_function[r][col]:
                    val = data_bits[bit_idx] if bit_idx < len(data_bits) else 0
                    matrix[r][col] = val
                    bit_idx += 1
        up = not up
        c -= 2

    # 7. Apply Mask (Pattern 0: (row + col) % 2 == 0)
    final_matrix = [row[:] for row in matrix]
    for r in range(size):
        for col in range(size):
            if not is_function[r][col]:
                if (r + col) % 2 == 0:
                    final_matrix[r][col] ^= 1

    # 8. Write Format Information (EC Level L, Mask 0: 0x77C4)
    FORMAT_INFO = 0x77C4
    fmt_bits = [(FORMAT_INFO >> i) & 1 for i in range(14, -1, -1)]

    tl_coords = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
                 (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
    for i, (r, col) in enumerate(tl_coords):
        final_matrix[r][col] = fmt_bits[i]

    for i in range(7):
        final_matrix[size - 1 - i][8] = fmt_bits[i]
    for i in range(8):
        final_matrix[8][size - 8 + i] = fmt_bits[7 + i]

    return final_matrix

def generate_qr_svg(text: str, margin: int = 4, size_px: int = 220) -> str:
    matrix = make_qr_matrix(text)
    n = len(matrix)
    total_dim = n + 2 * margin

    rects = []
    for r in range(n):
        for c in range(n):
            if matrix[r][c] == 1:
                rects.append(f"M{c + margin},{r + margin}h1v1h-1z")

    path_d = "".join(rects)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total_dim} {total_dim}" '
        f'width="{size_px}" height="{size_px}" shape-rendering="crispEdges">\n'
        f'  <rect width="{total_dim}" height="{total_dim}" fill="#ffffff"/>\n'
        f'  <path d="{path_d}" fill="#0f172a"/>\n'
        f'</svg>'
    )
