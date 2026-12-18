"""FFX (SLUS_203.12) disc file access: the game's file table and LZ decompression.

The game keeps a table of 32-bit file entries (low 22 bits = disc sector, bit 22 =
size comes from a separate 24-bit table, bit 23 = no file, top byte = padding/8)
and a folder table of 16-bit first-entry indices; files are addressed as
(folder, index). Both tables are loaded from disc at boot, so they are read
from an EE RAM dump taken after boot (any scripts/stackdump/eeramdump.exe or
PS2X_DUMP_ON_MISSING dump).

Compressed files are decoded as FUN_00162fa0 dispatches them: type byte 1 by
FUN_002533f0, type 2 by FUN_002535c0 (same codes, wider back-reference offset)."""
import struct

FILE_TABLE_PTR = 0x772180
FOLDER_TABLE_PTR = 0x772184
SIZE_TABLE_PTR = 0x579D68


class FileTable:
    def __init__(self, ram, iso_path):
        self.ram = ram
        self.iso = open(iso_path, "rb")
        self.files = self._word(FILE_TABLE_PTR)
        self.folders = self._word(FOLDER_TABLE_PTR)
        self.sizes = self._word(SIZE_TABLE_PTR)

    @classmethod
    def from_iso(cls, iso_path):
        """The file table read straight from the disc (as scripts/install-data.py does: entries
        at sector 280 followed by the folder table, 24-bit sizes at sector 2932), laid out in a
        small stand-in RAM image so the rest of this class works unchanged. No RAM dump needed."""
        entries, folders = 32768, 1056
        with open(iso_path, "rb") as iso:
            iso.seek(280 * 0x800)
            table = iso.read(4 * entries + 2 * folders)
            iso.seek(2932 * 0x800)
            sizes = iso.read(3 * entries)
        ram = bytearray(0x10 + len(table) + len(sizes) + 0x10)
        files_at, sizes_at = 0x10, 0x10 + len(table)
        ram[files_at:files_at + len(table)] = table
        ram[sizes_at:sizes_at + len(sizes)] = sizes
        self = cls.__new__(cls)
        self.ram = ram
        self.iso = open(iso_path, "rb")
        self.files, self.folders, self.sizes = files_at, files_at + 4 * entries, sizes_at
        return self

    def _word(self, address):
        return struct.unpack_from("<I", self.ram, address & 0x1FFFFFF)[0]

    def folder_start(self, folder):
        start = struct.unpack_from("<h", self.ram, (self.folders & 0x1FFFFFF) + 2 * folder)[0]
        return None if start < 0 else start

    def entry(self, number):
        return self._word(self.files + 4 * number)

    def size(self, number):
        entry = self.entry(number)
        if entry & 0x800000:
            return None
        if entry & 0x400000:
            a = (self.sizes & 0x1FFFFFF) + 3 * number
            return (self.ram[a] | self.ram[a + 1] << 8 | self.ram[a + 2] << 16) * 8
        return ((self.entry(number + 1) & 0x3FFFFF) - (entry & 0x3FFFFF)) * 0x800 - (entry >> 24) * 8

    def read(self, number):
        size = self.size(number)
        if size is None:
            return None
        self.iso.seek((self.entry(number) & 0x3FFFFF) * 0x800)
        return self.iso.read(size)


def is_compressed(data):
    return len(data) >= 5 and data[0] in (1, 2)


def decompress(data):
    """LZ: byte 0 = type (1 or 2), bytes 1-3 = decoded size, byte 4 unused, then codes.
    Back-references: type 1 = 4-bit length + 11-bit offset, type 2 = 3-bit + 12-bit."""
    if not is_compressed(data):
        raise ValueError("not a compressed file")
    wide = data[0] == 2
    size = data[1] | data[2] << 8 | data[3] << 16
    out = bytearray()
    p = 5
    while True:
        c = data[p]
        p += 1
        if c & 0x80:
            if wide:
                length = ((c >> 4) & 7) + 3
                offset = ((c & 0xF) << 8 | data[p]) + 1
            else:
                length = ((c >> 3) & 0xF) + 3
                offset = ((c & 7) << 8 | data[p]) + 1
            p += 1
            for _ in range(length):
                out.append(out[-offset] if offset <= len(out) else 0)
        elif c == 0:
            break
        elif c < 0x7E:
            out += data[p:p + c]
            p += c
        elif c == 0x7E:
            count, value = data[p] + 4, data[p + 1]
            p += 2
            out += bytes([value]) * count
        else:
            count, value = data[p] | data[p + 1] << 8, data[p + 2]
            p += 3
            out += bytes([value]) * count
    if len(out) != size:
        raise ValueError(f"decoded {len(out)} bytes, header says {size}")
    return bytes(out)
