from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# modsum.py <module number> [-l N] : per function of recomp/modules/mod_N/mod_N.c: address, size guess, callers,
# calls into the main program (our names) and inside the module, strings used, compact body
import sys,re,csv,struct,bisect
a=sys.argv[1:]; lim=400
if "-l" in a: i=a.index("-l"); lim=int(a[i+1]); a=a[:i]+a[i+2:]
N=a[0]; D=_FFX_ROOT + "/recomp/modules/mod_%s/"%N
names={int(r["address"],16):r["name"] for r in csv.DictReader(open(_FFX_ROOT + "/map/names.csv",encoding="utf-8")) if r["name"]}
for r in csv.DictReader(open(_FFX_ROOT + "/map/modules/main-entries.csv",encoding="utf-8")): names[int(r["address"],16)]=r["name"]
import os
lib={r["group"]:r["name"] for r in csv.DictReader(open(_FFX_ROOT + "/map/modules/library.csv",encoding="utf-8"))}
grp={int(r["address"],16):r["group"] for r in csv.DictReader(open(_FFX_ROOT + "/map/modules/functions.csv",encoding="utf-8")) if r["module"]==sys.argv[1].split()[0] or r["module"]==[x for x in sys.argv[1:] if not x.startswith("-")][0]}
def mname(a): g=grp.get(a); return (lib.get(g) or ("g:"+g[:6])) if g else "m%x"%a
img=open(D+"mod_%s.bin"%N,"rb").read(); B=0x1b00000
def cstr(addr):
    o=addr-B
    if 0<=o<len(img):
        e=img.find(b"\0",o)
        s=img[o:e]
        if 3<=len(s)<80 and all(32<=c<127 for c in s): return s.decode()
    return None
txt=open(D+"mod_%s.c"%N,encoding="utf-8",errors="replace").read()
funcs=re.split(r"(?m)^== ",txt)[1:]
for f in funcs:
    head,_,body=f.partition("\n")
    nm,at=head.split(" @ "); at=int(at,16)
    cl=re.search(r"callers:(.*)",body); cl=cl.group(1).split() if cl else []
    callees=sorted(set(int(x,16) for x in re.findall(r"FUN_([0-9a-f]{8})\s*\(",body)))
    mainc=[names.get(c,"FUN_%x"%c) for c in callees if c<B]
    modc=[mname(c) for c in callees if c>=B]
    strs=[s for s in (cstr(int(x,16)) for x in re.findall(r"0x(1b[0-9a-f]{5})",body)) if s]
    code=" ".join(l.strip() for l in body.splitlines() if l.strip() and not l.startswith("   callers") and l.strip() not in "{}")
    code=re.sub(r"(?:FUN|func)_(?:0x)?00([0-9a-f]{6})",lambda m:names.get(int(m.group(1),16),"FUN_"+m.group(1)),code)
    code=re.sub(r"(?:FUN|func)_(?:0x)?(01[0-9a-f]{6})",lambda m:mname(int(m.group(1),16)),code)
    if "--unnamed" in sys.argv and grp.get(at) in lib: continue
    print("### %x %s [%s] | callers %s\n  main: %s\n  mod: %s\n  str: %s\n  %s"%(at,nm,mname(at),",".join(cl[:6]),", ".join(mainc),", ".join(modc),strs,code[:lim]))
