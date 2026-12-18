from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# clusterapply.py < rows "C<i>|Role|note|conf": renames every member of cluster i (from the last modcluster run)
# to <Label>_<Role>_<g4> (label = the old name's prefix) with the note (+ old call list) via libupdate rows.
import os,sys,json,csv,re
C=json.load(open(os.environ.get("TMPDIR", "/tmp") + "/clusters.json"))
L={r["group"]:r for r in csv.DictReader(open(_FFX_ROOT + "/map/modules/library.csv",encoding="utf-8"))}
out=[]
for line in sys.stdin:
    line=line.strip()
    if not line or line.startswith("#"): continue
    c,role,note,conf=line.split("|")
    for g in C[int(c[1:])]:
        r=L[g]; m=re.match(r"^(.*)_([A-Za-z0-9]+)_([0-9a-f]{4})$",r["name"])
        lab=m.group(1) if m else "m"
        nm=r["name"] if role=="=" else "%s_%s_%s"%(lab,role,g[:4])
        calls=r["note"]
        out.append("%s|%s|%s; %s|%s"%(g,nm,note,calls,conf))
print("\n".join(out))
