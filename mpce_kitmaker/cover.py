"""Expansion cover art: use the pack's own image if it has one, otherwise draw a badge.

The drawn badge is a 700 x 700 PNG (the size Akai recommends) written with the standard
library only: a two-colour gradient, a pad grid motif and the title in a 5x7 pixel font,
so it stays legible when standalone MPC shrinks it to 200 x 200.
"""

import hashlib
import struct
import subprocess
import zlib
from pathlib import Path

SIZE = 700
IMAGE_EXTS = {".png", ".jpg", ".jpeg"}
PREFERRED_NAMES = ("cover", "artwork", "art", "folder", "front", "expansion")

FONT = {  # 5x7 pixel font, rows top to bottom, '#' = on
    'A': ' ### #   ##   #######   ##   ##   #',
    'B': '#### #   ##   ##### #   ##   ##### ',
    'C': ' ### #   ##    #    #    #   # ### ',
    'D': '#### #   ##   ##   ##   ##   ##### ',
    'E': '######    #    #### #    #    #####',
    'F': '######    #    #### #    #    #    ',
    'G': ' ### #   ##    # ####   ##   # ####',
    'H': '#   ##   ##   #######   ##   ##   #',
    'I': ' ###   #    #    #    #    #   ### ',
    'J': '  ###   #    #    #    # #  #  ##  ',
    'K': '#   ##  # # #  ##   # #  #  # #   #',
    'L': '#    #    #    #    #    #    #####',
    'M': '#   ### ### # ##   ##   ##   ##   #',
    'N': '#   ###  ## # ##  ###   ##   ##   #',
    'O': ' ### #   ##   ##   ##   ##   # ### ',
    'P': '#### #   ##   ##### #    #    #    ',
    'Q': ' ### #   ##   ##   ## # ##  #  ## #',
    'R': '#### #   ##   ##### # #  #  # #   #',
    'S': ' #####    #     ###     #    ##### ',
    'T': '#####  #    #    #    #    #    #  ',
    'U': '#   ##   ##   ##   ##   ##   # ### ',
    'V': '#   ##   ##   ##   ##   # # #   #  ',
    'W': '#   ##   ##   ## # ## # ## # # # # ',
    'X': '#   ##   # # #   #   # # #   ##   #',
    'Y': '#   ##   # # #   #    #    #    #  ',
    'Z': '#####    #   #   #   #   #    #####',
    '0': ' ### #   ##  ### # ###  ##   # ### ',
    '1': '  #   ##    #    #    #    #   ### ',
    '2': ' ### #   #    #   #   #   #   #####',
    '3': '#####   #   #     #     ##   # ### ',
    '4': '   #   ##  # # #  # #####   #    # ',
    '5': '######    ####     #    ##   # ### ',
    '6': '  ##  #   #    #### #   ##   # ### ',
    '7': '#####    #   #   #   #    #    #   ',
    '8': ' ### #   ##   # ### #   ##   # ### ',
    '9': ' ### #   ##   # ####    #   #  ##  ',
    ' ': '                                   ',
    '-': '               #####               ',
    '&': ' ##  #  # # #   #   # # ##  #  ## #',
    "'": '  #    #   #                       ',
    '.': '                          ##   ##  ',
    '!': '  #    #    #    #    #         #  ',
}


def _palette(title):
    h = hashlib.sha1(title.encode("utf-8")).digest()
    hue = h[0] / 255.0

    def hsv(hh, s, v):
        i = int(hh * 6) % 6
        f = hh * 6 - int(hh * 6)
        p, q, t = v * (1 - s), v * (1 - f * s), v * (1 - (1 - f) * s)
        r, g, b = [(v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q)][i]
        return int(r * 255), int(g * 255), int(b * 255)

    return hsv(hue, 0.85, 0.35), hsv((hue + 0.12) % 1.0, 0.9, 0.95)


def _png(path, rows):
    raw = b"".join(b"\x00" + bytes(r) for r in rows)

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", SIZE, SIZE, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
    Path(path).write_bytes(png)


def _wrap(title, max_chars):
    words, lines, cur = title.upper().split(), [], ""
    for w in words:
        if len(w) > max_chars:
            w = w[:max_chars]
        if not cur:
            cur = w
        elif len(cur) + 1 + len(w) <= max_chars:
            cur += " " + w
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines[:4]


def draw_cover(path, title, subtitle="MPCe"):
    dark, bright = _palette(title)
    img = [[0, 0, 0] * SIZE for _ in range(SIZE)]
    for y in range(SIZE):
        t = y / (SIZE - 1)
        r = int(dark[0] * (1 - t) + 8 * t)
        g = int(dark[1] * (1 - t) + 8 * t)
        b = int(dark[2] * (1 - t) + 12 * t)
        row = bytearray([r, g, b] * SIZE)
        img[y] = row

    def rect(x0, y0, x1, y1, col):
        for yy in range(max(0, y0), min(SIZE, y1)):
            row = img[yy]
            for xx in range(max(0, x0), min(SIZE, x1)):
                row[xx * 3:xx * 3 + 3] = bytes(col)

    # 4x4 pad grid motif, top right, with quadrant lines (MPCe)
    pad, gap, gx, gy = 38, 8, SIZE - 4 * 38 - 3 * 8 - 50, 50
    for row_i in range(4):
        for col_i in range(4):
            x, y = gx + col_i * (pad + gap), gy + row_i * (pad + gap)
            lit = (row_i * 4 + col_i) % 5 == 0
            col = bright if lit else tuple(min(255, c + 40) for c in dark)
            rect(x, y, x + pad, y + pad, col)
            rect(x + pad // 2, y, x + pad // 2 + 1, y + pad, (0, 0, 0))
            rect(x, y + pad // 2, x + pad, y + pad // 2 + 1, (0, 0, 0))

    def text(s, x, y, scale, col):
        for ch in s:
            glyph = FONT.get(ch, FONT[" "])
            for gy_ in range(7):
                for gx_ in range(5):
                    if glyph[gy_ * 5 + gx_] == "#":
                        rect(x + gx_ * scale, y + gy_ * scale, x + (gx_ + 1) * scale,
                             y + (gy_ + 1) * scale, col)
            x += 6 * scale

    lines = _wrap(title, 11)
    scale = 9
    y = SIZE - 70 - len(lines) * 8 * scale
    for line in lines:
        text(line, 50, y, scale, (245, 245, 245))
        y += 8 * scale
    text(subtitle.upper(), 50, SIZE - 60, 4, bright)
    _png(path, img)


def find_pack_image(pack_dir):
    images = [p for p in Path(pack_dir).rglob("*") if p.suffix.lower() in IMAGE_EXTS
              and not any(part.startswith(".") for part in p.parts)]
    if not images:
        return None

    def rank(p):
        stem = p.stem.lower()
        named = any(n in stem for n in PREFERRED_NAMES)
        return (not named, len(p.relative_to(pack_dir).parts), -p.stat().st_size)

    return min(images, key=rank)


def convert_image(src, dest):
    """Centre-crop to a square and scale to 700 x 700 PNG with ffmpeg."""
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(src), "-vf",
         f"crop='min(iw,ih)':'min(iw,ih)',scale={SIZE}:{SIZE}", "-frames:v", "1",
         "-pix_fmt", "rgb24", str(dest)], capture_output=True)
    return proc.returncode == 0 and Path(dest).is_file()
