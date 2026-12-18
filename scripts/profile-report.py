"""Sorts a PS2X_PROFILE_ALL report (the runner's log) into where the time goes.

    python scripts/profile-report.py <log> [thread name, default GameThread]

Categories: game code (recompiled functions, named <map name>_0x<address>, grouped by the
code map's system), VU1 microprograms (img_*), VIF unpack, GS, sound/IOP, runtime, OS.
Only the functions the profile lists are counted (raise PS2X_PROFILE_TOP for full coverage).
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import csv
import re
import sys
import collections
from pathlib import Path

ROOT = Path(_FFX_ROOT + "")
log, thread = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "GameThread"
systems = {int(r["address"], 16): r["system"] for r in csv.DictReader(open(ROOT / "map/names.csv", encoding="utf-8"))}
cats, game = collections.Counter(), collections.Counter()
busy, inside = None, False
for line in open(log, encoding="utf-8", errors="replace"):
    m = re.match(r"\[profile-all\] (.+?)\s+busy\s+([\d.]+)%", line)
    if m:
        inside = m.group(1) == thread
        if inside:
            busy = float(m.group(2))
        continue
    m = re.match(r"\[profile-all\]\s{5,7}([\d.]+)%\s+(.*)$", line)
    if not (inside and m):
        continue
    pct, fn = float(m.group(1)), m.group(2).strip()
    g = re.search(r"_0x([0-9a-f]+)$", fn)
    if g:
        cats["game code (recompiled)"] += pct
        game[systems.get(int(g.group(1), 16), "?").split(":")[0]] += pct
    elif "img_" in fn or "vu1" in fn.lower() or "MapVu" in fn:
        cats["VU1 microprograms"] += pct
    elif "unpack" in fn.lower() or "VIF" in fn:
        cats["VIF unpack"] += pct
    elif fn.startswith("GS") or "GS::" in fn or "gif" in fn.lower() or "xgkick" in fn.lower():
        cats["GS / GIF"] += pct
    elif "iop" in fn.lower() or "Spu2" in fn:
        cats["sound / IOP"] += pct
    elif fn.startswith(("Rtl", "Nt", "Zw", "memmove", "memcpy", "memset", "__", "_NLG")):
        cats["OS / C runtime"] += pct
    else:
        cats["runtime (other)"] += pct
print(f"{thread}: busy {busy}% of samples; listed functions by category (% of all samples):")
for k, v in cats.most_common():
    print(f"  {v:5.1f}%  {k}")
if game:
    print("  game code by system: " + ", ".join(f"{k} {v:.1f}%" for k, v in game.most_common()))
