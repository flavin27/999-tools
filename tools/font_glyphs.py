#!/usr/bin/env python3
"""Adds accented Latin letters to the 4 game fonts (etc/kanji_{n,b,i,s}.dat).

    python3 tools/font_glyphs.py <original_fonts_dir> <out_dir> [-c charmap.txt] [--preview[=font]]

Writes the new fonts to <out_dir> and the charmap of the new letters
(default ./charmap.txt). --preview prints the new glyphs of one font.

Font layout (SIR0):
  0x10..      glyphs: u16 code, u8 0, u8 top row, i8 x, u8 rows,
              u8 advance, u8 last inked row, then one u16 per row
              (bit 0 = leftmost column); the last row is always blank
  sub-header  u32 count, u32 1, u32 ?, u32 pointer to the glyphs,
              one u16 per glyph = offset (in u16 units) from the glyphs
The table is sorted by code. Each new letter gets a 2-byte Shift-JIS code the
game does not use (0x8540 upward, in the order of LETTERS below).

Every new glyph is built from the base letter of the same font: the accent goes
on top (2 rows + 1 gap when there is room; no gap with only 2 free rows; the
letter is squashed when there is no room at all), the cedilla goes below.
Accented "i" uses a dotless "i".
"""
import os
import struct
import sys

FONTS = ['kanji_n', 'kanji_b', 'kanji_i', 'kanji_s']
# codes follow this order: only append, so existing codes stay stable
LETTERS = [
    ('á', 'a', 'acute'), ('à', 'a', 'grave'), ('â', 'a', 'circ'), ('ã', 'a', 'tilde'),
    ('é', 'e', 'acute'), ('ê', 'e', 'circ'), ('í', 'i', 'acute'),
    ('ó', 'o', 'acute'), ('ô', 'o', 'circ'), ('õ', 'o', 'tilde'), ('ú', 'u', 'acute'),
    ('ü', 'u', 'diaeresis'), ('ç', 'c', 'cedilla'),
    ('Á', 'A', 'acute'), ('À', 'A', 'grave'), ('Â', 'A', 'circ'), ('Ã', 'A', 'tilde'),
    ('É', 'E', 'acute'), ('Ê', 'E', 'circ'), ('Í', 'I', 'acute'),
    ('Ó', 'O', 'acute'), ('Ô', 'O', 'circ'), ('Õ', 'O', 'tilde'), ('Ú', 'U', 'acute'),
    ('Ç', 'C', 'cedilla'),
    ('º', 'o', 'ordinal'), ('ª', 'a', 'ordinal'),
]
FIRST_CODE = 0x8540

# 2-row accents, columns relative to the center c
ACCENT_ROWS = {
    'acute': [[1], [0]],
    'grave': [[-1], [0]],
    'circ': [[0], [-1, 1]],
    'tilde': [[-1, 0, 2], [-2, 0, 1]],
    'diaeresis': [[], [-1, 1]],
}


class Glyph:
    """rows as stored in the file, including the trailing blank ones."""
    def __init__(self, code, top, x, advance, rows, last=None, b2=0):
        self.code, self.top, self.x, self.advance, self.rows, self.b2 = code, top, x, advance, rows, b2
        if last is None:
            k = max((i for i, r in enumerate(rows) if r), default=0)
            last = top + k
        self.last = last

    @property
    def lines(self):
        """rows without the trailing blank ones"""
        r = list(self.rows)
        while len(r) > 1 and r[-1] == 0:
            r.pop()
        return r

    def bytes(self):
        b = struct.pack('<HBBbBBB', self.code, self.b2, self.top, self.x, len(self.rows), self.advance, self.last)
        return b + b''.join(struct.pack('<H', r) for r in self.rows)


def new_glyph(code, top, x, advance, lines, b2=0):
    return Glyph(code, top, x, advance, list(lines) + [0], b2=b2)


def read_font(path):
    d = open(path, 'rb').read()
    sub, = struct.unpack_from('<I', d, 4)
    n, one, extra, base = struct.unpack_from('<4I', d, sub)
    offs = struct.unpack_from(f'<{n}H', d, sub + 16)
    ps = [base + o * 2 for o in offs] + [sub]
    glyphs = []
    for i in range(n):
        p = ps[i]
        code, zero, top, x, nrows, advance, last = struct.unpack_from('<HBBbBBB', d, p)
        rows = list(struct.unpack_from(f'<{nrows}H', d, p + 8))
        glyphs.append(Glyph(code, top, x, advance, rows, last, zero))
    return glyphs, (one, extra)


def write_font(path, glyphs, header):
    glyphs = sorted(glyphs, key=lambda g: g.code)
    body = bytearray()
    offs = []
    for g in glyphs:
        offs.append(len(body) // 2)
        body += g.bytes()
    if offs[-1] > 0xFFFF:
        sys.exit('font too big for the u16 offset table')
    out = bytearray(b'SIR0' + b'\0' * 12) + body
    while len(out) % 4:
        out.append(0xAA)
    sub = len(out)
    out += struct.pack('<4I', len(glyphs), header[0], header[1], 0x10)
    out += b''.join(struct.pack('<H', o) for o in offs)
    while len(out) % 16:
        out.append(0xAA)
    rel = len(out)
    struct.pack_into('<II', out, 4, sub, rel)
    # pointers: 0x04, 0x08 and sub+12 (deltas as 7-bit varints)
    for v in (4, 4, sub + 12 - 8):
        tmp = []
        while True:
            tmp.append(v & 0x7F)
            v >>= 7
            if not v:
                break
        for k in range(len(tmp) - 1, 0, -1):
            out.append(tmp[k] | 0x80)
        out.append(tmp[0])
    out.append(0)
    while len(out) % 16:
        out.append(0xAA)
    open(path, 'wb').write(out)


def columns(mask):
    return [b for b in range(16) if mask >> b & 1]


def center(lines):
    cols = [c for m in lines[:2] for c in columns(m)] or [0]
    return (min(cols) + max(cols) + 1) // 2


def dotless(g):
    """'i' without the dot: drops the top rows up to the first blank one."""
    k = 0
    while k < len(g.lines) and g.lines[k]:
        k += 1
    while k < len(g.lines) and not g.lines[k]:
        k += 1
    if k == 0 or k >= len(g.lines):
        return g.top, g.lines
    return g.top + k, g.lines[k:]


def draw(cols, c):
    m = 0
    for dc in cols:
        b = c + dc
        if 0 <= b < 16:
            m |= 1 << b
    return m


def accented(base, accent, line_height, code):
    top, lines = dotless(base) if base.code == ord('i') else (base.top, list(base.lines))
    lines = list(lines)
    c = center(lines)
    if accent == 'cedilla':
        c = center(lines[::-1])
        free = line_height - 1 - (top + len(lines) - 1)
        if free >= 2:
            lines += [1 << c, (1 << c) | (1 << max(c - 1, 0))]
        elif free == 1:
            lines += [1 << c]
        else:
            lines[-1] |= 1 << c
        return new_glyph(code, top, base.x, base.advance, lines, base.b2)
    pat = [draw(r, c) for r in ACCENT_ROWS[accent]]
    if top >= 3:
        return new_glyph(code, top - 3, base.x, base.advance, pat + [0] + lines, base.b2)
    if top == 2:
        return new_glyph(code, 0, base.x, base.advance, pat + lines, base.b2)
    # no room: squash the letter by removing rows from the middle
    missing = 2 - top
    mid = len(lines) // 2
    lines = lines[:mid - missing // 2] + lines[mid - missing // 2 + missing:]
    return new_glyph(code, 0, base.x, base.advance, pat + lines, base.b2)


def ordinal(capital, letter, code):
    if letter == 'o':
        shape = [0b010, 0b101, 0b010, 0, 0b111]
    else:
        shape = [0b110, 0b101, 0b110, 0, 0b111]
    return new_glyph(code, capital.top, capital.x, 4, shape)


def build(in_dir, out_dir, charmap_path, preview=None):
    os.makedirs(out_dir, exist_ok=True)
    mapping = {ch: FIRST_CODE + i for i, (ch, _, _) in enumerate(LETTERS)}
    for name in FONTS:
        glyphs, header = read_font(os.path.join(in_dir, name + '.dat'))
        by_code = {g.code: g for g in glyphs}
        if any(c in by_code for c in mapping.values()):
            sys.exit(f'{name}: codes 0x85xx are already in use (font already patched?)')
        height = max(g.top + len(g.rows) for g in glyphs if 0x20 < g.code < 0x7F)
        added = []
        for ch, b, acc in LETTERS:
            if acc == 'ordinal':
                g = ordinal(by_code[ord('A')], b, mapping[ch])
            else:
                g = accented(by_code[ord(b)], acc, height, mapping[ch])
            added.append(g)
            if preview == name:
                print(f'{name} {ch} top {g.top} rows {len(g.lines)}')
                for r in range(height):
                    k = r - g.top
                    m = g.lines[k] if 0 <= k < len(g.lines) else 0
                    print('   ' + ''.join('#' if m >> b & 1 else '.' for b in range(8)))
        write_font(os.path.join(out_dir, name + '.dat'), glyphs + added, header)
        print(f'{name}: {len(glyphs)} + {len(added)} glyphs (line height {height})')
    with open(charmap_path, 'w', encoding='utf-8') as f:
        f.write('# generated by font_glyphs.py\n')
        for ch, code in mapping.items():
            f.write(f'{ch}={code:04X}\n')
    print(f'charmap -> {charmap_path}')


def main():
    args, charmap, preview = [], None, None
    it = iter(sys.argv[1:])
    for a in it:
        if a == '-c':
            charmap = next(it, None)
        elif a.startswith('--preview'):
            preview = a.partition('=')[2] or 'kanji_n'
        else:
            args.append(a)
    if len(args) != 2:
        sys.exit(__doc__)
    build(args[0], args[1], charmap or 'charmap.txt', preview)


if __name__ == '__main__':
    main()
