from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# hidsum.py file.c mods.json [-l N] [--from K --count C]: compact bodies of a scratch decompile, most-used first
import sys,re,csv,json
a=sys.argv[1:]; lim=300; frm=0; cnt=400
if "-l" in a: i=a.index("-l"); lim=int(a[i+1]); del a[i:i+2]
if "--from" in a: i=a.index("--from"); frm=int(a[i+1]); del a[i:i+2]
if "--count" in a: i=a.index("--count"); cnt=int(a[i+1]); del a[i:i+2]
names={int(r["address"],16):r["name"] for r in csv.DictReader(open(_FFX_ROOT + "/map/names.csv",encoding="utf-8")) if r["name"]}
for r in csv.DictReader(open(_FFX_ROOT + "/map/modules/main-entries.csv",encoding="utf-8")): names[int(r["address"],16)]=r["name"]
mods=json.load(open(a[1]))
parts={}
for p in re.split(r"(?m)^== ",open(a[0],encoding="utf-8",errors="replace").read())[1:]:
    head,_,b=p.partition("\n"); parts[int(head.split(" @ ")[1],16)]=b
order=sorted(parts,key=lambda x:-mods.get("%x"%x,0))
for x in order[frm:frm+cnt]:
    b=parts[x]
    code=" ".join(l.strip() for l in b.splitlines() if l.strip() and not l.lstrip().startswith("callers") and l.strip() not in "{}")
    code=re.sub(r"(?:FUN|func)_(?:0x)?00([0-9a-f]{6})\b",lambda m:names.get(int(m.group(1),16),"FUN_"+m.group(1)),code)
    code=re.sub(r"undefined[0-9]* ","",code); code=re.sub(r"auVar[0-9]* \[16\];","",code); code=re.sub(r"\s+"," ",code)
    print("%x %dm | %s"%(x,mods.get("%x"%x,0),code[:lim]))
