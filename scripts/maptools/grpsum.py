from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# grpsum.py [-l N] [--min-mods M] [--unnamed] [--from K] [--count C] [group ...]
# For shape groups of map/modules/groups.csv (most widespread first), prints the decompile of one
# decompiled member (recomp/modules/mod_N/mod_N.c): size, module count, main-program calls by our
# names, calls to other module functions shown by their group (and group name), compact body.
import sys,re,csv,os,collections
ROOT=_FFX_ROOT + ""
a=sys.argv[1:]; lim=500; minm=2; unnamed=False; frm=0; cnt=40; want=[]
while a:
    x=a.pop(0)
    if x=="-l": lim=int(a.pop(0))
    elif x=="--min-mods": minm=int(a.pop(0))
    elif x=="--unnamed": unnamed=True
    elif x=="--from": frm=int(a.pop(0))
    elif x=="--count": cnt=int(a.pop(0))
    else: want.append(x)
names={int(r["address"],16):r["name"] for r in csv.DictReader(open(ROOT+"/map/names.csv",encoding="utf-8")) if r["name"]}
for r in csv.DictReader(open(ROOT+"/map/modules/main-entries.csv",encoding="utf-8")): names[int(r["address"],16)]=r["name"]
G=list(csv.DictReader(open(ROOT+"/map/modules/groups.csv",encoding="utf-8")))
Gi={g["group"]:g for g in G}
lib={}
p=ROOT+"/map/modules/library.csv"
if os.path.exists(p):
    for r in csv.DictReader(open(p,encoding="utf-8")): lib[r["group"]]=r["name"]
F=list(csv.DictReader(open(ROOT+"/map/modules/functions.csv",encoding="utf-8")))
grp={(int(r["module"]),int(r["address"],16)):r["group"] for r in F}
members=collections.defaultdict(list)
for r in F: members[r["group"]].append((int(r["module"]),int(r["address"],16)))
dec={}
def body(n,addr):
    if n not in dec:
        f=ROOT+"/recomp/modules/mod_%d/mod_%d.c"%(n,n)
        dec[n]={}
        if os.path.exists(f):
            for part in re.split(r"(?m)^== ",open(f,encoding="utf-8",errors="replace").read())[1:]:
                head,_,b=part.partition("\n")
                try: dec[n][int(head.split(" @ ")[1],16)]=b
                except Exception: pass
    return dec[n].get(addr)
def label(n,t):
    g=grp.get((n,t))
    if not g: return "m%x"%t
    return lib.get(g) or ("g:"+g[:6])
inst=collections.Counter(r["group"] for r in F)
G.sort(key=lambda g:-inst[g["group"]])
sel=[g for g in G if (not want or g["group"] in want or g["group"][:6] in want) and int(g["modules"])>=minm and (not unnamed or g["group"] not in lib)]
for g in sel[frm:frm+cnt] if not want else sel:
    b=None
    for n,addr in members[g["group"]]:
        b=body(n,addr)
        if b: break
    if not b:
        print("### %s %sB %s mods | (no decompiled member)"%(g["group"],g["size"],g["modules"])); continue
    DECL=re.compile(r"^(?:undefined\d*|int|uint|long|ulong|char|byte|short|ushort|bool|float|double|code|ulonglong|longlong)\b[^=;(]*;$")
    lines=[l.strip() for l in b.splitlines()]
    lines=[l for l in lines if l and not l.startswith("callers") and l not in "{}" and not l.startswith("/*") and not DECL.match(l)]
    if lines and "(" in lines[0] and not lines[0].endswith(";"): lines[0]=lines[0].split("(",1)[0].split()[-1]+"("+lines[0].split("(",1)[1]
    code=" ".join(lines)
    code=re.sub(r"(?:FUN|func)_(?:0x)?00([0-9a-f]{6})\b",lambda m:names.get(int(m.group(1),16),"FUN_"+m.group(1)),code)
    code=re.sub(r"(?:FUN|func)_(?:0x)?(01[0-9a-f]{6})\b",lambda m:label(n,int(m.group(1),16)),code)
    print("### %s %sB %s mods %dx [%s] %d:%x %s\n  %s"%(g["group"],g["size"],g["modules"],inst[g["group"]],lib.get(g["group"],""),n,addr,g["name"],code[:lim]))
