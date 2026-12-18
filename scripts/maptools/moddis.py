# moddis.py group6 [n]: disassembles the first member of a module shape (raw words with a few decoded ops)
import sys,io,contextlib,struct
g6=sys.argv[1]; n=int(sys.argv[2]) if len(sys.argv)>2 else 40
src=open("hiddenentries.py",encoding="utf-8").read()
exec(src[:src.index("tgt = collections.Counter()")])
sys.argv=["x","--count","0"]
with contextlib.redirect_stdout(io.StringIO()):
    import modreview as M
g=[x for x in M.members if x.startswith(g6)][0]
mod,addr=M.members[g][0]
raw=ft.read(first+mod); img=decompress(raw) if is_compressed(raw) else raw
size=int(M.G[g]["size"])
ws=[struct.unpack_from("<I",img,addr-0x1b00000+4*i)[0] for i in range(min(n,size//4))]
print("module %d at %x size %d"%(mod,addr,size))
print(" ; ".join(dis(w) for w in ws))
