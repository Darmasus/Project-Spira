from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# who.py ADDR... : every jal/j/branch/lui-pair/data word in the main ELF that references ADDR, with the owning function
import sys,struct,csv,bisect
ELF=_FFX_ROOT + r"/extracted/SLUS_203.12"
names={int(r["address"],16):r["name"] for r in csv.DictReader(open(_FFX_ROOT + r"/map/names.csv",encoding="utf-8")) if r["name"]}
starts=sorted(int(r["address"],16) for r in csv.DictReader(open(_FFX_ROOT + r"/map/functions.csv",encoding="utf-8")))
def own(pc):
    i=bisect.bisect_right(starts,pc)-1; a=starts[i]; return "%s+%x"%(names.get(a,"FUN_%06x"%a),pc-a)
elf=open(ELF,"rb").read()
phoff,phnum=struct.unpack_from("<I",elf,0x1c)[0],struct.unpack_from("<H",elf,0x2c)[0]
want={int(x,16) for x in sys.argv[1:]}
for i in range(phnum):
    t,off,va,_,fs,_,_,_=struct.unpack_from("<8I",elf,phoff+32*i)
    if t!=1: continue
    n=fs//4; ws=struct.unpack_from("<%dI"%n,elf,off); lui={}
    for k,w in enumerate(ws):
        pc=va+4*k; op=w>>26
        if w in want: print("%x data word at %06x %s"%(w,pc,own(pc) if 0x100000<=pc<0x2fd55c else ""))
        if not 0x100000<=pc<0x2fd55c: continue
        if op in (2,3):
            t2=(w&0x3ffffff)<<2
            if t2 in want: print("%x %s at %06x in %s"%(t2,"jal" if op==3 else "j",pc,own(pc)))
        if op==0xf: lui[(w>>16)&31]=(w&0xffff,k)
        elif op in (9,0xd):
            rs=(w>>21)&31
            if rs in lui and k-lui[rs][1]<=24:
                lo=w&0xffff; lo=lo-0x10000 if op==9 and lo&0x8000 else lo
                t2=((lui[rs][0]<<16)+lo)&0xffffffff
                if t2 in want: print("%x address built at %06x in %s"%(t2,pc,own(pc)))
