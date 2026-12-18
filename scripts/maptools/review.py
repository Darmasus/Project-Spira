from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# review.py [lo hi] [--conf low] [--sys PREFIX] [--src SOURCE] [--from K] [--count N] [-l N] [--sites N]
# Functions by current name confidence, with note, callers, the calling lines and a compact body,
# for re-reading names. Default: low-confidence names, address order.
import sys,csv,re
a=sys.argv[1:]
def opt(k,d,cast=str):
    global a
    if k in a: i=a.index(k); v=cast(a[i+1]); a=a[:i]+a[i+2:]; return v
    return d
conf=opt("--conf","low"); sysp=opt("--sys",None); src=opt("--src",None); frm=opt("--from",0,int); cnt=opt("--count",40,int)
lim=opt("-l",500,int); sites=opt("--sites",2,int)
lo,hi=(int(a[0],16),int(a[1],16)) if len(a)>=2 else (0,0xffffffff)
sys.argv=[sys.argv[0]]
import cg, natsum_core as c
ms=c.ms
R=_FFX_ROOT + "/map/"
rows=[r for r in csv.DictReader(open(R+"names.csv",encoding="utf-8"))]
ex={}
for r in csv.DictReader(open(R+"edges.csv",encoding="utf-8")):
    ex.setdefault(int(r["to"],16),set()).add(int(r["from"],16))
sel=[]
for r in rows:
    ad=int(r["address"],16)
    if not lo<=ad<hi: continue
    if conf!="any" and r["confidence"]!=conf: continue
    if sysp and not r["system"].lstrip("~").startswith(sysp): continue
    if src and r["source"]!=src: continue
    sel.append((ad,r))
sel.sort()
def site(caller,callee):
    try: b=ms.body(caller,c.idx,400)
    except Exception: return None
    key="%08x"%callee
    for l in b:
        if key in l:
            s=ms.annotate(l.strip(),c.names,c.elf,c.segs)
            s=re.sub(r"\((?:undefined\d?|int|uint|float|short|ushort|byte|char|code) \*\)","",s)
            return s[:170]
    return None
print("# %d selected"%len(sel))
for ad,r in sel[frm:frm+cnt]:
    cl=sorted(set(cg.callers.get(ad,()))|ex.get(ad,set()))
    ce=sorted(cg.callees.get(ad,()))
    print("### %06x %s [%s %s %s] %sB"%(ad,r["name"],r["system"],r["confidence"],r["source"],cg.rows.get(ad,{}).get("bytes","?")))
    if r["note"]: print("  note: "+r["note"][:200])
    print("  <- "+", ".join(cg.nm(x)[:30] for x in cl[:6])+(" +%d"%(len(cl)-6) if len(cl)>6 else "")
          +"   -> "+", ".join(cg.nm(x)[:26] for x in ce[:8])+(" +%d"%(len(ce)-8) if len(ce)>8 else ""))
    k=0
    for x in cl:
        if k>=sites: break
        s=site(x,ad)
        if s: print("  @%s: %s"%(cg.nm(x)[:24],s)); k+=1
    print("  "+c.compact(ad,lim))
