from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# Finds tables of function pointers in the ELF data: runs of >=2 consecutive words that are function starts.
# usage: ptrtabs.py [lo hi]  -> tables containing any function in [lo,hi)
import sys, struct, csv
elf = open(_FFX_ROOT + r"/extracted/SLUS_203.12","rb").read()
phoff, = struct.unpack_from("<I", elf, 0x1c); phnum, = struct.unpack_from("<H", elf, 0x2c)
segs=[]
for i in range(phnum):
    t,off,va,pa,fs,ms = struct.unpack_from("<6I", elf, phoff+i*32)
    if t==1: segs.append((va,off,fs))
funcs={}
for r in csv.DictReader(open(_FFX_ROOT + r"/map/functions.csv",encoding="utf-8")):
    funcs[int(r["address"],16)]=r
NM={int(r["address"],16):r["name"] for r in csv.DictReader(open(_FFX_ROOT + r"/map/names.csv",encoding="utf-8")) if r["name"]}
lo,hi=(int(sys.argv[1],16),int(sys.argv[2],16)) if len(sys.argv)>2 else (0,1<<32)
CODE_END=0x2d6950
for va,off,fs in segs:
    n=fs//4
    words=struct.unpack_from("<%dI"%n, elf, off)
    i=0
    while i<n:
        if words[i] in funcs:
            j=i
            while j<n and (words[j] in funcs or words[j]==0): j+=1
            while words[j-1]==0: j-=1
            run=words[i:j]
            a=va+i*4
            if a>=CODE_END and any(lo<=w<hi for w in run) and len([w for w in run if w])>=1:
                names=[ (NM.get(w) or hex(w)) if w else "0" for w in run]
                print(hex(a), len(run), " ".join(names[:40]))
            i=j
        else: i+=1
