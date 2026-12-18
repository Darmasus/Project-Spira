from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# patimm.py: names packet wrappers "DAT_006470b0 = X(DAT_006470b0, ..); ImmPacketFlushIfFull();" as Imm<X>.
import re,csv,sys
L=open(_FFX_ROOT + "/recomp/decomp/main.c",encoding="utf-8",errors="replace").read()
nm={int(r["address"],16):r["name"] for r in csv.DictReader(open(_FFX_ROOT + "/map/names.csv",encoding="utf-8"))}
sysm={int(r["address"],16):r["system"].lstrip("~") for r in csv.DictReader(open(_FFX_ROOT + "/map/systems.csv",encoding="utf-8"))}
used=set(nm.values()); n=0
for m in re.finditer(r"(?m)^== FUN_00([0-9a-f]{6}) @ [0-9a-f]+\n(.*?)(?=^== )",L,re.S):
    a=int(m.group(1),16); b=m.group(2)
    if a in nm or a not in sysm or b.count("\n")>16: continue
    r=re.search(r"DAT_006470b0 = FUN_00([0-9a-f]{6})\(DAT_006470b0",b)
    if not r or "FUN_001f6b38(" not in b and "ImmPacketFlushIfFull" not in b and "FUN_0" not in b: continue
    t=int(r.group(1),16)
    if t not in nm: continue
    x=nm[t]; base="Imm"+x[0].upper()+x[1:]
    print("%x|%s|%s|packet wrapper: %s into the current packet, then flushes when full|high"%(a,base,sysm[a],x)); n+=1
print(n,file=sys.stderr)
