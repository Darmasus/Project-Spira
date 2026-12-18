"""Final Fantasy X (USA, SLUS-203.12) save editor: copies one memory card save into a NEW slot
with every item at 99 and/or every party member's sphere level (S.Lv) at 99.

    python scripts/ffx_save_edit.py <card dir> <source slot> <new slot> [--items N] [--slv N] [--dry-run]

Slots are numbered like the folders (BASLUS-20312FF0906<NN>, 00 = the game's save 01). It never
writes over a save: the new slot must not exist. Without --items or --slv it only copies.

Format (from the game's own code, recomp/decomp/main.c):
  - file = 0x40-byte header + 0x64B8-byte copy of the game state block at EE 0x003162E0
    (FUN_0023a7f8 writes it, FUN_0023a720 copies it back on load).
  - header: +0x00 save counter, +0x04 slot, +0x1A checksum; the checksum is also the last u32
    of the block (file 0x64F4), which is zero while it is worked out.
  - checksum (FUN_0024e798): CRC-16, polynomial 0x1021, start 0xFFFF, result inverted, over the
    block; its table loop stops at 0xFE, so entry 0xFF is 0.
  - inventory: 0x70 slots, item ids u16 at EE 0x0031A1AC (0x00FF = empty), counts u8 at
    0x0031A3AC, 99 at most. Ids 0x2000-0x206F, the range of the game's debug "all items"
    routine FUN_001bbff8, which this follows: slot i = item 0x2000+i, count 99.
  - characters: 0x94-byte records at EE 0x0031B8AC (FUN_001bd950), 0 Tidus .. 6 Rikku;
    +0x3B = S.Lv still to spend (99 at most, FUN_001bd798), +0x3C = S.Lv spent.
"""
import argparse
import os
import shutil
import struct
import sys

BLOCK_EE = 0x003162E0
BLOCK_SIZE = 0x64B8
HEADER = 0x40
FILE_SIZE = HEADER + BLOCK_SIZE
ITEM_IDS_EE = 0x0031A1AC
ITEM_COUNTS_EE = 0x0031A3AC
ITEM_SLOTS = 0x70
CHAR_EE = 0x0031B8AC
CHAR_SIZE = 0x94
PARTY = ('Tidus', 'Yuna', 'Auron', 'Kimahri', 'Wakka', 'Lulu', 'Rikku')
SLV_OFFSET = 0x3B
PREFIX = 'BASLUS-20312FF0906'


def file_offset(ee):
    return HEADER + ee - BLOCK_EE


def _table():
    t = [0] * 256
    for i in range(0xFF):  # as the game: entry 0xFF stays 0
        c = i << 8
        for _ in range(8):
            c = ((c << 1) ^ 0x1021) if c & 0x8000 else (c << 1)
        t[i] = c & 0xFFFF
    return t


_T = _table()


def checksum(save):
    block = bytearray(save[HEADER:FILE_SIZE])
    block[BLOCK_SIZE - 4:] = b'\0\0\0\0'
    c = 0xFFFF
    for b in block:
        c = (_T[b ^ (c >> 8)] ^ (c << 8)) & 0xFFFF
    return ~c & 0xFFFF


def stored_checksums(save):
    return struct.unpack_from('<H', save, 0x1A)[0], struct.unpack_from('<I', save, FILE_SIZE - 4)[0]


def slot_dir(card, slot):
    return os.path.join(card, '%s%02d' % (PREFIX, slot))


def read_save(card, slot):
    d = slot_dir(card, slot)
    with open(os.path.join(d, os.path.basename(d)), 'rb') as f:
        return bytearray(f.read())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('card')
    ap.add_argument('src', type=int)
    ap.add_argument('dst', type=int)
    ap.add_argument('--items', type=int, help='count for every item (1-99)')
    ap.add_argument('--slv', type=int, help='S.Lv to spend for each party member (0-99)')
    ap.add_argument('--dry-run', action='store_true')
    a = ap.parse_args()
    if not (0 <= a.src <= 98 and 0 <= a.dst <= 98):
        sys.exit('slots are 0-98')
    if a.items is not None and not 1 <= a.items <= 99:
        sys.exit('--items must be 1-99 (the game caps counts at 99)')
    if a.slv is not None and not 0 <= a.slv <= 99:
        sys.exit('--slv must be 0-99 (the game caps it at 99)')

    src_dir, dst_dir = slot_dir(a.card, a.src), slot_dir(a.card, a.dst)
    if os.path.exists(dst_dir):
        sys.exit('%s already exists; this tool never writes over a save' % dst_dir)
    save = read_save(a.card, a.src)
    if len(save) != FILE_SIZE:
        sys.exit('unexpected save size %d' % len(save))
    head, tail = stored_checksums(save)
    if not head == tail == checksum(save):
        sys.exit('source checksum does not match (%04x %08x vs %04x); not touching it' % (head, tail, checksum(save)))

    # Header: slot number, and a save counter above every save on the card (it marks the newest).
    counters = []
    for name in os.listdir(a.card):
        p = os.path.join(a.card, name, name)
        if name.startswith(PREFIX) and os.path.isfile(p):
            with open(p, 'rb') as f:
                counters.append(struct.unpack('<I', f.read(4))[0])
    struct.pack_into('<I', save, 0, min(max(counters) + 1, 0x80000000))
    save[4] = a.dst

    if a.items is not None:
        for i in range(ITEM_SLOTS):
            struct.pack_into('<H', save, file_offset(ITEM_IDS_EE) + 2 * i, 0x2000 + i)
            save[file_offset(ITEM_COUNTS_EE) + i] = a.items
    if a.slv is not None:
        for i in range(len(PARTY)):
            save[file_offset(CHAR_EE) + i * CHAR_SIZE + SLV_OFFSET] = a.slv

    crc = checksum(save)
    struct.pack_into('<H', save, 0x1A, crc)
    struct.pack_into('<I', save, FILE_SIZE - 4, crc)

    # icon.sys: the title shows the slot as "[NN]" (1-based, full-width digits) and names the icon file.
    with open(os.path.join(src_dir, 'icon.sys'), 'rb') as f:
        icon_sys = bytearray(f.read())
    src_ico, dst_ico = ('010906%02d.ico' % a.src).encode(), ('010906%02d.ico' % a.dst).encode()
    icon_sys = bytearray(bytes(icon_sys).replace(src_ico, dst_ico))

    def fullwidth(n):
        return b''.join(struct.pack('>H', 0x824F + int(c)) for c in '%02d' % n)

    old_tag = b'\x81\x6d' + fullwidth(a.src + 1) + b'\x81\x6e'
    title_at = icon_sys.find(old_tag, 0xC0, 0x104)
    if title_at >= 0:
        icon_sys[title_at:title_at + len(old_tag)] = b'\x81\x6d' + fullwidth(a.dst + 1) + b'\x81\x6e'

    rec = file_offset(CHAR_EE)
    for i, name in enumerate(PARTY):
        r = rec + i * CHAR_SIZE
        print('%-8s S.Lv to spend %2d (spent %d)' % (name, save[r + SLV_OFFSET], save[r + SLV_OFFSET + 1]))
    ids = struct.unpack_from('<%dH' % ITEM_SLOTS, save, file_offset(ITEM_IDS_EE))
    counts = save[file_offset(ITEM_COUNTS_EE):file_offset(ITEM_COUNTS_EE) + ITEM_SLOTS]
    held = [(i, c) for i, c in zip(ids, counts) if i != 0xFF and c]
    print('items: %d kinds, counts %s; checksum %04x; title tag %s' % (
        len(held), sorted(set(c for _, c in held)), crc, 'updated' if title_at >= 0 else 'not found (left as is)'))
    if a.dry_run:
        print('dry run: nothing written')
        return

    os.makedirs(dst_dir)
    with open(os.path.join(dst_dir, os.path.basename(dst_dir)), 'wb') as f:
        f.write(save)
    with open(os.path.join(dst_dir, 'icon.sys'), 'wb') as f:
        f.write(icon_sys)
    shutil.copyfile(os.path.join(src_dir, src_ico.decode()), os.path.join(dst_dir, dst_ico.decode()))
    check = read_save(a.card, a.dst)
    assert stored_checksums(check) == (crc, crc) and checksum(check) == crc
    print('wrote', dst_dir)


if __name__ == '__main__':
    main()
