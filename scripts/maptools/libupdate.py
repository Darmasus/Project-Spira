from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# libupdate.py < rows "group6|name|note|confidence": replaces library.csv rows by group ("=" keeps the field;
# a note starting with "+" appends). Refuses names already used by another group.
import sys,csv
ROOT=_FFX_ROOT + "/map/modules/"
L=list(csv.DictReader(open(ROOT+"library.csv",encoding="utf-8")))
by={r["group"]:r for r in L}; used={r["name"]:r["group"] for r in L}
bad=0; n=0
for line in sys.stdin:
    line=line.strip().replace("\r","")
    if not line or line.startswith("#"): continue
    g,name,note,conf=(line.split("|")+["","",""])[:4]
    full=[x for x in by if x.startswith(g)]
    if len(full)!=1: print("bad group",g,len(full)); bad+=1; continue
    r=by[full[0]]
    if name not in ("=",""):
        if name in used and used[name]!=r["group"]: print("DUP NAME",name,g); bad+=1; continue
        used.pop(r["name"],None); used[name]=r["group"]; r["name"]=name
    if note.startswith("+"): r["note"]=(r["note"]+"; " if r["note"] else "")+note[1:].strip()
    elif note not in ("=",""): r["note"]=note
    if conf not in ("=",""): r["confidence"]=conf
    n+=1
if bad: print("aborted",bad); sys.exit(1)
with open(ROOT+"library.csv","w",newline="",encoding="utf-8") as f:
    w=csv.DictWriter(f,fieldnames=["group","name","note","confidence"]); w.writeheader(); w.writerows(L)
print("updated",n)
