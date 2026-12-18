from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
import sys
sys.path.insert(0,_FFX_ROOT + r"/scripts/maptools")
a=sys.argv[1:]; lim=600
if "-l" in a: i=a.index("-l"); lim=int(a[i+1]); a=a[:i]+a[i+2:]
sys.argv=[sys.argv[0]]
import natsum_core as c
for x in a:
    x=int(x.replace("FUN_",""),16)
    print("%06x %s |"%(x,c.names.get(x,"")), c.compact(x,lim))
