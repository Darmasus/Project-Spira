from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# patfield.py: names one-call field accessors "v = F(..); return *(v + off);" as <F>Get<off> / <F>Ptr<off> / <F>Set<off>.
import re,csv,sys
L=open(_FFX_ROOT + "/recomp/decomp/main.c",encoding="utf-8",errors="replace").read()
nm={int(r["address"],16):r["name"] for r in csv.DictReader(open(_FFX_ROOT + "/map/names.csv",encoding="utf-8"))}
sysm={int(r["address"],16):r["system"].lstrip("~") for r in csv.DictReader(open(_FFX_ROOT + "/map/systems.csv",encoding="utf-8"))}
GET=set(sys.argv[1:])  # allowed getter names
n=0
for m in re.finditer(r"(?m)^== FUN_00([0-9a-f]{6}) @ [0-9a-f]+\n(.*?)(?=^== )",L,re.S):
    a=int(m.group(1),16); b=m.group(2)
    if a in nm or a not in sysm: continue
    body=b.split("{",1)[1] if "{" in b else ""
    st=[s.strip() for s in body.replace("\n"," ").split(";") if s.strip() and s.strip()!="}"]
    st=[s for s in st if not re.match(r"^(undefined\d?|int|uint|long|ulong|char|byte|short|ushort|bool)\b",s)]
    calls=re.findall(r"FUN_00([0-9a-f]{6})\(",body)
    if len(calls)!=1 or len(st)>3: continue
    t=int(calls[0],16); f=nm.get(t)
    if not f or f not in GET: continue
    g=re.search(r"return \*\((?:\w+ \*)?\)?\(?\w+ \+ (0x[0-9a-f]+|\d+)\)?;",body) or re.search(r"return \*\(\w+ \*\)\(\w+ \+ (0x[0-9a-f]+|\d+)\)",body)
    p=re.search(r"return \w+ \+ (0x[0-9a-f]+|\d+);",body)
    s=re.search(r"\*\((?:\w+ \*)?\)?\(?\w+ \+ (0x[0-9a-f]+|\d+)\)? = \(?\w*\)?param_\d;",body)
    if g and not s: k,o="Get",int(g.group(1),0)
    elif p and not s: k,o="Ptr",int(p.group(1),0)
    elif s and not re.search(r"return \*",body): k,o="Set",int(s.group(1),0)
    else: continue
    print("%x|%s%s%x|%s|%s field +0x%x (%s)|high"%(a,f,k,o,sysm[a],f,o,{"Get":"read","Ptr":"address","Set":"write"}[k])); n+=1
print(n,file=sys.stderr)
