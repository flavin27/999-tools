#!/usr/bin/env python3
"""Text of the SIR0 data files in etc/ (item.dat, file.dat, sysmes.dat...).

    python3 tools/sir0text.py extract <file.dat> <out.txt>
    python3 tools/sir0text.py insert [-m charmap.txt] <file.dat> <translation.txt> <out.dat>

SIR0 layout: "SIR0", sub-header pointer (0x04), relocation list pointer (0x08).
The relocation list (7-bit varints, as deltas) gives the position of EVERY
pointer in the file. Each pointer to the start of a text string becomes one
block in the .txt:

    [OOOOOO,OOOOOO]   offset(s) of the string in the original file
    original text
    translated text   (equal to the original = left untouched)

The same text used at several offsets is listed once. On insertion, changed
strings are appended at the end of the data area (before the relocation list)
and the pointers that referenced them are redirected. The old strings stay in
the file, unused. Nothing else moves.
"""
import re
import struct
import sys

SPECIAL = {0x8272: "'", 0x8263: '"', 0x8753: '\\', 0x8752: '{br}'}
REVERSE = {v: k for k, v in SPECIAL.items()}


def is_lead(c):
    return 0x81 <= c <= 0x9F or 0xE0 <= c <= 0xFC


def load(path):
    d = open(path, 'rb').read()
    if d[:4] != b'SIR0':
        sys.exit(f'{path}: not a SIR0 file')
    sub, rel = struct.unpack_from('<II', d, 4)
    locs, p, cur = [], rel, 0
    while True:
        v = 0
        while True:
            b = d[p]
            p += 1
            v = (v << 7) | (b & 0x7F)
            if not b & 0x80:
                break
        if v == 0:
            break
        cur += v
        locs.append(cur)
    return d, sub, rel, locs


def is_string(d, t, rel):
    """Does offset t point to the start of a text string?"""
    if not (0x10 <= t < rel):
        return False
    z = d.find(b'\0', t, rel)
    if z <= t:
        return False
    s = d[t:z]
    i = 0
    while i < len(s):
        c = s[i]
        if is_lead(c):
            if i + 1 >= len(s):
                return False
            i += 2
        elif c >= 0x20 and c < 0x7F or c in (0x0A, 0x0D, 0x09):
            i += 1
        else:
            return False
    return True


def encode(s):
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if is_lead(c) and i + 1 < len(s):
            w = (c << 8) | s[i + 1]
            out.append(SPECIAL.get(w, f'{{{w:04X}}}'))
            i += 2
        elif c < 0x20 or c >= 0x80 or chr(c) in '{}\\\'"':
            out.append(f'{{{c:02X}}}')
            i += 1
        else:
            out.append(chr(c))
            i += 1
    return ''.join(out)


def decode(t, charmap):
    out = bytearray()
    i = 0
    while i < len(t):
        if t.startswith('{br}', i):
            out += b'\x87\x52'
            i += 4
            continue
        m = re.match(r'\{([0-9A-Fa-f]{4}|[0-9A-Fa-f]{2})\}', t[i:])
        if m:
            out += bytes.fromhex(m.group(1))
            i += len(m.group(0))
            continue
        ch = t[i]
        if ch in REVERSE:
            out += struct.pack('>H', REVERSE[ch])
        elif ord(ch) < 0x80:
            out.append(ord(ch))
        elif ch in charmap:
            out += charmap[ch]
        else:
            raise ValueError(f'character not in the charmap: {ch!r}')
        i += 1
    return bytes(out)


def read_charmap(path):
    m = {}
    if not path:
        return m
    for line in open(path, encoding='utf-8'):
        line = line.rstrip('\n')
        if not line or line.startswith('#'):
            continue
        m[line[0]] = bytes.fromhex(line[2:].strip())
    return m


def targets(d, rel, locs):
    """string offset -> list of pointer positions that point to it."""
    a = {}
    for loc in locs:
        t, = struct.unpack_from('<I', d, loc)
        if is_string(d, t, rel):
            a.setdefault(t, []).append(loc)
    return a


# internal identifiers (labels, scene/file names): never translated
IDENT_RE = re.compile(r'[$:&~@]?(?=[A-Za-z0-9_.#\-]*[_0-9#])[A-Za-z0-9_.#\-]+|[$:&~@][A-Za-z0-9_]+|[A-Z0-9_]+')


def translatable(s):
    """Player-facing text: has Latin letters and is not an internal identifier."""
    u = s.decode('cp932', 'replace')
    return re.search(r'[A-Za-z]{2}', u) and not IDENT_RE.fullmatch(u)


def extract(path, out_path):
    d, sub, rel, locs = load(path)
    a = targets(d, rel, locs)
    groups = {}   # text -> offsets
    for t in sorted(a):
        s = d[t:d.index(b'\0', t)]
        if translatable(s):
            groups.setdefault(s, []).append(t)
    with open(out_path, 'w', encoding='utf-8') as f:
        for s, ts in groups.items():
            ids = ','.join(f'{t:06X}' for t in ts)
            f.write(f'[{ids}]\n{encode(s)}\n{encode(s)}\n\n')
    print(f'{path}: {len(groups)} unique text(s) -> {out_path}')


def read_translation(path):
    blocks = []
    lines = open(path, encoding='utf-8').read().split('\n')
    i = 0
    while i < len(lines):
        m = re.fullmatch(r'\[([0-9A-Fa-f]{6}(?:,[0-9A-Fa-f]{6})*)\]', lines[i])
        if m:
            blocks.append(([int(x, 16) for x in m.group(1).split(',')], lines[i + 1], lines[i + 2]))
            i += 3
        else:
            i += 1
    return blocks


def insert(path, tr_path, out_path, charmap):
    d, sub, rel, locs = load(path)
    a = targets(d, rel, locs)
    out = bytearray(d[:rel])
    while len(out) % 4:
        out.append(0xAA)
    changed, errors = 0, 0
    for ts, orig, new_text in read_translation(tr_path):
        if new_text == orig:
            continue
        try:
            new = decode(new_text, charmap)
        except ValueError as e:
            print(f'[{ts[0]:06X}] {e}')
            errors += 1
            continue
        pos = len(out)
        out += new + b'\0'
        for t in ts:
            if t not in a:
                print(f'[{t:06X}] is not a string of this file')
                errors += 1
                continue
            if encode(d[t:d.index(b'\0', t)]) != orig:
                print(f'[{t:06X}] original text does not match')
                errors += 1
                continue
            for loc in a[t]:
                struct.pack_into('<I', out, loc, pos)
            changed += 1
    if errors:
        sys.exit(f'{tr_path}: {errors} error(s), file NOT written')
    while len(out) % 4:
        out.append(0xAA)
    new_rel = len(out)
    out += d[rel:]
    struct.pack_into('<I', out, 8, new_rel)
    while len(out) % 16:
        out.append(0xAA)
    open(out_path, 'wb').write(out)
    print(f'{path}: {changed} string(s) replaced, {len(d)} -> {len(out)} bytes')


def main():
    args = sys.argv[1:]
    charmap = None
    if len(args) > 1 and args[1] == '-m':
        charmap = args[2]
        args = args[:1] + args[3:]
    if args[:1] == ['extract'] and len(args) == 3:
        extract(args[1], args[2])
    elif args[:1] == ['insert'] and len(args) == 4:
        insert(args[1], args[2], args[3], read_charmap(charmap))
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main()
