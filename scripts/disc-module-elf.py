"""Builds a code module's ELF from the disc (no RAM dump): decompresses game file <number>
(FFX loads it at its link address, e.g. 0x1b00000) and wraps the first <size> bytes in the
minimal ELF that make-overlay-elf.py writes, for the recompiler.

    python scripts/disc-module-elf.py <iso> <file number> <base hex> <size hex> <out.elf> [entry hex]

The modules the port recompiles ahead of time (recomp/ovl_*/module.txt):
  ovl_1b00000     file 9683, 0x1b00000, size 0xb9e60, entry 0x1b00a08
  ovl_1b00000_ev  file 9659, 0x1b00000, size 0x20000, entry 0x1b00840
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from ffx_files import FileTable, decompress, is_compressed  # noqa: E402
import importlib.util  # noqa: E402
_spec = importlib.util.spec_from_file_location("make_overlay_elf", Path(__file__).parent / "make-overlay-elf.py")
_moe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_moe)
write_elf = _moe.write_elf


def main():
    iso, number, base, size, out = sys.argv[1], int(sys.argv[2], 0), int(sys.argv[3], 16), int(sys.argv[4], 16), sys.argv[5]
    entry = int(sys.argv[6], 16) if len(sys.argv) > 6 else base
    raw = FileTable.from_iso(iso).read(number)
    if raw is None:
        sys.exit(f"file {number} is not on this disc")
    data = decompress(raw) if is_compressed(raw) else raw
    image = (data + bytes(max(0, size - len(data))))[:size]
    write_elf(image, base, entry, out)
    print(f"file {number}: {len(data)} bytes decompressed")


main()
