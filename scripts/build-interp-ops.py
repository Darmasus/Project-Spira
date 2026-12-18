"""Generates the runtime interpreter's operation tables (port/ffx_interp_ops_NN.cpp).

Collects every distinct instruction word the interpreter may meet: the code of
all 579 scene modules (disc folder 0x11, decompressed straight from the ISO) and
the boot ELF's .text (a safety net for functions Ghidra missed), then runs
ps2_interp_gen, which emits the recompiler's own translation of each word.

Usage: python -I build-interp-ops.py   (reads the disc image; no RAM dump needed)"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import os
import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from ffx_files import FileTable, decompress, is_compressed

ROOT = Path(_FFX_ROOT + "")
ISO = Path(os.environ.get("FFX_ISO") or ROOT / "Final Fantasy X (USA).iso")  # build.py passes the disc image
ELF = ROOT / "extracted/SLUS_203.12"
GEN = ROOT / "tools/PS2Recomp/out/build/ps2xRecomp/Release/ps2_interp_gen.exe"
MODULE_FOLDER = 0x11
MODULE_BASE = 0x1B00000
TEXT_BEGIN, TEXT_END = 0x100000, 0x2FD55C
FILE_COUNT = 24


def module_code(image):
    """The module's code: everything up to the last `jr $ra` (+ delay slot) before
    the data block that header word 7 points at."""
    data_ptr = struct.unpack_from("<I", image, 0x1C)[0]
    limit = data_ptr - MODULE_BASE if MODULE_BASE < data_ptr < MODULE_BASE + len(image) else min(len(image), 0x40000)
    words = struct.unpack_from(f"<{limit // 4}I", image, 0)
    last = max((i for i, w in enumerate(words) if w == 0x03E00008), default=-2)
    return words[:last + 2]


def main():

    files = FileTable.from_iso(ISO)
    start = files.folder_start(MODULE_FOLDER)
    words, modules = set(), 0
    for index in range(1024):
        raw = files.read(start + index)
        if raw is None:
            continue
        image = decompress(raw) if is_compressed(raw) else raw
        first = struct.unpack_from("<I", image, 0)[0] if len(image) >= 4 else 0
        if MODULE_BASE <= first < MODULE_BASE + len(image):
            words.update(module_code(image))
            modules += 1
    module_words = len(words)

    elf = ELF.read_bytes()
    phoff, phnum = struct.unpack_from("<I", elf, 0x1C)[0], struct.unpack_from("<H", elf, 0x2C)[0]
    for i in range(phnum):
        p_type, offset, vaddr, _, filesz, _, flags, _ = struct.unpack_from("<8I", elf, phoff + 32 * i)
        lo, hi = max(vaddr, TEXT_BEGIN), min(vaddr + filesz, TEXT_END)
        if p_type == 1 and flags & 1 and hi > lo:
            words.update(struct.unpack_from(f"<{(hi - lo) // 4}I", elf, offset + lo - vaddr))

    out_dir = ROOT / "recomp/interp"
    out_dir.mkdir(exist_ok=True)
    (out_dir / "words.txt").write_text("".join(f"{w:08x}\n" for w in sorted(words)))
    print(f"{modules} modules: {module_words} distinct words; with boot ELF .text: {len(words)}")
    for old in (ROOT / "port").glob("ffx_interp_ops_*.cpp"):
        old.unlink()
    subprocess.run([str(GEN), str(out_dir / "words.txt"), str(ROOT / "port/ffx_interp_ops"), str(FILE_COUNT)], check=True)


if __name__ == "__main__":
    main()
