# confup.py CONF addr... [-- CONF2 addr...]: prints "addr|=|=|=|CONF" update rows (pipe into addnames.py --update)
import sys
conf=None
for x in sys.argv[1:]:
    if x in ("medium","high"): conf=x; continue
    print("%s|=|=|=|%s"%(x,conf))
