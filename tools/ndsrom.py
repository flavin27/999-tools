#!/usr/bin/env python3
"""List, extract and replace files inside a Nintendo DS ROM (.nds).

    python3 tools/ndsrom.py list    <rom.nds> [prefix ...]
    python3 tools/ndsrom.py extract <rom.nds> <out_dir> [prefix ...]
    python3 tools/ndsrom.py patch   <rom.nds> <out.nds> <dir[:rom_dir/]> [...]

list / extract
    Files are addressed by their path in the ROM file system (e.g. scr/a01.fsb,
    etc/item.dat). With prefixes, only paths starting with one of them are
    listed/extracted (e.g. "scr/ etc/"). extract writes <out_dir>/<path>.

patch
    Writes a NEW ROM (the original is never modified). Every file in each
    <dir> replaces the file with the same name in the ROM. A bare name must be
    unique in the ROM; use dir:rom_dir/ to target one ROM folder (e.g.
    build/etc:etc/ replaces etc/file.dat and not the other file.dat files).
    A file that fits in its old space is rewritten in place; a bigger one is
    appended after the used area (aligned to 0x200). The FAT, the used ROM size
    (header 0x80) and the header CRC (0x15E) are updated.
"""
import os
import struct
import sys


def crc16(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def read_fnt(rom, fnt_off):
    """File Name Table -> {path: file_id}"""
    names = {}

    def walk(dir_id, prefix):
        base = fnt_off + (dir_id & 0xFFF) * 8
        sub_off, first_id = struct.unpack_from('<IH', rom, base)
        p = fnt_off + sub_off
        fid = first_id
        while True:
            t = rom[p]
            p += 1
            if t == 0:
                break
            n = t & 0x7F
            name = rom[p:p + n].decode('cp932', 'replace')
            p += n
            if t & 0x80:
                sub_id, = struct.unpack_from('<H', rom, p)
                p += 2
                walk(sub_id, prefix + name + '/')
            else:
                names[prefix + name] = fid
                fid += 1

    walk(0xF000, '')
    return names


class Rom:
    def __init__(self, path):
        self.data = bytearray(open(path, 'rb').read())
        self.fnt, _, self.fat, _ = struct.unpack_from('<4I', self.data, 0x40)
        self.names = read_fnt(self.data, self.fnt)

    def span(self, path):
        return struct.unpack_from('<II', self.data, self.fat + self.names[path] * 8)

    def read(self, path):
        a, b = self.span(path)
        return bytes(self.data[a:b])


def select(names, prefixes):
    return sorted(p for p in names if not prefixes or any(p.startswith(x) for x in prefixes))


def cmd_list(rom_path, prefixes):
    rom = Rom(rom_path)
    for p in select(rom.names, prefixes):
        a, b = rom.span(p)
        print(f'{b - a:10d}  {p}')


def cmd_extract(rom_path, out_dir, prefixes):
    rom = Rom(rom_path)
    paths = select(rom.names, prefixes)
    for p in paths:
        dst = os.path.join(out_dir, p)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        open(dst, 'wb').write(rom.read(p))
    print(f'{len(paths)} file(s) extracted to {out_dir}')


def cmd_patch(src, dst, dirs):
    if os.path.abspath(src) == os.path.abspath(dst):
        sys.exit('the output must be a different file from the original ROM')
    r = Rom(src)
    rom, names, fat_off = r.data, r.names, r.fat
    used, = struct.unpack_from('<I', rom, 0x80)
    by_base = {}
    for path, fid in names.items():
        by_base.setdefault(os.path.basename(path), []).append((path, fid))

    end = (used + 0x1FF) & ~0x1FF
    replaced = in_place = moved = 0
    files = []
    for d in dirs:
        d, _, target = d.partition(':')
        files += [(d, f, target) for f in sorted(os.listdir(d)) if os.path.isfile(os.path.join(d, f))]
    for folder, name, target in files:
        match = by_base.get(name)
        if target:
            match = [(target + name, names[target + name])] if target + name in names else None
        if not match:
            sys.exit(f'{name}: not found in the ROM')
        if len(match) > 1:
            sys.exit(f'{name}: ambiguous name in the ROM: {[p for p, _ in match]} (use dir:rom_dir/)')
        _, fid = match[0]
        new = open(os.path.join(folder, name), 'rb').read()
        start, old_end = struct.unpack_from('<II', rom, fat_off + fid * 8)
        if rom[start:old_end] == new:
            continue
        if len(new) <= old_end - start:
            rom[start:start + len(new)] = new
            rom[start + len(new):old_end] = b'\xff' * (old_end - start - len(new))
            in_place += 1
        else:
            start = end
            if start + len(new) > len(rom):
                rom.extend(b'\xff' * (start + len(new) - len(rom)))
            rom[start:start + len(new)] = new
            end = (start + len(new) + 0x1FF) & ~0x1FF
            moved += 1
        struct.pack_into('<II', rom, fat_off + fid * 8, start, start + len(new))
        replaced += 1

    new_used = max(used, end) if moved else used
    struct.pack_into('<I', rom, 0x80, new_used)
    struct.pack_into('<H', rom, 0x15E, crc16(rom[:0x15E]))
    open(dst, 'wb').write(rom)
    print(f'{replaced} file(s) replaced: {in_place} in place, {moved} appended')
    print(f'used area: {used / 2**20:.2f} MB -> {new_used / 2**20:.2f} MB '
          f'(ROM size {len(rom) / 2**20:.0f} MB)')


def main():
    a = sys.argv[1:]
    if len(a) >= 2 and a[0] == 'list':
        cmd_list(a[1], a[2:])
    elif len(a) >= 3 and a[0] == 'extract':
        cmd_extract(a[1], a[2], a[3:])
    elif len(a) >= 4 and a[0] == 'patch':
        cmd_patch(a[1], a[2], a[3:])
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main()
