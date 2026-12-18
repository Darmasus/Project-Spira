from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# libadd.py < rows "group6|name|note|confidence": appends shape names to map/modules/library.csv.
# group may be the 6-char prefix; names that clash get a _<group6> suffix.
import sys,csv
ROOT=_FFX_ROOT + "/map/modules/"
G=[r["group"] for r in csv.DictReader(open(ROOT+"groups.csv",encoding="utf-8"))]
L=list(csv.DictReader(open(ROOT+"library.csv",encoding="utf-8")))
have={r["group"] for r in L}; used={r["name"] for r in L}
add=[]
for line in sys.stdin:
    line=line.strip()
    if not line or line.startswith("#"): continue
    g,n,note,conf=(line.split("|")+["",""])[:4]
    full=[x for x in G if x.startswith(g)]
    if len(full)!=1: print("bad group",g,len(full)); continue
    g=full[0]
    if g in have: print("already",g,n); continue
    if n in used: n=n+"_"+g[:6]
    used.add(n); have.add(g); add.append({"group":g,"name":n,"note":note,"confidence":conf or "low"})
with open(ROOT+"library.csv","a",newline="",encoding="utf-8") as f:
    w=csv.DictWriter(f,fieldnames=["group","name","note","confidence"])
    for r in add: w.writerow(r)
print("added",len(add),"library now",len(L)+len(add))
