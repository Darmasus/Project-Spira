from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# functions that mention DAT_<addr>: python xref.py 564918 572788 ...
import sys,csv,collections
names={int(r["address"],16):r["name"] for r in csv.DictReader(open(_FFX_ROOT + "/map/names.csv",encoding="utf-8")) if r["name"]}
want={a.lower().zfill(8):a for a in sys.argv[1:]}
hits=collections.defaultdict(list); cur=None
for line in open(_FFX_ROOT + "/recomp/decomp/main.c",encoding="utf-8",errors="replace"):
    if line.startswith("== "): cur=int(line.split()[3],16); continue
    if "DAT_" in line:
        for k in want:
            if "DAT_"+k in line and cur not in hits[k]: hits[k].append(cur)
for k in want: print(want[k], ", ".join(names.get(f,"%x"%f) for f in hits[k][:14]))
