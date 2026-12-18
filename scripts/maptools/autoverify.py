from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# autoverify.py [--max BYTES] [--write FILE]: checks small low-confidence functions whose name carries
# the address or field offset they touch (Set5628f0, ActorGet82e, ActorField178): when every hex token
# of the name appears in the decompiled body, the name is an exact mechanical description -> high.
# Empty bodies (8-byte "return") named Stub*/Nop* -> high. Prints update rows for addnames.py --update.
import sys,csv,re
a=sys.argv[1:]
mx=int(a[a.index("--max")+1]) if "--max" in a else 40
sys.argv=[sys.argv[0]]
import cg, natsum_core as c
R=_FFX_ROOT + "/map/"
import os
done=set()
CUR=R+"curated.csv"
for r in csv.DictReader(open(CUR,encoding="utf-8")):
    if r.get("confidence") in ("medium","high"): done.add(int(r["address"],16))
recheck=set(int(l.split("|")[0],16) for l in open(a[a.index("--recheck")+1]) if l.strip()) if "--recheck" in a else set()
rows=[r for r in csv.DictReader(open(R+"names.csv",encoding="utf-8")) if r["confidence"]=="low" or int(r["address"],16) in recheck]
ok=0; fail=[]
out=[]
for r in rows:
    ad=int(r["address"],16)
    try: size=int(cg.rows.get(ad,{}).get("bytes","0"))
    except ValueError: size=0
    if size==0 or size>mx or (ad in done and "--recheck" not in a): continue
    if "--recheck" in a and ad not in recheck: continue
    body=c.compact(ad,600).lower().replace(r["name"].lower()+"(","(")
    nm=r["name"]
    nm2=re.sub(r"_[0-9a-f]{4}_(?=(start|poll|finish))","_",nm)        # native numbers in ev_ names
    nm2=re.sub(r"_?%x$"%ad,"",nm2)
    nm2=re.sub(r"(Vu0|Vu1|Vif0|Vif1|Gif|Mpeg2|Ps2|Sif|Dma\d)","",nm2)                                     # own address (Stub11aa80)
    runs=[]
    for m in re.finditer(r"[0-9a-fA-F]+",nm2):
        t=re.split(r"(?<=[0-9a-fA-F])(?=[A-F][a-z])",m.group(0))[0]   # stop where the next CamelCase word starts
        t=t.lstrip("abcdef")                                             # lowercase letters belong to the word before
        if re.search(r"\d",t) and len(t)>=2: runs.append(t.lower())
    toks=runs
    if not toks:
        if size<=8 and re.match(r"(Stub|Nop)",nm) and body.strip() in ("","return;"):
            out.append("%x|=|=|=|high"%ad); ok+=1
        continue
    def hit(t):
        if re.search(r"(0x|dat_|ptr_|_)[0-9a-f]*"+t+r"\b",body): return True
        if re.search(r"(?<=[a-z_])"+t+r"(?![0-9])",body): return True      # wrapper of a function carrying it
        try: return re.search(r"(?<![0-9a-fx])%d(?![0-9])"%int(t,16),body) is not None
        except ValueError: return False
    good=all(hit(t) for t in toks)
    if good: out.append("%x|=|=|=|high"%ad); ok+=1
    else: fail.append((nm,toks,body[:120]))
print("# verified",ok,"failed",len(fail),file=sys.stderr)
for f in fail[:15]: print("#",f,file=sys.stderr)
if "--write" in a: open(a[a.index("--write")+1],"w").write("\n".join(out)+"\n")
