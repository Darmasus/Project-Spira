"""Turns selected immediate constants of the recompiled FFX code into run-time
values (ps2ConstantHook), so game patches such as widescreen can be switched
while the game runs. Edits recomp/output in place; safe to run repeatedly.
Run after the recompiler, before scripts/sync-runner.py (regen-and-build.sh does).

Each hook names the function file (any name with the right _0x<start> suffix), the instruction address and the 32-bit value
the instruction(s) put in the register. For a lui/ori pair the hook sits on the
ori and sets the whole value."""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import re
import sys
from pathlib import Path

OUTPUT = Path(sys.argv[1] if len(sys.argv) > 1 else _FFX_ROOT + "/recomp/output")
DECLARATION = "uint32_t ps2ConstantHook(uint32_t address, uint32_t value); // ps2_runtime.cpp\n"

# (file, address, register, 32-bit value)
HOOKS = [
    ("FUN_001a4f80_0x1a4f80.cpp", 0x1A51D0, 1, 0x3F4CCCCD),  # camera horizontal FOV scale (0.8)
    ("FUN_001196e8_0x1196e8.cpp", 0x11973C, 1, 0x43FA0000),  # culling range (500.0)
    ("FUN_00175a58_0x175a58.cpp", 0x175A64, 1, 0x44000000),  # screen width for culling (512.0)
    ("FUN_00260460_0x260460.cpp", 0x260538, 1, 0x3F800000),  # world map horizontal scale (1.0)
    ("FUN_00261e60_0x261e60.cpp", 0x261E94, 1, 0x3F800000),  # sphere grid horizontal scale (1.0)
    # Highest RAM address the per-frame pass over character model data (FUN_00160e80)
    # accepts: raised when the heap extends past 32MB (ffx_overrides.cpp, extra heap).
    ("FUN_00160e80_0x160e80.cpp", 0x160EF8, 2, 0x01FFFFFF),
    ("FUN_00160e80_0x160e80.cpp", 0x161018, 2, 0x01FFFFFF),
    ("FUN_00160e80_0x160e80.cpp", 0x161070, 4, 0x01FFFFFF),
]

def function_file(name):
    """The generated file of a function: files are named <name>_0x<start>.cpp, and the name
    follows the code map (scripts/map-recomp-names.py), so look it up by the address suffix."""
    path = OUTPUT / name
    if path.exists():
        return path
    suffix = re.search(r"_0x[0-9a-f]+\.cpp$", name).group(0)
    found = [p for p in OUTPUT.glob(f"*{suffix}") if not re.match(r"entry_[0-9a-f]{5,6}_0x", p.name)]
    if len(found) != 1:
        sys.exit(f"{name}: {len(found)} generated files end in {suffix}")
    return found[0]


for name, address, reg, value in HOOKS:
    path = function_file(name)
    name = path.name
    text = path.read_text(encoding="utf-8")
    # The instruction's comment, then its "ctx->pc = ..." line, then its code.
    comment = text.find(f"// 0x{address:x}:")
    marker = f"ctx->pc = 0x{address:x}u;\n"
    at = text.find(marker, comment) if comment >= 0 else -1
    if at < 0:
        sys.exit(f"{name}: no instruction at 0x{address:x}")
    line_start = at + len(marker)
    line_end = text.index("\n", line_start) + 1
    line = text[line_start:line_end]
    hooked = (f"    SET_GPR_S32(ctx, {reg}, (int32_t)ps2ConstantHook(0x{address:X}u, 0x{value:08X}u)); "
              f"// run-time constant (scripts/apply-constant-hooks.py)\n")
    if "ps2ConstantHook" not in line:
        if not re.match(rf"\s*SET_GPR_(S32|U64)\(ctx, {reg},", line):
            sys.exit(f"{name}: unexpected code at 0x{address:x}: {line.strip()}")
        text = text[:line_start] + hooked + text[line_end:]
    if DECLARATION not in text:
        first_function = text.index("\nvoid ")
        text = text[:first_function + 1] + DECLARATION + "\n" + text[first_function + 1:]
    path.write_text(text, encoding="utf-8")
    print(f"{name}: 0x{address:x} hooked")
