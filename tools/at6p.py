#!/usr/bin/env python3
"""AT6P compression used by 999 for images (reversed from routine 0x0200B108 in arm9).

    python3 tools/at6p.py d <file.at6p> <out.bin>     decompress
    python3 tools/at6p.py c <in.bin> <out.at6p>       compress

Header (0x14 bytes): "AT6P", u8 ?, u16 file size, zeros,
u24 decompressed size at 0x10 (+ one 0 byte). Data at 0x14:
  byte 0  = first output byte; byte 1 is ignored
  then a bit stream of little-endian u16 words, read from the least
  significant bit. For each following byte, with "last" = last byte written
  and "prev" = the one before it:
  1                 repeat last
  0 1 x             x=0: write prev (prev/last swap);  x=1: code 2
  0 0 1 xx          code 3 + xx            (2 bits)
  0 0 0 1 xxx       code 7 + xxx           (3 bits)
  ...               up to 0000000 1 + 7 bits   (codes 127..254)
  00000000 1 + 8 bits: code 255 + byte
  code k (>= 2) is a delta added to last: k even -> +k/2, k odd -> -(k-1)/2
"""
import struct
import sys


class BitReader:
    def __init__(self, data, pos):
        self.d, self.p, self.buf, self.n = data, pos, 0, 0

    def get(self, k):
        while self.n < k:
            w = self.d[self.p] if self.p < len(self.d) else 0
            if self.p + 1 < len(self.d):
                w |= self.d[self.p + 1] << 8
            self.p += 2
            self.buf |= w << self.n
            self.n += 16
        v = self.buf & ((1 << k) - 1)
        self.buf >>= k
        self.n -= k
        return v


def decompress(data):
    if data[:4] != b'AT6P':
        raise ValueError('not an AT6P file')
    size = data[0x10] | data[0x11] << 8 | data[0x12] << 16
    src = data[0x14:]
    out = bytearray([src[0]])
    last = prev = src[0]
    b = BitReader(src, 2)
    while len(out) < size:
        if b.get(1):
            out.append(last)
            continue
        # zero prefix: 0 1 -> level 1 ... 00000000 1 -> level 8
        level = 1
        while not b.get(1):
            level += 1
            if level > 8:
                raise ValueError(f'invalid code at output position {len(out)}')
        if level == 1:
            k = 1 + b.get(1)
        else:
            k = (1 << level) - 1 + b.get(level)
        if k == 1:
            out.append(prev)
            prev, last = last, prev
            continue
        delta = k >> 1 if k % 2 == 0 else -((k - 1) >> 1)
        v = (last + delta) & 0xFF
        out.append(v)
        prev, last = last, v
    return bytes(out)


class BitWriter:
    def __init__(self):
        self.words, self.buf, self.n = bytearray(), 0, 0

    def put(self, v, k):
        self.buf |= v << self.n
        self.n += k
        while self.n >= 16:
            self.words += struct.pack('<H', self.buf & 0xFFFF)
            self.buf >>= 16
            self.n -= 16

    def finish(self):
        if self.n:
            self.words += struct.pack('<H', self.buf & 0xFFFF)
            self.buf, self.n = 0, 0
        return bytes(self.words)


def _code(w, k):
    if k <= 2:
        w.put(0b10, 2)
        w.put(k - 1, 1)
        return
    level = 2
    while k > (1 << (level + 1)) - 2:
        level += 1
    w.put(1 << level, level + 1)
    w.put(k - ((1 << level) - 1), level)


def compress(data, b4=0):
    """b4: unknown header byte at 0x04, copied from the original file."""
    out = bytearray(b'AT6P') + bytes(16)
    w = BitWriter()
    last = prev = data[0]
    for v in data[1:]:
        if v == last:
            w.put(1, 1)
            continue
        if v == prev:
            _code(w, 1)
            prev, last = last, prev
            continue
        d = (v - last) & 0xFF
        if d >= 0x80:
            d -= 0x100
        k = 2 * d if d > 0 else 1 - 2 * d
        _code(w, k)
        prev, last = last, v
    out += bytes([data[0], 0]) + w.finish()
    out[4] = b4
    struct.pack_into('<H', out, 5, len(out) & 0xFFFF)
    n = len(data)
    out[0x10:0x13] = bytes([n & 0xFF, n >> 8 & 0xFF, n >> 16 & 0xFF])
    return bytes(out)


if __name__ == '__main__':
    if len(sys.argv) != 4 or sys.argv[1] not in ('c', 'd'):
        sys.exit(__doc__)
    src = open(sys.argv[2], 'rb').read()
    if sys.argv[1] == 'd':
        res = decompress(src)
    else:
        res = compress(src)
    open(sys.argv[3], 'wb').write(res)
