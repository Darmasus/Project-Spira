from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# patnames.py: names small accessor functions by pattern (prints addnames rows).
#   BtlChrGet<off>/BtlChrSet<off>: only BtlIsChr/BtlObj calls and one field read or write
import re,csv,sys
L=open(_FFX_ROOT + "/recomp/decomp/main.c",encoding="utf-8",errors="replace").read()
names={int(r["address"],16) for r in csv.DictReader(open(_FFX_ROOT + "/map/names.csv",encoding="utf-8"))}
sysm={int(r["address"],16):r["system"].lstrip("~") for r in csv.DictReader(open(_FFX_ROOT + "/map/systems.csv",encoding="utf-8"))}
n=0
for m in re.finditer(r"(?m)^== FUN_00([0-9a-f]{6}) @ [0-9a-f]+\n(.*?)(?=^== )",L,re.S):
    a=int(m.group(1),16); b=m.group(2)
    if a in names or a not in sysm or b.count("\n")>26: continue
    calls=set(re.findall(r"FUN_00([0-9a-f]{6})\(",b))-{m.group(1)}
    if not calls:
        # player data records: (&DAT_0031b8xx + (i & 0xff) * 0x94) field reads
        r=re.search(r"return \*?\(?\w*\)?\(?&DAT_0031b([0-9a-f]{3}) \+ \(param_1 & 0xff\) \* 0x94\)?",b)
        if r and b.count("\n")<14:
            o=int("31b"+r.group(1),16)-0x31b8a8
            print("%x|PlyRecGet%x|%s|(chr): player record field +0x%x (records of 0x94 bytes at 0x31b8a8)|medium"%(a,o,sysm[a],o)); n+=1
        continue
    if not calls<= {"1b3768","1b3778"} or "1b3778" not in calls: continue
    g=re.findall(r"= \*\((\w+) \*\)\(\w+ \+ (0x[0-9a-f]+|\d+)\);",b)
    s=re.findall(r"\*\((\w+) \*\)\(\w+ \+ (0x[0-9a-f]+|\d+)\) = \(?[\w ]*\)?param_2;",b)
    if len(g)==1 and not s and "return" in b:
        t,o=g[0]; o=int(o,0); print("%x|BtlChrGet%x|%s|(slot): battle object +0x%x (%s; 0 for non-characters)|high"%(a,o,sysm[a],o,t)); n+=1
    elif len(s)==1 and not g:
        t,o=s[0]; o=int(o,0); print("%x|BtlChrSet%x|%s|(slot, v): battle object +0x%x (%s)|high"%(a,o,sysm[a],o,t)); n+=1
print(n,file=sys.stderr)
