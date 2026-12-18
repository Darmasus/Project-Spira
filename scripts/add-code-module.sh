#!/usr/bin/env bash
# Recompiles a code module FFX loads into EE RAM at run time and produces a
# runner source that registers it (see ps2xRuntime/include/runtime/ps2_code_modules.h).
#
# Usage: scripts/add-code-module.sh <ram dump> <base hex> <size hex> [entry hex] [name]
#   name      work/output name (default: the base); give one when a second module
#             loads at an address that already has one (e.g. 1b00000_ev)
#   ram dump  32 MiB EE RAM image, e.g. from PS2X_DUMP_ON_MISSING=<dir>
#   base/size where the module sits in RAM (base is also its link address)
#
# Output: recomp/ovl_<base>/ (ELF, Ghidra export, recompiler output) and
# port/ffx_code_module_<base>.cpp. Then run scripts/sync-runner.py and build.
# Calls from the module into boot-ELF code Ghidra never saw as functions are
# listed at the end; add them to recomp/extra_functions.txt and re-export the
# boot ELF (see ghidra/CreateFunctionsAt.java).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"  # the repository root
DUMP="$1"
BASE="${2#0x}"
SIZE="${3#0x}"
ENTRY="${4:-$BASE}"
ENTRY="${ENTRY#0x}"
NAME="${5:-$(echo "$BASE" | tr 'A-F' 'a-f')}"
DIR="$ROOT/recomp/ovl_$NAME"
ELF="$DIR/OVL_$(echo "$NAME" | tr 'a-f' 'A-F').elf"

export JAVA_HOME="$(cygpath -w "$(ls -d "$ROOT"/tools/jdk-21*)")"
mkdir -p "$DIR"

python -I "$ROOT/scripts/make-overlay-elf.py" "$DUMP" "$BASE" "$SIZE" "$ELF" "$ENTRY"

MSYS_NO_PATHCONV=1 "$ROOT/tools/ghidra_12.1.4_PUBLIC/support/analyzeHeadless.bat" \
  "$(cygpath -w "$ROOT/ghidra-project")" "FFX_OVL_$NAME" \
  -import "$(cygpath -w "$ELF")" -processor "r5900:LE:32:default" -overwrite \
  -scriptPath "$(cygpath -w "$ROOT/scripts/ghidra")" \
  -postScript SeedOverlayFunctions.java 32 \
  -postScript ExportPS2Functions.java "$(cygpath -w "$DIR/config.toml")" "$(cygpath -w "$DIR/functions.csv")" \
  > "$DIR/ghidra.log" 2>&1
grep "SeedOverlayFunctions.java>\|ExportPS2Functions.java>" "$DIR/ghidra.log" | sed 's/.*> //; s/ (GhidraScript).*//'

rm -rf "$DIR/output"
"$ROOT/tools/PS2Recomp/out/build/ps2xRecomp/Release/ps2_recomp.exe" "$(cygpath -w "$DIR/config.toml")" > "$DIR/recomp.log" 2>&1
grep -c "unresolved JR/JALR" "$DIR/recomp.log" | sed 's/^/unresolved JR\/JALR warnings: /'

python -I "$ROOT/scripts/build-code-module.py" "$DIR" "$ELF" "$ROOT/port/ffx_code_module_$NAME.cpp"

# Boot-ELF call targets that are not functions there yet.
python -I - "$ELF" "$ROOT/recomp/functions.csv" <<'PY'
import csv, struct, sys
data = open(sys.argv[1], "rb").read()
phoff = struct.unpack_from("<I", data, 28)[0]
_, off, base, _, size, _, _, _ = struct.unpack_from("<IIIIIIII", data, phoff)
starts = {int(r["Start"], 16) for r in csv.DictReader(open(sys.argv[2]))}
missing = set()
for i in range(0, size - 3, 4):
    word = struct.unpack_from("<I", data, off + i)[0]
    if word >> 26 in (2, 3):
        target = ((base + i) & 0xF0000000) | ((word & 0x3FFFFFF) << 2)
        if 0x100000 <= target < 0x300000 and target not in starts:
            missing.add(target)
print("boot-ELF targets without a function:", " ".join(f"0x{t:x}" for t in sorted(missing)) or "none")
PY
