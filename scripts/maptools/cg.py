from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# call graph from main.c "callers:" lines; reach(roots) = functions reachable only through the roots' subtree
import re,csv,collections,pickle,os
P=os.path.join(os.path.dirname(os.path.abspath(__file__)),"cg.pkl")
if os.path.exists(P):
    callers,callees=pickle.load(open(P,"rb"))
else:
    callers={};callees=collections.defaultdict(set)
    cur=None
    for line in open(_FFX_ROOT + r"/recomp/decomp/main.c","rb"):
        if line.startswith(b"== "):
            cur=int(line.split()[3],16)
        elif cur is not None and line.startswith(b"   callers:"):
            cs=[int(x,16) for x in line.split()[1:]]
            callers[cur]=set(cs)
            for c in cs: callees[c].add(cur)
            cur=None
    callees=dict(callees)
    pickle.dump((callers,callees),open(P,"wb"))
rows={int(r["address"],16):r for r in csv.DictReader(open(_FFX_ROOT + r"/map/functions.csv",encoding="utf-8"))}
names={}
for r in csv.DictReader(open(_FFX_ROOT + r"/map/names.csv",encoding="utf-8")):
    names[int(r["address"],16)]=r["name"]
def nm(a): return names.get(a) or "FUN_%08x"%a
def own(roots, maxcallers=1000):
    """functions reachable from roots whose every caller is inside the set (exclusive subtree)"""
    s=set(roots); changed=True
    reach=set(roots); stack=list(roots)
    while stack:
        a=stack.pop()
        for c in callees.get(a,()):
            if c not in reach: reach.add(c); stack.append(c)
    excl=set(roots)
    changed=True
    while changed:
        changed=False
        for a in reach-excl:
            cs=callers.get(a,set())
            if cs and cs<=excl: excl.add(a); changed=True
    shared=reach-excl
    return excl, shared
