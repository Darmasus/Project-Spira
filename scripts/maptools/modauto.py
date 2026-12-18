from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# modauto.py [--write]: automatic names for module shapes without a library name.
# Name = <module label>_<role>_<group4>; role from the rarest named callee or a code pattern.
# Writes rows with confidence "auto" to map/modules/library.csv (replacing older auto rows).
import re,csv,os,sys,collections
ROOT=_FFX_ROOT + ""; M=ROOT+"/map/modules/"
names={int(r["address"],16):r["name"] for r in csv.DictReader(open(ROOT+"/map/names.csv",encoding="utf-8")) if r["name"]}
for r in csv.DictReader(open(M+"main-entries.csv",encoding="utf-8")): names[int(r["address"],16)]=r["name"]
L=list(csv.DictReader(open(M+"library.csv",encoding="utf-8")))
manual={r["group"]:r["name"] for r in L if r["confidence"]!="auto"}
G=list(csv.DictReader(open(M+"groups.csv",encoding="utf-8")))
SIZE={g["group"]:g["size"] for g in G}
F=list(csv.DictReader(open(M+"functions.csv",encoding="utf-8")))
MN=list(csv.DictReader(open(M+"names.csv",encoding="utf-8")))
src={(int(r["module"]),int(r["address"],16)):(r["name"],r["source"]) for r in MN}
label={}
for r in MN:
    m=re.match(r"m(\d+)_([A-Za-z0-9]+)_",r["name"])
    if m: label.setdefault(int(m.group(1)),m.group(2))
grp={(int(r["module"]),int(r["address"],16)):r["group"] for r in F}
GROUP_OF=grp
members=collections.defaultdict(list)
for r in F: members[r["group"]].append((int(r["module"]),int(r["address"],16)))
dec={}
def bodies(n):
    if n not in dec:
        dec[n]={}
        f=ROOT+"/recomp/modules/mod_%d/mod_%d.c"%(n,n)
        if os.path.exists(f):
            for part in re.split(r"(?m)^== ",open(f,encoding="utf-8",errors="replace").read())[1:]:
                head,_,b=part.partition("\n")
                try: dec[n][int(head.split(" @ ")[1],16)]=b
                except Exception: pass
    return dec[n]
def callee_names(n,b):
    out=[]
    for m in re.finditer(r"\b(?:FUN|func)_(?:0x)?([0-9a-f]{8})\b",b):
        t=int(m.group(1),16)
        if t<0x1000000: nm=names.get(t)
        else:
            g=grp.get((n,t)); nm=manual.get(g) if g else None
        if nm: out.append(nm)
    for m in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*)\(",b):
        w=m.group(1)
        if w in NAMEDSET: out.append(w)
    return out
NAMEDSET=set(names.values())|set(manual.values())
STOP=set("""LogicTicksPerFrame FlushCache sceGsSyncPath memset memcpy rand __extendsfdf2 __truncdfsf2 __cmpdf2 sqrt sqrtf
op_spr_alloc op_spr_free sceVu0CopyVector sceVu0UnitMatrix sceVu0MulMatrix sceVu0ApplyMatrix sceVu0Normalize sceVu0AddVector
sceVu0SubVector sceVu0ScaleVector sceVu0OuterProduct sceVu0InnerProduct sceVu0CopyMatrix sceVu0InversMatrix sceDmaGetChan
sceDmaSend sceDmaSync DIntr EIntr printf DbgPrintStub fxStubVoid VuRandSigned sinf cosf atan2f fabsf SinCosTableA fxTaskFree
fxSeqLink fxTaskAlloc sceVu0CopyVector_w Stub_2b0878 __divdi3 __muldi3 strlen strcpy""".split())
# callee frequency across all decompiled bodies (one per group)
def pick(g):
    for n,a in members[g]:
        b=bodies(n).get(a)
        if b: return n,a,b
    return None
info={}
for g in G:
    gid=g["group"]
    if gid in manual: continue
    p=pick(gid)
    if not p: continue
    info[gid]=p
df=collections.Counter()
for gid,(n,a,b) in info.items():
    for c in set(callee_names(n,b)): df[c]+=1
def role(n,a,b):
    body=b.split("{",1)[1] if "{" in b else b
    s=re.search(r'= "(Eg[od][A-Za-z0-9]+)"',body)
    if s: return s.group(1)+"Init",[]
    if re.search(r"\+ 0x1a\) == cVar",body) and "+ 0x10)" in body: return "ChildrenUpdate",[]
    cn=set(callee_names(n,body))
    PAT=[("egoOwnersInit","egoSceneStart"),("fxPppLoad","SceneSetup"),("EffLoadBusy","LoadWait"),("EgoTask_ctor","TaskCreate"),
         ("fxTaskStartProg","ProgStart"),("fxMotionCmdTick","MotionWait"),("fxTaskTick","TaskWait"),("BubbleAlloc","BubbleSpawn"),
         ("fxSlots80NextFree","ParticleSpawn"),("BtlChrPlayMotion_t","MotionCmd"),("rcfxObjNewWithCmd","rcfxSpawn")]
    for k,v in PAT:
        if k in cn: return v,list(dict.fromkeys(c for c in callee_names(n,body) if c not in STOP))
    if "0.033333335" in body and "+ 0x2d" in body or "0.033333335" in body and "0x58" in body: return "HitTimer",[]
    if "op_spr_alloc(0x1000)" in body and "0x7300" in body: return "TexStripsSend",[]
    if "sceDmaGetChan(2)" in body and "DAT_70000000" in body: return "GsPacket",[]
    lines=[l.strip() for l in body.splitlines() if l.strip() and l.strip() not in "{}" and not re.match(r"^(undefined\d*|int|uint|long|ulong|char|byte|short|ushort|bool|float|double|code)\b[^=;(]*;$",l.strip())]
    calls=[c for c in callee_names(n,body) if c not in STOP and not c.startswith("__") and not c.startswith("sce") and "Stub" not in c and not c.startswith("Vu0")]
    if not calls: calls=[c for c in callee_names(n,body) if c not in STOP and "Stub" not in c]
    uniq=list(dict.fromkeys(calls))
    size=int(SIZE.get(GROUP_OF.get((n,a)),0) or 0)
    if not lines or lines==["return;"]: return "Stub",uniq
    if len(lines)<=2 and re.match(r"^return (0|1|0x[0-9a-f]+|-?\d+);$",lines[0]): return "Return"+re.match(r"^return (.*);$",lines[0]).group(1).replace("0x","x"),uniq
    if uniq:
        c=min(uniq,key=lambda x:(df[x],x))
        c=re.sub(r"^(fx|ego|rcfx|rcbg|ppp|op_|opu|Btl|Eff|sce|Vu0|Imm|Gs)(?=[A-Z_])","",c).lstrip("_") or c
        c=c[0].upper()+c[1:]
        r=re.sub(r"[^A-Za-z0-9]","",c)[:22]
        if "LogicTicksPerFrame" in body or re.search(r"\+ -1;",body) and "0x14)" in body: r+="Tick"
        return "Use"+r,uniq
    hasloop=bool(re.search(r"\b(do|while|for)\b",body)); fl="float" in b or "fVar" in body
    if "switch(" in body: return "Switch",uniq
    if hasloop and fl: return "VecLoop",uniq
    if hasloop: return "Loop",uniq
    if fl: return "Calc",uniq
    if re.search(r"^return \*\(",lines[-1] if lines else ""): return "Get",uniq
    consts=len(re.findall(r"= (?:0x[0-9a-f]+|-?\d+);",body))
    if consts>=3: return "Init",uniq
    return "Set",uniq
rows=[]; used=set(manual.values())
for gid,(n,a,b) in info.items():
    # skip groups whose members already carry entry or curated names
    srcs={src.get(m,("",""))[1] for m in members[gid]}
    if srcs<= {"entry","curated"}: continue
    r,calls=role(n,a,b)
    mods=sorted({m for m,_ in members[gid]})
    lab=label.get(mods[0],"m%d"%mods[0]) if len(mods)==1 else "Shared"
    nm="%s_%s_%s"%(lab,r,gid[:4])
    while nm in used: nm+="x"
    used.add(nm)
    note=("calls "+", ".join(calls[:5])) if calls else "no named calls"
    note+="; %d module(s)"%len(mods)
    rows.append({"group":gid,"name":nm,"note":note,"confidence":"auto"})
print("auto rows",len(rows),"of",sum(1 for g in G if g["group"] not in manual),"unnamed shapes; no decompile:",sum(1 for g in G if g["group"] not in manual and g["group"] not in info))
c=collections.Counter(r["name"].split("_")[1] for r in rows); print(c.most_common(25))
if "--write" in sys.argv:
    keep=[r for r in L if r["confidence"]!="auto"]
    with open(M+"library.csv","w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=["group","name","note","confidence"]); w.writeheader()
        for r in keep+rows: w.writerow(r)
    print("library.csv:",len(keep),"manual +",len(rows),"auto")
