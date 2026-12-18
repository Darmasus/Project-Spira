from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# rangeview.py lo hi : per function: addr size name/system | callers | named callees | strings
import sys,csv,re,collections,os
os.chdir(_FFX_ROOT + r"/scripts/maptools")
sys.argv,args=[sys.argv[0]],sys.argv[1:]
import cg
lo,hi=int(args[0],16),int(args[1],16)
sysm={int(r["address"],16):r["system"] for r in csv.DictReader(open(_FFX_ROOT + r"/map/systems.csv",encoding="utf-8"))}
strs=collections.defaultdict(list)
for r in csv.DictReader(open(_FFX_ROOT + r"/map/strings.csv",encoding="utf-8")):
    pass
for a in sorted(cg.rows):
    if not lo<=a<hi: continue
    r=cg.rows[a]
    nm=cg.names.get(a) or ""
    cl=sorted(cg.callers.get(a,()))
    ce=[cg.nm(c) for c in sorted(cg.callees.get(a,())) if not cg.nm(c).startswith("FUN_")]
    print("%06x %5s %-26s %-14s| <- %s | -> %s"%(a,r["bytes"],nm[:26],("~"+sysm[a]) if a in sysm and not nm else "",
        ",".join(cg.nm(c)[:22] for c in cl[:4])+("+%d"%(len(cl)-4) if len(cl)>4 else ""),
        ",".join(ce[:6])))
