"""Turns the FFX (SLUS_203.12) disc image into installed game data.

    install-data.py <iso> <data dir> [--verify]

Writes:
  <data>/boot/      the files of the disc's ISO9660 file system (game executable,
                    SYSTEM.CNF, IOP modules)
  <data>/files/NNN/ the game's own files, as FFX's file table defines them
                    (folder NNN, file index within the folder); files that lie inside
                    a larger file stay part of it
  <data>/raw/       disc areas outside any file (non-zero ones only)
  <data>/disc.map   one line per disc range: "<first sector> <sectors> <path>|ZERO",
                    sorted, covering the whole disc; the runtime serves disc reads
                    from it, so the game runs from installed files, not the image.

FFX's file table: 32768 32-bit entries at sector 280 (low 22 bits = sector, bit 22 =
size in the 24-bit size table at sector 2932 (x8 bytes), bit 23 = no file, top byte =
padding / 8), followed by the folder table (16-bit first-entry indices)."""
import hashlib
import os
import struct
import sys
from pathlib import Path

SECTOR = 2048
TABLE_SECTOR = 280
SIZE_TABLE_SECTOR = 2932
ENTRIES = 32768
FOLDERS = 1056  # 0x840 bytes of folder table


def read_iso9660(iso):
    iso.seek(16 * SECTOR)
    pvd = iso.read(SECTOR)
    if pvd[1:6] != b"CD001":
        sys.exit("not an ISO9660 image")
    volume = struct.unpack_from("<I", pvd, 80)[0]
    files = []

    def walk(lba, size, prefix):
        iso.seek(lba * SECTOR)
        data = iso.read((size + SECTOR - 1) // SECTOR * SECTOR)
        pos = 0
        while pos < len(data):
            length = data[pos]
            if length == 0:
                pos = (pos // SECTOR + 1) * SECTOR
                continue
            rec = data[pos:pos + length]
            pos += length
            name = rec[33:33 + rec[32]]
            if name in (b"\x00", b"\x01"):
                continue
            entry_lba = struct.unpack_from("<I", rec, 2)[0]
            entry_size = struct.unpack_from("<I", rec, 10)[0]
            name = name.decode("latin1").split(";")[0]
            if rec[25] & 2:
                walk(entry_lba, entry_size, prefix + name + "/")
            else:
                files.append((entry_lba, entry_size, prefix + name))

    root = pvd[156:190]
    walk(struct.unpack_from("<I", root, 2)[0], struct.unpack_from("<I", root, 10)[0], "")
    return volume, files


def read_file_table(iso):
    iso.seek(TABLE_SECTOR * SECTOR)
    entries = struct.unpack("<%dI" % ENTRIES, iso.read(4 * ENTRIES))
    folders = struct.unpack("<%dh" % FOLDERS, iso.read(2 * FOLDERS))
    iso.seek(SIZE_TABLE_SECTOR * SECTOR)
    sizes = iso.read(3 * ENTRIES)
    files = []
    for i in range(ENTRIES - 1):
        e = entries[i]
        if e & 0x800000:
            continue
        start = e & 0x3FFFFF
        if e & 0x400000:
            size = (sizes[3 * i] | sizes[3 * i + 1] << 8 | sizes[3 * i + 2] << 16) * 8
        else:
            size = ((entries[i + 1] & 0x3FFFFF) - start) * SECTOR - (e >> 24) * 8
        if size <= 0:
            continue
        files.append((start, size, i))
    starts = sorted((s, f) for f, s in enumerate(folders) if s >= 0)
    return files, starts


def folder_of(index, starts):
    folder, first = 0, 0
    for s, f in starts:
        if s <= index:
            folder, first = f, s
        else:
            break
    return folder, index - first


def copy_range(iso, out_path, first_sector, sectors):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    iso.seek(first_sector * SECTOR)
    remaining = sectors * SECTOR
    with open(out_path, "wb") as out:
        while remaining:
            chunk = iso.read(min(remaining, 16 * 1024 * 1024))
            if not chunk:
                break
            out.write(chunk)
            remaining -= len(chunk)


def is_zero(iso, first_sector, sectors):
    iso.seek(first_sector * SECTOR)
    remaining = sectors * SECTOR
    while remaining:
        chunk = iso.read(min(remaining, 16 * 1024 * 1024))
        if chunk.count(0) != len(chunk):
            return False
        remaining -= len(chunk)
    return True


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    iso_path, data = Path(sys.argv[1]), Path(sys.argv[2])
    verify = "--verify" in sys.argv
    iso = open(iso_path, "rb")
    volume, boot_files = read_iso9660(iso)
    table_files, folder_starts = read_file_table(iso)
    print(f"disc: {volume} sectors, {len(boot_files)} boot files, {len(table_files)} game files")

    # Boot files (also mapped below through the game's own table or as raw areas).
    for lba, size, name in boot_files:
        out = data / "boot" / name
        out.parent.mkdir(parents=True, exist_ok=True)
        iso.seek(lba * SECTOR)
        out.write_bytes(iso.read(size))

    # Each file occupies the disc from its first sector up to the next file's (the
    # 24-bit size table holds unpacked sizes, which can run past that). A file whose
    # own size ends earlier leaves the rest of its extent to a gap range.
    spans = sorted((start, size, index) for start, size, index in table_files if start < volume)
    segments = []  # [first, count, index]
    for n, (start, size, index) in enumerate(spans):
        limit = spans[n + 1][0] if n + 1 < len(spans) else volume
        count = min((size + SECTOR - 1) // SECTOR, limit - start)
        segments.append([start, count, index])

    lines = []
    cursor = 0
    written = 0

    def add_gap(first, count):
        nonlocal written
        if count <= 0:
            return
        if is_zero(iso, first, count):
            lines.append(f"{first} {count} ZERO")
            return
        rel = f"raw/{first:07d}.bin"
        copy_range(iso, data / rel, first, count)
        written += count
        lines.append(f"{first} {count} {rel}")

    for n, (first, count, index) in enumerate(segments):
        add_gap(cursor, first - cursor)
        folder, number = folder_of(index, folder_starts)
        rel = f"files/{folder:03d}/{number:05d}.bin"
        copy_range(iso, data / rel, first, count)
        written += count
        lines.append(f"{first} {count} {rel}")
        cursor = first + count
        if n % 500 == 0:
            print(f"  {n}/{len(segments)} files, sector {cursor}/{volume}", flush=True)
    add_gap(cursor, volume - cursor)
    (data / "disc.map").write_text(f"# FFX installed data: {volume} sectors\n" + "\n".join(lines) + "\n")
    print(f"wrote {len(segments)} game files and {written * SECTOR / 1e9:.2f} GB; map has {len(lines)} ranges")

    if verify:
        print("verifying every sector against the image...")
        bad = 0
        for line in lines:
            first, count, rel = line.split(" ", 2)
            first, count = int(first), int(count)
            iso.seek(first * SECTOR)
            expected = hashlib.sha1(iso.read(count * SECTOR)).digest()
            if rel == "ZERO":
                got = hashlib.sha1(bytes(count * SECTOR)).digest()
            else:
                got = hashlib.sha1((data / rel).read_bytes()).digest()
            if got != expected:
                bad += 1
                print("MISMATCH", line)
        print("verify:", "OK" if bad == 0 else f"{bad} ranges differ")


if __name__ == "__main__":
    main()
