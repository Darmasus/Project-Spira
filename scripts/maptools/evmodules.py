from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# evmodules.py: which event scripts start which scene modules (pushi N before native 00db
# WaitModuleLoaded / loadAndPlayMagic). Prints module -> [(event file, worker, entry)].
import sys, os, collections, struct, importlib.util
ROOT = _FFX_ROOT + ""
sys.path.insert(0, ROOT + "/scripts")
spec = importlib.util.spec_from_file_location("evd", ROOT + "/scripts/ev-disasm.py"); evd = importlib.util.module_from_spec(spec); spec.loader.exec_module(evd)
spec = importlib.util.spec_from_file_location("evuse", ROOT + "/scripts/map-evuse.py"); evu = importlib.util.module_from_spec(spec); spec.loader.exec_module(evu)
from ffx_files import FileTable
ft = FileTable.from_iso(evu.ISO)
uses = collections.defaultdict(list); other = collections.Counter()
for idx, d in evu.event_files(ft):
    sc = evd.Script(d)
    for wi, (lo, hi) in sc.ranges.items():
        ents = sorted(sc.workers[wi]["entries"])
        prev = None
        for off, op, arg in sc.instructions(lo, hi):
            if op in evd.NATIVES and arg == 0x00db:
                e = max([k for k, t in enumerate(sc.workers[wi]["entries"]) if t <= off] or [0])
                if prev is not None: uses[prev].append((idx, wi, e))
                else: other[(idx, wi)] += 1
            prev = arg if op == 0x2e else None
out = sys.argv[1] if len(sys.argv) > 1 else None
rows = sorted(uses.items())
print(len(rows), "modules started by event scripts with a constant;", sum(other.values()), "starts with a computed number")
if out:
    import csv
    with open(out, "w", newline="") as f:
        w = csv.writer(f); w.writerow(["module", "event_file", "worker", "entry"])
        for m, L in rows:
            for idx, wi, e in sorted(set(L)): w.writerow([m, idx, f"0x{wi:02x}", f"0x{e:02x}"])
for m, L in rows[:400]:
    print(m, sorted(set((i, "w%02xe%02x" % (w, e)) for i, w, e in L))[:4])
