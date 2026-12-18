# modcluster.py [--role REGEX] [--conf auto] [--full K] [-n N]: clusters library shapes by a normalized
# decompile (addresses, numbers and local names replaced) and prints each cluster with one full body.
import sys,re,io,contextlib,collections
args=sys.argv[1:]
def opt(k,d,cast=str):
    global args
    if k in args: i=args.index(k); v=cast(args[i+1]); args=args[:i]+args[i+2:]; return v
    return d
role=opt("--role",None); conf=opt("--conf","auto"); full=opt("--full",400,int); N=opt("-n",60,int); pre=opt("--prefix",160,int)
sys.argv=["x","--count","0"]
with contextlib.redirect_stdout(io.StringIO()):
    import modreview as M
DECL=M.DECL
def text(g):
    for n,a in M.members[g]:
        b=M.body(n,a)
        if b:
            lines=[l.strip() for l in b.splitlines()]
            lines=[l for l in lines if l and not l.startswith("callers") and l not in "{}" and not l.startswith("/*") and not DECL.match(l)]
            if lines and "(" in lines[0] and not lines[0].endswith(";"): lines=lines[1:]
            code=" ".join(lines)
            code=re.sub(r"(?:FUN|func)_(?:0x)?00([0-9a-f]{6})\b",lambda m:M.names.get(int(m.group(1),16),"FUN_"+m.group(1)),code)
            code=re.sub(r"(?:FUN|func)_(?:0x)?(01[0-9a-f]{6})\b",lambda m:M.label(n,int(m.group(1),16)),code)
            return code
    return ""
def norm(c):
    c=re.sub(r"\b(?:DAT|PTR|UNK|LAB)_[0-9a-f_A-Z]+","D",c)
    c=re.sub(r"\b[A-Za-z0-9]+_(?:Use)?[A-Za-z0-9]+_[0-9a-f]{4}\b","F",c)
    c=re.sub(r"0x[0-9a-f]+|\b\d+(\.\d+)?(e-?\d+)?\b","N",c)
    c=re.sub(r"\b[a-z]{1,2}(?:Var|Stack|Stack_)[A-Za-z0-9_]*\b|\b(?:param_\d+|W|T)\b","v",c)
    return c
sel=[r for r in M.L if r["confidence"]==conf and (not role or re.search(role,r["name"]))]
cl=collections.defaultdict(list); body={}
for r in sel:
    t=text(r["group"]); body[r["group"]]=t
    cl[norm(t)[:pre]].append(r)
items=sorted(cl.items(),key=lambda kv:-len(kv[1]))
print("# %d shapes in %d clusters"%(len(sel),len(items)))
import json, os
json.dump([[r["group"] for r in rs] for k,rs in items],open(os.environ.get("TMPDIR", "/tmp") + "/clusters.json","w"))
for i,(k,rs) in enumerate(items[:N]):
    r=rs[0]
    print("@@ C%d %dx sizes %s | %s"%(i,len(rs),",".join(sorted(set(M.G[x["group"]]["size"] for x in rs)))[:60]," ".join(x["group"][:6] for x in rs)[:300]))
    print("   e.g. %s | %s"%(r["name"],r["note"][:100]))
    print("   "+body[r["group"]][:full])
