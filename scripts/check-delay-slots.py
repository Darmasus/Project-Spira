"""Lists recompiled branches whose delay slot lies outside their function's address range.
Usage: python check-delay-slots.py <recomp output dir>"""
import re, sys
from pathlib import Path
COMMENT = re.compile(r"^\s*// 0x([0-9a-f]+): 0x([0-9a-f]+)\s+(\S+)")
RANGE = re.compile(r"^// Address: 0x([0-9a-f]+) - 0x([0-9a-f]+)")
BR = {"beq","bne","blez","bgtz","beql","bnel","blezl","bgtzl","bltz","bgez","bltzl","bgezl","bltzal","bgezal","bltzall","bgezall","j","jal","jr","jalr","b","bal","bc1t","bc1f","bc1tl","bc1fl","bc0t","bc0f","bc2t","bc2f","beqz","bnez","beqzl","bnezl","bc0tl","bc0fl","bc2tl","bc2fl"}
bad = []
for path in Path(sys.argv[1]).glob("*.cpp"):
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    rng = next((RANGE.match(l) for l in lines[:20] if RANGE.match(l)), None)
    if not rng:
        continue
    end = int(rng.group(2), 16)
    for l in lines:
        m = COMMENT.match(l)
        if m and m.group(3) in BR and "Delay Slot" not in l and int(m.group(1), 16) + 4 >= end:
            bad.append((path.name, m.group(1), m.group(3)))
for b in sorted(bad):
    print(*b)
print(len(bad), "branches whose delay slot lies outside their function's range")
