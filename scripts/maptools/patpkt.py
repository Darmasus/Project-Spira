from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# patpkt.py VAR PREFIX: names wrappers "VAR = F(VAR, ..)" (packet pointer globals) as PREFIX<F>.
import re,csv,sys
var,pre=sys.argv[1],sys.argv[2]
L=open(_FFX_ROOT + "/recomp/decomp/main.c",encoding="utf-8",errors="replace").read()
nm={int(r["address"],16):r["name"] for r in csv.DictReader(open(_FFX_ROOT + "/map/names.csv",encoding="utf-8"))}
sysm={int(r["address"],16):r["system"].lstrip("~") for r in csv.DictReader(open(_FFX_ROOT + "/map/systems.csv",encoding="utf-8"))}
for m in re.finditer(r"(?m)^== FUN_00([0-9a-f]{6}) @ [0-9a-f]+\n(.*?)(?=^== )",L,re.S):
    a=int(m.group(1),16); b=m.group(2)
    if a in nm or a not in sysm or b.count("\n")>40: continue
    r=re.findall(var+r" =\s+(?:\([^)]*\)\s*)?FUN_00([0-9a-f]{6})\(",b)
    if len(set(r))!=1: continue
    t=int(r[0],16)
    if t not in nm: continue
    x=re.sub(r"_w(_[0-9a-f]+)?$","",nm[t]); x=x[0].upper()+x[1:]
    print("%x|%s%s|%s|%s into the packet at %s|high"%(a,pre,x,sysm[a],nm[t],var))
