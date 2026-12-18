# dis.py addr[:n] ... : MIPS disassembly of the main program from an address (names substituted)
import sys
src = open(__file__.replace("dis.py", "hiddenentries.py"), encoding="utf-8").read()
exec(src[:src.index("mods = list(")])
import bisect
for arg in sys.argv[1:]:
    a, _, n = arg.partition(":"); a = int(a, 16); n = int(n or 12)
    c = starts[bisect.bisect_right(starts, a) - 1]
    print("%x (in %x %s+%#x): %s" % (a, c, by[c]["name"], a - c, " ; ".join(dis(word(a + 4 * i)) for i in range(n))))
