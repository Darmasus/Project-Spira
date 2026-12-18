"""Builds recomp/ffx.toml: the analyzer's config (SDK stubs, MMIO, patches) with
Ghidra's function boundaries and any kernel stubs only Ghidra recognized.

Stubs are dropped, so the game's original recompiled code runs, when:
- the runtime handler is still a TODO placeholder (it would abort), or
- the function is pure computation (libvu0 math, libm). The original code is
  exact by construction, while a host stand-in can break the calling
  convention: libvu0's _sceVu0ecossin returns results in VU0 registers, and PS2
  libm passes doubles in integer registers, or
- the function drives hardware the runtime emulates (libipu: the IPU is
  emulated at register level, and the host stand-ins wrote another game's
  addresses), or
- game code consumes the function's output directly: libgraph's
  sceGsSetDefLoadImage builds a GIF packet that FFX DMAs itself (its CLUT
  uploads), while the host stand-in wrote a private struct; its partner
  sceGsExecLoadImage has to go with it."""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import re
import sys
import tomllib
from pathlib import Path

RECOMP = Path(sys.argv[1] if len(sys.argv) > 1 else _FFX_ROOT + "/recomp")
RUNTIME_SRC = Path(sys.argv[2] if len(sys.argv) > 2
                   else _FFX_ROOT + "/tools/PS2Recomp/ps2xRuntime/src/lib")

analyzer_text = (RECOMP / "analyzer.toml").read_text(encoding="utf-8")
analyzer = tomllib.loads(analyzer_text)
ghidra = tomllib.loads((RECOMP / "config.toml").read_text(encoding="utf-8"))


def by_address(selectors):
    table = {}
    for sel in selectors:
        name, _, addr = sel.partition("@")
        table[int(addr, 16) if addr else None] = name
    return table


def todo_handlers(src_dir):
    handler = re.compile(r"void\s+(\w+)\s*\(\s*uint8_t\s*\*\s*rdram[^)]*\)\s*\{(.*?)\n    \}", re.S)
    names = set()
    for path in src_dir.rglob("*.cpp"):
        for match in handler.finditer(path.read_text(encoding="utf-8", errors="replace")):
            if "TODO_NAMED" in match.group(2) or "TODO(" in match.group(2):
                names.add(match.group(1))
    return names


analyzer_stubs = by_address(analyzer["general"]["stubs"])
ghidra_stubs = by_address(ghidra["general"]["stubs"])

conflicts = {a: (analyzer_stubs[a], n) for a, n in ghidra_stubs.items()
             if a in analyzer_stubs and analyzer_stubs[a] != n}
missing = [f"{n}@0x{a:08X}" for a, n in ghidra_stubs.items() if a not in analyzer_stubs]

for addr, (a_name, g_name) in conflicts.items():
    print(f"name conflict at 0x{addr:08X}: analyzer={a_name} ghidra={g_name} (keeping analyzer)")
print(f"analyzer stubs: {len(analyzer_stubs)}, ghidra stubs: {len(ghidra_stubs)}, "
      f"added from ghidra: {len(missing)}")

csv_path = (RECOMP / "functions.csv").as_posix()
merged = re.sub(r'(?m)^ghidra_output = ".*"$', f'ghidra_output = "{csv_path}"', analyzer_text)
if missing:
    additions = "".join(f'  "{sel}",\n' for sel in missing)
    merged = re.sub(r"(?ms)^(stubs = \[\n)", lambda m: m.group(1) + additions, merged, count=1)

PURE_COMPUTATION = re.compile(
    r"^(_?sceVu0\w+|__kernel_\w+|sin|cos|tan|atan|atan2|pow|sqrt|floor|ceil|fabs|fmod|exp|log|rand|srand)$")

EMULATED_HARDWARE = re.compile(r"^(sceIpu\w+|sceGsSetDefLoadImage|sceGsExecLoadImage)$")

todo = todo_handlers(RUNTIME_SRC)
stubs_block = re.search(r"(?ms)^stubs = \[\n(.*?)^\]", merged)
kept, dropped_todo, dropped_pure, dropped_hw = [], [], [], []
for line in stubs_block.group(1).splitlines(keepends=True):
    name = re.search(r'"([A-Za-z0-9_]+)@', line)
    if name and (name.group(1) in todo or name.group(1).lstrip("_") in todo):
        dropped_todo.append(name.group(1))
    elif name and PURE_COMPUTATION.match(name.group(1)):
        dropped_pure.append(name.group(1))
    elif name and EMULATED_HARDWARE.match(name.group(1)):
        dropped_hw.append(name.group(1))
    else:
        kept.append(line)
merged = merged[:stubs_block.start(1)] + "".join(kept) + merged[stubs_block.end(1):]
print(f"dropped {len(dropped_todo)} stubs bound to TODO runtime handlers: {', '.join(dropped_todo)}")
print(f"dropped {len(dropped_pure)} pure-computation stubs: {', '.join(dropped_pure)}")
print(f"dropped {len(dropped_hw)} stubs for emulated hardware: {', '.join(dropped_hw)}")

tomllib.loads(merged)  # fail loudly if the edit produced invalid TOML
(RECOMP / "ffx.toml").write_text(merged, encoding="utf-8")
print(f"wrote {RECOMP / 'ffx.toml'}")
