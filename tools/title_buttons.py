#!/usr/bin/env python3
"""Redraws the title screen buttons (AT6P images) with new labels.

    python3 tools/title_buttons.py <rom.nds> <fonts_dir> <labels.tsv> <out_dir>
                                   [-m charmap.txt] [--preview=sheet.png]

Decompressed image layout (SIR0): sub-header with x0, y0, x1, y1 (in tiles,
screen position), 0, ?, pixels, palette, cells. Pixels are 8 bpp, a linear
bitmap of (x1-x0+1)*8 by (y1-y0+1)*8. The original text is white (255) with a
black outline (1); the _d (disabled) and _p (pressed) variants only change the
fill color.
"""
import os
import struct
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import at6p  # noqa: E402
import font_glyphs  # noqa: E402
from ndsrom import Rom  # noqa: E402

FOLDER = 'bg/minigame/start/resource/'
VARIANTS = ['', '_d', '_p']
OUTLINE = 1
TEXT_TOP = 7                        # row of the capital letters' top


def image_geometry(x):
    sub, = struct.unpack_from('<I', x, 4)
    h = struct.unpack_from('<9I', x, sub)
    w = (h[2] - h[0] + 1) * 8
    a = (h[3] - h[1] + 1) * 8
    return w, a, h[6]


def load_font(folder, name='kanji_s'):
    glyphs, _ = font_glyphs.read_font(os.path.join(folder, name + '.dat'))
    return {g.code: g for g in glyphs}


def read_charmap(path):
    m = {}
    if not path:
        return m
    for line in open(path, encoding='utf-8'):
        line = line.rstrip('\n')
        if '=' in line and not line.startswith('#'):
            ch, hx = line.split('=', 1)
            m[ch] = int(hx, 16)
    return m


def read_labels(path):
    labels = []
    for n, line in enumerate(open(path, encoding='utf-8'), 1):
        line = line.rstrip('\r\n')
        if not line.strip() or line.startswith('#'):
            continue
        if '\t' not in line:
            sys.exit(f'{path}:{n}: expected <button><TAB><label>')
        name, label = line.split('\t', 1)
        labels.append((name.strip(), label))
    return labels


def rasterize(text, font, charmap):
    """Set of inked (x, y) points; y=0 is the top of the capitals."""
    pts = set()
    cx = 0
    for ch in text:
        if ch == ' ':
            cx += 3
            continue
        code = charmap.get(ch, ord(ch))
        if code not in font:
            sys.exit(f'character {ch!r} is not in the font (missing -m charmap?)')
        g = font[code]
        for j, r in enumerate(g.lines):
            for b in range(16):
                if r >> b & 1:
                    pts.add((cx + g.x + b, g.top + j))
        cx += g.advance + 1         # +1 for the outline
    return pts


def erase(px, w, a, mask):
    """Copies the background from the same row: it is made of horizontal stripes."""
    out = bytearray(px)
    for (x, y) in mask:
        for dx in range(24, w):
            for s in (-dx, dx):
                xx = x + s
                if 10 <= xx < w - 10 and (xx, y) not in mask:
                    out[y * w + x] = px[y * w + xx]
                    break
            else:
                continue
            break
    return out


def text_mask(variants, w, a):
    """Pixels of the original text: outline/fill inside the inner area, + 1 px."""
    base = variants['']
    m = set()
    for y in range(3, a - 3):
        for x in range(6, w - 6):
            i = y * w + x
            if base[i] in (OUTLINE, 255) or any(v[i] != base[i] for v in variants.values()):
                m.add((x, y))
    grown = set()
    for (x, y) in m:
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if 3 <= y + dy < a - 3 and 6 <= x + dx < w - 6:
                    grown.add((x + dx, y + dy))
    return grown


def fill_color(base, var):
    c = Counter(var[i] for i in range(len(base)) if base[i] == 255 and var[i] != 255)
    return c.most_common(1)[0][0] if c else 255


def draw_text(px, w, a, pts, color, top):
    width = max(x for x, y in pts) - min(x for x, y in pts) + 1
    x0 = (w - width) // 2 - min(x for x, y in pts)
    ink = {(x + x0, y + top) for x, y in pts}
    border = set()
    for (x, y) in ink:
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                border.add((x + dx, y + dy))
    out = bytearray(px)
    for (x, y) in border - ink:
        if 0 <= x < w and 0 <= y < a:
            out[y * w + x] = OUTLINE
    for (x, y) in ink:
        out[y * w + x] = color
    return out, width


def main():
    args, charmap_path, preview = [], None, None
    it = iter(sys.argv[1:])
    for a in it:
        if a == '-m':
            charmap_path = next(it, None)
        elif a.startswith('--preview='):
            preview = a.split('=', 1)[1]
        else:
            args.append(a)
    if len(args) != 4:
        sys.exit(__doc__)
    rom_path, fonts_dir, labels_path, out_dir = args
    rom = Rom(rom_path)
    charmap = read_charmap(charmap_path)
    font = load_font(fonts_dir)
    images = []
    for name, text in read_labels(labels_path):
        if FOLDER + name + '.dat' not in rom.names:
            sys.exit(f'{labels_path}: unknown button {name!r}')
        data = {v: at6p.decompress(rom.read(FOLDER + name + v + '.dat'))
                for v in VARIANTS if FOLDER + name + v + '.dat' in rom.names}
        w, a, off = image_geometry(data[''])
        pix = {v: d[off:off + w * a] for v, d in data.items()}
        mask = text_mask(pix, w, a)
        pts = rasterize(text, font, charmap)
        for v, d in data.items():
            color = fill_color(pix[''], pix[v])
            new, width = draw_text(erase(pix[v], w, a, mask), w, a, pts, color, TEXT_TOP)
            if width > w - 16:
                sys.exit(f'{name}: "{text}" is too wide ({width} px, max {w - 16})')
            img = bytearray(d)
            img[off:off + w * a] = new
            dst = os.path.join(out_dir, FOLDER, name + v + '.dat')
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            header_b4 = rom.read(FOLDER + name + v + '.dat')[4]
            open(dst, 'wb').write(at6p.compress(bytes(img), header_b4))
            images.append((img, w, a, off))
    if preview:
        write_preview(preview, images)
    print(f'{len(images)} button image(s) written to {out_dir}')


def write_preview(path, images):
    from PIL import Image
    height = sum(a + 2 for _, _, a, _ in images)
    width = max(w for _, w, _, _ in images)
    sheet = Image.new('RGB', (width, height), (40, 40, 40))
    y = 0
    for img, w, a, off in images:
        sub, = struct.unpack_from('<I', img, 4)
        pal_off = struct.unpack_from('<9I', img, sub)[7]
        pal = [struct.unpack_from('<H', img, pal_off + 2 * i)[0] for i in range(256)]
        rgb = [((c & 31) * 255 // 31, (c >> 5 & 31) * 255 // 31, (c >> 10 & 31) * 255 // 31) for c in pal]
        im = Image.new('RGB', (w, a))
        im.putdata([rgb[b] for b in img[off:off + w * a]])
        sheet.paste(im, (0, y))
        y += a + 2
    sheet.resize((width * 3, height * 3), Image.NEAREST).save(path)


if __name__ == '__main__':
    main()
