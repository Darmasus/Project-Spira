"""VIF code stream walker (PS2 VIF1 packets as stored in FFX map files and model data).

    from vifwalk import walk
    for op in walk(data, start, end): ...   # op = dict(pos, cmd, name, num, imm, data=bytes)
"""
import struct

NAMES = {0x00: 'NOP', 0x01: 'STCYCL', 0x02: 'OFFSET', 0x03: 'BASE', 0x04: 'ITOP', 0x05: 'STMOD',
         0x06: 'MSKPATH3', 0x07: 'MARK', 0x10: 'FLUSHE', 0x11: 'FLUSH', 0x13: 'FLUSHA', 0x14: 'MSCAL',
         0x15: 'MSCALF', 0x17: 'MSCNT', 0x20: 'STMASK', 0x30: 'STROW', 0x31: 'STCOL', 0x4A: 'MPG',
         0x50: 'DIRECT', 0x51: 'DIRECTHL'}
UNPACK_FORMATS = {0x0: 'S-32', 0x1: 'S-16', 0x2: 'S-8', 0x4: 'V2-32', 0x5: 'V2-16', 0x6: 'V2-8',
                  0x8: 'V3-32', 0x9: 'V3-16', 0xA: 'V3-8', 0xC: 'V4-32', 0xD: 'V4-16', 0xE: 'V4-8', 0xF: 'V4-5'}


def walk(data, start, end, stop_on_unknown=True):
    pos = start
    cl = wl = 1
    while pos + 4 <= end:
        code = struct.unpack_from('<I', data, pos)[0]
        cmd = (code >> 24) & 0x7F
        num = (code >> 16) & 0xFF
        imm = code & 0xFFFF
        op = dict(pos=pos, code=code, cmd=cmd, num=num, imm=imm, irq=bool(code >> 31))
        pos += 4
        if cmd >= 0x60:
            fmt = cmd & 0xF
            vn, vl = (cmd >> 2) & 3, cmd & 3
            n = num or 256
            # Elements actually read from the stream (write-cycle filling skips some).
            if wl <= cl:
                elems = n
            else:
                elems = cl * (n // wl) + min(n % wl, cl)
            bits = 16 if fmt == 0xF else (32 >> vl) * (vn + 1)
            size = (elems * bits + 31) // 32 * 4
            op.update(name='UNPACK', fmt=UNPACK_FORMATS.get(fmt, '?%x' % fmt), mask=bool(cmd & 0x10),
                      usn=bool(imm & 0x4000), tops=bool(imm & 0x8000), addr=imm & 0x3FF, elems=elems,
                      data=data[pos:pos + size])
            pos += size
        elif cmd in NAMES:
            op['name'] = NAMES[cmd]
            if cmd == 0x01:
                cl, wl = imm & 0xFF, (imm >> 8) & 0xFF
            elif cmd == 0x20:
                op['data'] = data[pos:pos + 4]
                pos += 4
            elif cmd in (0x30, 0x31):
                op['data'] = data[pos:pos + 16]
                pos += 16
            elif cmd == 0x4A:
                size = (num or 256) * 8
                op['data'] = data[pos:pos + size]
                pos += size
            elif cmd in (0x50, 0x51):
                size = (imm or 65536) * 16
                op['data'] = data[pos:pos + size]
                pos += size
        else:
            op['name'] = '?%02x' % cmd
            yield op
            if stop_on_unknown:
                return
            continue
        yield op
