"""Updates hand-written port code to the current names of generated functions.

The recompiler names each function <map name>_0x<address> (scripts/map-recomp-names.py ->
recomp/symbol-names.tsv). When a map name changes, the symbol changes; this rewrites every
reference in port/*.cpp|h to a generated function (any old or current spelling, matched by
its _0x<address> suffix against the generated header) to the current symbol.

Usage: port-sync-symbols.py [generated header] [--check]
  default header: recomp/output/ps2_recompiled_functions.h
  --check: only report, change nothing (exit 1 if something is stale)
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import re
import sys
from pathlib import Path

ROOT = Path(_FFX_ROOT + "")
args = [a for a in sys.argv[1:] if not a.startswith("--")]
check = "--check" in sys.argv
header = Path(args[0]) if args else ROOT / "recomp/output/ps2_recompiled_functions.h"

DECL = re.compile(r"^void ([A-Za-z_][A-Za-z0-9_]*)\(uint8_t\* rdram", re.M)
SUFFIX = re.compile(r"_0x([0-9a-f]+)$")
current = {}
for name in DECL.findall(header.read_text(encoding="utf-8")):
    if re.match(r"entry_[0-9a-f]{5,6}_0x", name):   # synthesized slices keep entry_<start>_0x<end>
        continue
    m = SUFFIX.search(name)
    if m:
        current[int(m.group(1), 16)] = name

TOKEN = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*?)_0x([0-9a-f]{5,8})\b")
stale = 0
for path in sorted(list((ROOT / "port").glob("*.cpp")) + list((ROOT / "port").glob("*.h"))):
    with open(path, encoding="utf-8", newline="") as f:   # keep the file's line endings
        text = f.read()
    changes = []

    def fix(m):
        addr = int(m.group(2), 16)
        old = m.group(0)
        new = current.get(addr)
        # only identifiers that look like generated function symbols
        if new is None or old == new or not re.match(r"(FUN|entry|thunk)_|[A-Z]|[a-z]+_", m.group(1)):
            return old
        changes.append((old, new))
        return new

    new_text = TOKEN.sub(fix, text)
    if changes:
        stale += len(changes)
        for old, new in sorted(set(changes)):
            print(f"{path.name}: {old} -> {new}")
        if not check:
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(new_text)
print(f"{stale} reference(s) {'stale' if check else 'updated'}")
sys.exit(1 if check and stale else 0)
