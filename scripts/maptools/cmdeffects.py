from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# cmdeffects.py: battle commands (kernel folder 0xd: command 2, item 13, monmagic1 19, monmagic2 20)
# and the effect numbers (= scene module files) at record +0x10/+0x12. Prints a sample.
import sys, struct, collections, importlib.util
ROOT = _FFX_ROOT + ""
sys.path.insert(0, ROOT + "/scripts")
from ffx_files import FileTable, decompress, is_compressed
spec = importlib.util.spec_from_file_location("evd", ROOT + "/scripts/ev-disasm.py"); evd = importlib.util.module_from_spec(spec); spec.loader.exec_module(evd)
ft = FileTable.from_iso(ROOT + "/Final Fantasy X (USA).iso")
def kfile(n):
    raw = ft.read(ft.folder_start(0xD) + n); return decompress(raw) if is_compressed(raw) else raw
def text(d, o, limit=40):
    out = []
    while o < len(d) and d[o] and len(out) < limit:
        c = d[o]
        if c < 0x30:
            o += 2 if c not in (2, 3) else 1; continue
        out.append(evd.CHARS.get(c, "?")); o += 1
    return "".join(out)
def records(d, group):
    count = struct.unpack_from("<H", d, 0)[0]
    for k in range(count):
        first, last, stride, toff = struct.unpack_from("<4H", d, 8 + 12 * k)
        doff = struct.unpack_from("<I", d, 8 + 12 * k + 8)[0]
        for i in range(first, last + 1):
            r = doff + (i - first) * stride
            if r + stride > len(d): break
            yield (group << 12) | i, d[r:r + stride], doff + toff
TABLES = [(3, 2, "command"), (2, 13, "item"), (4, 0x13, "monmagic1"), (6, 0x14, "monmagic2")]
if __name__ == "__main__":
    for group, f, nm in TABLES:
        d = kfile(f)
        recs = list(records(d, group))
        print(nm, "file", f, "bytes", len(d), "records", len(recs), "stride", len(recs[0][1]) if recs else 0)
        for cid, rec, tb in recs[:3] + recs[60:62]:
            no = struct.unpack_from("<H", rec, 0)[0]
            e1, e2 = struct.unpack_from("<HH", rec, 0x10)
            print("   %04x name@%x '%s' effects %d %d" % (cid, no, text(d, tb + no), e1, e2))
