from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# blk.py lo hi [-l N] [--all|--attr] | blk.py --list file [-l N]: unknown functions in [lo,hi) with callers, callees, module refs and compact body
# --attr: functions with a system but no name (attributed); --all: every function
import sys,csv
a=sys.argv[1:]; lim=500; allf="--all" in a; attr="--attr" in a; a=[x for x in a if x not in ("--all","--attr")]
only=None
if "--list" in a: i=a.index("--list"); only={int(x,16) for x in open(a[i+1]).read().split()}; a=a[:i]+a[i+2:]
if "-l" in a: i=a.index("-l"); lim=int(a[i+1]); a=a[:i]+a[i+2:]
lo,hi=(int(a[0],16),int(a[1],16)) if len(a)>=2 else (0,0xffffffff)
sys.argv=[sys.argv[0]]
import cg, natsum_core as c
R=_FFX_ROOT + "/map/"
sysm={int(r["address"],16):r for r in csv.DictReader(open(R+"systems.csv",encoding="utf-8"))}
refs={int(r["address"],16):r for r in csv.DictReader(open(R+"refs.csv",encoding="utf-8"))}
ex={}
for r in csv.DictReader(open(R+"edges.csv",encoding="utf-8")):
    ex.setdefault(int(r["to"],16),set()).add(int(r["from"],16))
for f in sorted(cg.rows):
    if not lo<=f<hi or (only is not None and f not in only): continue
    nm=cg.names.get(f)
    if attr:
        if nm or f not in sysm or sysm[f]["system"] in ("unused",): continue
    elif not allf and (nm or f in sysm): continue
    cl=sorted(set(cg.callers.get(f,()))|ex.get(f,set()))
    ce=sorted(cg.callees.get(f,()))
    r=refs.get(f,{})
    mod=" mods=%s"%r["modules"] if r and r["modules"]!="0" else ""
    tag=(nm or "") + (" ~"+sysm[f]["system"] if f in sysm else "")
    print("### %06x %sB %s%s\n  <- %s\n  -> %s"%(f,cg.rows[f]["bytes"],tag,mod,
        ", ".join((cg.nm(x)+("~"+sysm[x]["system"] if x in sysm else ""))[:34] for x in cl[:8])+(" +%d"%(len(cl)-8) if len(cl)>8 else ""),
        ", ".join(cg.nm(x)[:28] for x in ce[:12])+(" +%d"%(len(ce)-12) if len(ce)>12 else "")))
    print("  "+c.compact(f,lim))
