"""Mirrors the FFX recompiler output and port sources into PS2Recomp's runner.

Only files whose contents changed are written, so MSBuild rebuilds just the
affected unity batches instead of all ~41k generated sources."""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import filecmp
import shutil
import sys
from pathlib import Path

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else _FFX_ROOT + "")
RUNTIME = ROOT / "tools/PS2Recomp/ps2xRuntime"
OUTPUT = ROOT / "recomp/output"

runner = RUNTIME / "src/runner"
wanted = {p.name: p for p in OUTPUT.glob("*.cpp")}
wanted.update({p.name: p for p in (ROOT / "port").glob("*.cpp")})

copied = removed = 0
for existing in runner.glob("*.cpp"):
    if existing.name not in wanted:
        existing.unlink()
        removed += 1
for name, source in wanted.items():
    dest = runner / name
    if not dest.exists() or not filecmp.cmp(source, dest, shallow=False):
        shutil.copyfile(source, dest)
        copied += 1
# generated headers and hand-written port headers (ffx_structs.h) go to the runtime's include dir
for header in list(OUTPUT.glob("*.h")) + list((ROOT / "port").glob("*.h")):
    dest = RUNTIME / "include" / header.name
    if not dest.exists() or not filecmp.cmp(header, dest, shallow=False):
        shutil.copyfile(header, dest)
        copied += 1

print(f"runner sources: {len(wanted)}, copied: {copied}, removed: {removed}")
