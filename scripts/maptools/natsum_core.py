from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# compact summaries of native functions: python natsum.py [--all] [ids...]  (default: unnamed ids)
import csv,re,sys,collections,importlib.util
spec=importlib.util.spec_from_file_location("ms",_FFX_ROOT + "/scripts/map-show.py"); ms=importlib.util.module_from_spec(spec); spec.loader.exec_module(ms)
R=_FFX_ROOT + "/map/"
nn={r["id"]:r for r in csv.DictReader(open(R+"native-names.csv",encoding="utf-8"))}
ev=collections.defaultdict(dict)
for r in csv.DictReader(open(R+"event-native.csv")): ev[r["id"]][r["role"]]=int(r["function"],16)
names={int(r["address"],16):r["name"] for r in csv.DictReader(open(R+"names.csv",encoding="utf-8")) if r["name"]}
idx=ms.load_index(); elf,segs=ms.load_elf()

def compact(addr,lim=900):
    if addr not in idx: return "?"
    b=ms.body(addr,idx,300)
    b=[l.strip() for l in b[3:] if l.strip() not in ("{","}","return;")]
    s=" ".join(ms.annotate(l,names,elf,segs) for l in b)
    s=re.sub(r"\((?:undefined\d?|int|uint|float|short|ushort|byte|char|code) \*\)","",s)
    s=re.sub(r"\((?:int|uint|long|ulong)\)","",s)
    s=re.sub(r"\bparam_1\b","W",s); s=re.sub(r"\bparam_3\b","T",s); s=s.replace("(W,T)","()")
    return s[:lim]+(" ..." if len(s)>lim else "")
