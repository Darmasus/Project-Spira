from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# modreview.py [--conf low,auto] [--role REGEX] [--from K] [--count N] [-l N]
# Library shapes (map/modules/library.csv) by confidence, most widespread first: name, note and the
# compact decompile of one member (as grpsum.py), for re-reading module shape names.
import sys,re,csv,os,collections
ROOT=_FFX_ROOT + ""
a=sys.argv[1:]
def opt(k,d,cast=str):
    global a
    if k in a: i=a.index(k); v=cast(a[i+1]); a=a[:i]+a[i+2:]; return v
    return d
confs=opt("--conf","low,auto").split(","); role=opt("--role",None); frm=opt("--from",0,int); cnt=opt("--count",60,int); lim=opt("-l",260,int)
names={int(r["address"],16):r["name"] for r in csv.DictReader(open(ROOT+"/map/names.csv",encoding="utf-8")) if r["name"]}
for r in csv.DictReader(open(ROOT+"/map/modules/main-entries.csv",encoding="utf-8")): names[int(r["address"],16)]=r["name"]
G={g["group"]:g for g in csv.DictReader(open(ROOT+"/map/modules/groups.csv",encoding="utf-8"))}
L=list(csv.DictReader(open(ROOT+"/map/modules/library.csv",encoding="utf-8")))
lib={r["group"]:r["name"] for r in L}
F=list(csv.DictReader(open(ROOT+"/map/modules/functions.csv",encoding="utf-8")))
grp={(int(r["module"]),int(r["address"],16)):r["group"] for r in F}
members=collections.defaultdict(list)
for r in F: members[r["group"]].append((int(r["module"]),int(r["address"],16)))
inst=collections.Counter(r["group"] for r in F)
dec={}
def body(n,addr):
    if n not in dec:
        f=ROOT+"/recomp/modules/mod_%d/mod_%d.c"%(n,n); dec[n]={}
        if os.path.exists(f):
            for part in re.split(r"(?m)^== ",open(f,encoding="utf-8",errors="replace").read())[1:]:
                head,_,b=part.partition("\n")
                try: dec[n][int(head.split(" @ ")[1],16)]=b
                except Exception: pass
    return dec[n].get(addr)
def label(n,t):
    g=grp.get((n,t))
    return lib.get(g) or ("g:"+g[:6]) if g else "m%x"%t
DECL=re.compile(r"^(?:undefined\d*|int|uint|long|ulong|char|byte|short|ushort|bool|float|double|code|ulonglong|longlong)\b[^=;(]*;$")
sel=[r for r in L if r["confidence"] in confs and (not role or re.search(role,r["name"]))]
sel.sort(key=lambda r:(-inst[r["group"]],r["group"]))
print("# %d selected"%len(sel))
for r in sel[frm:frm+cnt]:
    g=G.get(r["group"],{}); b=None
    for n,addr in members[r["group"]]:
        b=body(n,addr)
        if b: break
    code="(no decompiled member)"
    if b:
        lines=[l.strip() for l in b.splitlines()]
        lines=[l for l in lines if l and not l.startswith("callers") and l not in "{}" and not l.startswith("/*") and not DECL.match(l)]
        if lines and "(" in lines[0] and not lines[0].endswith(";"): lines=lines[1:]
        code=" ".join(lines)
        code=re.sub(r"(?:FUN|func)_(?:0x)?00([0-9a-f]{6})\b",lambda m:names.get(int(m.group(1),16),"FUN_"+m.group(1)),code)
        code=re.sub(r"(?:FUN|func)_(?:0x)?(01[0-9a-f]{6})\b",lambda m:label(n,int(m.group(1),16)),code)
        code=re.sub(r"param_1\b","W",code); code=re.sub(r"\(\w+ \*\)","",code)
    print("### %s %s [%s] %sB %sm %dx | %s\n  %s"%(r["group"][:6],r["name"],r["confidence"],g.get("size","?"),g.get("modules","?"),inst[r["group"]],r["note"][:110],code[:lim]))
