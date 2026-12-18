#!/usr/bin/env bash
# Decompiles one scene (effect) code module from the disc.
#   scripts/decompile-module.sh <module number> [extra function start ... | @file]
# Extra starts: entry points the game calls that the analysis folds into another function
# (e.g. the call targets a coverage run recorded in map/coverage/*.calls); "@file" reads them
# from a file. --starts uses the function starts of map/modules/functions.csv (module-funcs.py),
# so the decompile's functions match the shape groups. Tail jumps into the boot executable are
# made call-and-return (ghidra/FixTailJumps.java). Ghidra runs at below-normal priority.
# Writes recomp/modules/mod_<N>/ : mod_<N>.bin, MOD_<N>.elf, ghidra.log and mod_<N>.c (every
# function's C, headed "== <name> @ <entry>" with its callers, like recomp/decomp/main.c).
# The Ghidra project is ghidra-project/FFX_MOD_<N>.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"  # the repository root
N="$1"; shift
DIR="$ROOT/recomp/modules/mod_$N"
mkdir -p "$DIR"
if [ "${1:-}" = "--starts" ]; then
  shift
  python -I - "$N" "$ROOT/map/modules/functions.csv" "$DIR/starts.txt" <<'PY'
import csv, sys
n = sys.argv[1]
rows = [r["address"] for r in csv.DictReader(open(sys.argv[2], encoding="utf-8")) if r["module"] == n]
open(sys.argv[3], "w").write("\n".join(rows) + "\n")
PY
  set -- "@$(cygpath -w "$DIR/starts.txt")" "$@"
fi
EXTRA="$*"
export JAVA_HOME="$(cygpath -w "$(ls -d "$ROOT"/tools/jdk-21*)")"
export PATH="$(cygpath -u "$JAVA_HOME")/bin:$PATH"
python -I "$ROOT/scripts/module-elf.py" "$N" "$DIR"
MSYS_NO_PATHCONV=1 cmd /c start "" /belownormal /wait /b "$(cygpath -w "$ROOT/tools/ghidra_12.1.4_PUBLIC/support/analyzeHeadless.bat")" \
  "$(cygpath -w "$ROOT/ghidra-project")" "FFX_MOD_$N" \
  -import "$(cygpath -w "$DIR/MOD_$N.elf")" -processor "r5900:LE:32:default" -overwrite \
  -scriptPath "$(cygpath -w "$ROOT/scripts/ghidra")" \
  -postScript SeedOverlayFunctions.java 32 \
  ${EXTRA:+-postScript CreateFunctionsAt.java $EXTRA} \
  -postScript FixTailJumps.java \
  -postScript DecompileAll.java "$(cygpath -w "$DIR/mod_$N.c")" \
  < /dev/null > "$DIR/ghidra.log" 2>&1
grep "SeedOverlayFunctions.java>\|CreateFunctionsAt.java>\|FixTailJumps.java>\|DecompileAll.java>" "$DIR/ghidra.log" | sed 's/.*> //; s/ (GhidraScript).*//'
grep -c "^== " "$DIR/mod_$N.c" | sed 's/^/functions: /'
