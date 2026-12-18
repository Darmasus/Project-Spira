from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# unknowns.py [lo hi] [--by callers|size|addr] [-n N]: game-code functions with no name and no system
import csv,sys,collections
a=sys.argv[1:]; by="callers"; n=60
if "--by" in a: i=a.index("--by"); by=a[i+1]; a=a[:i]+a[i+2:]
if "-n" in a: i=a.index("-n"); n=int(a[i+1]); a=a[:i]+a[i+2:]
lo,hi=(int(a[0],16),int(a[1],16)) if len(a)>=2 else (0x100000,0x2d6950)
R=_FFX_ROOT + "/map/"
names={int(r["address"],16):r["name"] for r in csv.DictReader(open(R+"names.csv",encoding="utf-8")) if r["name"]}
sysm={int(r["address"],16):r["system"] for r in csv.DictReader(open(R+"systems.csv",encoding="utf-8"))}
rows=[r for r in csv.DictReader(open(R+"functions.csv",encoding="utf-8"))]
unk=[]
tot=0
for r in rows:
    x=int(r["address"],16)
    if not lo<=x<hi: continue
    tot+=1
    if x in names or x in sysm or r["name"] or r["system"]: continue
    unk.append((x,int(r["callers"] or 0),int(r["bytes"] or 0),r["strings"]))
print("unknown %d of %d in %06x-%06x, %d bytes"%(len(unk),tot,lo,hi,sum(u[2] for u in unk)))
if by=="summary":
    b=collections.Counter(); bb=collections.Counter()
    for x,c,s,_ in unk: b[x>>14<<14]+=1; bb[x>>14<<14]+=s
    for k in sorted(b): print("%06x %4d fn %7d B"%(k,b[k],bb[k]))
    sys.exit()
key={"callers":lambda u:-u[1],"size":lambda u:-u[2],"addr":lambda u:u[0]}[by]
for x,c,s,st in sorted(unk,key=key)[:n]: print("%06x callers=%-4d bytes=%-6d %s"%(x,c,s,st))
