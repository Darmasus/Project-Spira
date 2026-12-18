from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# grpcalls.py shape... : for each shape, from one decompiled member: main-program calls (names),
# module callees (library names), callers inside the module (names), strings, VU0/float hints.
import sys,re,csv,os,collections
ROOT=_FFX_ROOT + ""
names={int(r["address"],16):r["name"] for r in csv.DictReader(open(ROOT+"/map/names.csv",encoding="utf-8")) if r["name"]}
for r in csv.DictReader(open(ROOT+"/map/modules/main-entries.csv",encoding="utf-8")): names[int(r["address"],16)]=r["name"]
lib={r["group"]:r["name"] for r in csv.DictReader(open(ROOT+"/map/modules/library.csv",encoding="utf-8"))}
F=list(csv.DictReader(open(ROOT+"/map/modules/functions.csv",encoding="utf-8")))
grp={(int(r["module"]),int(r["address"],16)):r["group"] for r in F}
members=collections.defaultdict(list)
for r in F: members[r["group"]].append((int(r["module"]),int(r["address"],16)))
dec={}
def load(n):
    if n not in dec:
        dec[n]={}; f=ROOT+"/recomp/modules/mod_%d/mod_%d.c"%(n,n)
        if os.path.exists(f):
            for part in re.split(r"(?m)^== ",open(f,encoding="utf-8",errors="replace").read())[1:]:
                head,_,b=part.partition("\n")
                try: dec[n][int(head.split(" @ ")[1],16)]=b
                except Exception: pass
    return dec[n]
def lab(n,a):
    g=grp.get((n,a)); return (lib.get(g) or "g:"+g[:6]) if g else "m%x"%a
for want in sys.argv[1:]:
    g=next(x for x in members if x.startswith(want))
    for n,a in members[g]:
        d=load(n)
        if a in d: break
    else:
        print(want,"no decompile"); continue
    b=d[a]
    cl=re.search(r"callers:(.*)",b); cl=[lab(n,int(x,16)) for x in (cl.group(1).split() if cl else [])]
    mc=collections.Counter(names.get(int(x,16),"FUN_"+x) for x in re.findall(r"(?:FUN|func)_(?:0x)?00([0-9a-f]{6})\b",b))
    mo=collections.Counter(lab(n,int(x,16)) for x in re.findall(r"(?:FUN|func)_(?:0x)?(01[0-9a-f]{6})\b",b))
    strs=re.findall(r'"([^"]{3,40})"',b)
    hints=[h for h in ("_vmul","_vadd","_lqc2","sqrt","REG_","trap","0x6875e4","in_vf0") if h in b]
    print("%s %s mods:%d | callers %s | main %s | mod %s | str %s | %s | lines %d"%(g[:6],lib.get(g,""),len({m for m,_ in members[g]}),cl[:4],dict(mc.most_common(8)),dict(mo.most_common(6)),strs[:3],hints,b.count("\n")))
