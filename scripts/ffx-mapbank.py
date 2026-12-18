"""FFX map texture banks (disc folder 0x13: even file = texture bank, odd = geometry, see
ffxmap.py). A bank is "MAP1" with a chain of entries from offset 0xc0: a 0x80-byte header
(+0 type, +4 data size + 0x40, +0x40 count, +0x44 DBP, +0x48 DBW, +0x4c PSM, +0x50 width,
+0x54 height) followed by the data. Type 2 = an image the game uploads to VRAM at load (4-bit
images as CT32 blits of the same bytes), type 3 = palettes, type 0 = end.

usage: tools/texenv/Scripts/python.exe scripts/ffx-mapbank.py catalog <eeram dump> <iso> <out json>
"""
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from ffx_files import FileTable, decompress, is_compressed  # noqa: E402

MAP_FOLDER = 0x13


def bank_entries(data):
    """[(type, dbp, dbw, psm, width, height, data offset, data size)] or None if not a bank."""
    if len(data) < 0x140 or data[:4] != b'MAP1':
        return None
    out = []
    e = 0xc0
    while e + 0x80 <= len(data):
        typ, size = struct.unpack_from('<II', data, e)
        if typ == 0 or size < 0x40 or e + 0x80 + size - 0x40 > len(data):
            break
        cnt, dbp, dbw, psm, w, h = struct.unpack_from('<IIIIII', data, e + 0x40)
        out.append((typ, dbp, dbw, psm, w, h, e + 0x80, size - 0x40))
        e += 0x80 + size - 0x40
    return out if out and out[0][0] in (2, 3) else None


def catalog(ram_path, iso_path, out_path):
    sys.path.insert(0, str(Path(__file__).parent))
    from ffxmap import load_batches
    ram = open(ram_path, 'rb').read()
    ft = FileTable(ram, iso_path)
    start = ft.folder_start(MAP_FOLDER)
    starts = sorted(ft.folder_start(f) for f in range(0x40) if ft.folder_start(f) is not None)
    end = min([s for s in starts if s > start] + [start + 1024])
    rows = []
    for idx in range(end - start):
        raw = ft.read(start + idx)
        if not raw:
            continue
        try:
            data = decompress(raw) if is_compressed(raw) else raw
        except Exception as ex:  # noqa: BLE001
            rows.append(dict(index=idx, kind='error', error=str(ex)))
            continue
        entries = bank_entries(data)
        if entries:
            rows.append(dict(index=idx, kind='bank', size=len(data), images=sum(1 for x in entries if x[0] == 2),
                             palettes=sum(1 for x in entries if x[0] == 3)))
            continue
        kind = 'other'
        batches = 0
        if data[:4] == b'MAP1':
            try:
                batches = len(load_batches(data))
                kind = 'geometry' if batches else 'map1'
            except Exception:  # noqa: BLE001
                kind = 'map1'
        rows.append(dict(index=idx, kind=kind, size=len(data), batches=batches))
    json.dump(rows, open(out_path, 'w'), indent=0)
    from collections import Counter
    print(Counter(r['kind'] for r in rows))
    pairs = sum(1 for r in rows if r['kind'] == 'bank' and any(q['index'] == r['index'] + 1 and q['kind'] == 'geometry' for q in rows))
    print('bank+geometry pairs (bank index, geometry index + 1):', pairs)


REG_PRIM, REG_TEX0_1, REG_CLAMP_1, REG_TEX1_1 = 0x00, 0x06, 0x08, 0x14
REG_BITBLTBUF, REG_TRXPOS, REG_TRXREG, REG_TRXDIR = 0x50, 0x51, 0x52, 0x53
PSMCT32, PSMT4 = 0x00, 0x14
PER_FRAME_CLUT = 0x2e00
INDEXED = (0x13, 0x14, 0x1b, 0x24, 0x2c)


def gif_ad(regs):
    """PACKED GIF packet of A+D register writes [(addr, value)]."""
    tag = len(regs) | (1 << 15) | (0 << 58) | (1 << 60)
    out = struct.pack('<QQ', tag, 0xE)
    for addr, val in regs:
        out += struct.pack('<QQ', val & 0xFFFFFFFFFFFFFFFF, addr)
    return out


def gif_upload(dbp, dbw, psm, w, h, data):
    """Host-to-local image transfer: registers, then an IMAGE GIF packet with the data."""
    bitbltbuf = (dbp << 32) | (dbw << 48) | (psm << 56)
    out = gif_ad([(REG_BITBLTBUF, bitbltbuf), (REG_TRXPOS, 0), (REG_TRXREG, w | (h << 32)), (REG_TRXDIR, 0)])
    data = data + b'\0' * (-len(data) % 16)
    qwords = len(data) // 16
    pos = 0
    while qwords:
        n = min(qwords, 0x7FFF)
        out += struct.pack('<QQ', n | (1 << 15) | (2 << 58), 0) + data[pos:pos + n * 16]
        pos += n * 16
        qwords -= n
    return out


def texture_states(geometry):
    """Distinct (CLUT-load TEX0, texture TEX0, CLAMP) the map's batches draw with, GS state carried
    over from batch to batch as the hardware does."""
    sys.path.insert(0, str(Path(__file__).parent))
    from ffxmap import load_batches
    load = tex0 = None
    clamp = 0
    seen = []
    for b in load_batches(geometry):
        h = b['header']
        for q in range(3, 8):
            reg = int(h[q, 2])
            val = int(h[q, 1]) << 32 | int(h[q, 0])
            if reg in (6, 7):
                if (val >> 61) & 7:
                    load = val
                tex0 = val
            elif reg in (8, 9):
                clamp = val
        if tex0 is not None:
            st = (load, tex0, clamp)
            if st not in seen:
                seen.append(st)
    return seen


def job_for_map(bank, geometry, map_index):
    """Records replaying one map's texture bank and identifying each texture its geometry uses."""
    rec = []

    def put(kind, payload):
        rec.append(struct.pack('<II', kind, len(payload)) + payload)

    put(3, struct.pack('<I', map_index))
    pal_base, pal_count = None, 0
    for typ, dbp, dbw, psm, w, h, off, size in bank_entries(bank):
        if typ == 2:
            data = bank[off:off + size]
            if psm == PSMT4:
                put(1, gif_upload(dbp, max(dbw // 2, 1), PSMCT32, w // 2, h // 4, data))
            else:
                put(1, gif_upload(dbp, dbw, psm, w, h, data))
        elif typ == 3:
            e = off - 0x80
            pal_base = 0x2080 + struct.unpack_from('<I', bank, e + 0x24)[0]
            start = e + 0x40
            pal_count = (size + 0x40) // 0x400
            for k in range(pal_count):
                put(1, gif_upload(pal_base + 8 * k, 1, PSMCT32, 16, 16, bank[start + k * 0x400:start + (k + 1) * 0x400]))
            # The game also copies palettes 16.. to 0x2e00 + 4j every frame (the palettes it can
            # animate); maps draw with those addresses too.
            for k in range(16, pal_count):
                put(1, gif_upload(PER_FRAME_CLUT + 4 * (k - 16), 1, PSMCT32, 16, 16,
                                  bank[start + k * 0x400:start + (k + 1) * 0x400]))
    skipped = 0
    states = texture_states(geometry)
    for load, tex0, clamp in states:
        psm = (tex0 >> 20) & 0x3F
        if psm in INDEXED:
            cbp = ((load if load is not None else tex0) >> 37) & 0x3FFF
            in_bank = pal_base is not None and pal_base <= cbp < pal_base + 8 * pal_count
            in_frame = PER_FRAME_CLUT <= cbp < PER_FRAME_CLUT + 4 * max(pal_count - 16, 0)
            if not (in_bank or in_frame):
                skipped += 1   # palettes not in the bank
                continue
        regs = [(REG_PRIM, 0), (REG_TEX1_1, 0), (REG_CLAMP_1, clamp)]
        if load is not None and load != tex0:
            regs.append((REG_TEX0_1, load | (1 << 61)))
        regs.append((REG_TEX0_1, tex0 if load is not None and load != tex0 else tex0 | (1 << 61)))
        put(1, gif_ad(regs))
        put(2, b'')
    return b''.join(rec), len(states), skipped


def make_job(ram_path, iso_path, catalog_path, out_path, only=None):
    ram = open(ram_path, 'rb').read()
    ft = FileTable(ram, iso_path)
    start = ft.folder_start(MAP_FOLDER)
    rows = {r['index']: r for r in json.load(open(catalog_path))}

    def load(idx):
        raw = ft.read(start + idx)
        return decompress(raw) if is_compressed(raw) else raw

    total = skipped = maps = 0
    with open(out_path, 'wb') as f:
        for idx, r in sorted(rows.items()):
            if r['kind'] != 'bank' or rows.get(idx + 1, {}).get('kind') != 'geometry':
                continue
            if only is not None and idx not in only:
                continue
            data, n, s = job_for_map(load(idx), load(idx + 1), idx)
            f.write(data)
            total += n
            skipped += s
            maps += 1
    print('maps %d, texture states %d, skipped (animated palettes) %d -> %s' % (maps, total, skipped, out_path))


if __name__ == '__main__':
    if sys.argv[1] == 'catalog':
        catalog(sys.argv[2], sys.argv[3], sys.argv[4])
    elif sys.argv[1] == 'job':
        only = set(int(x, 0) for x in sys.argv[6].split(',')) if len(sys.argv) > 6 else None
        make_job(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5], only)
