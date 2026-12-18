#!/usr/bin/env bash
# Imports an IOP module (IRX) into the "IOP" Ghidra project if needed and
# decompiles the functions at the given addresses (or "entry").
# Usage: scripts/decompile-irx.sh IOPSOUND.IRX entry [0x...]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"  # the repository root
MODULE="$1"; shift
export JAVA_HOME="$(cygpath -w "$(ls -d "$ROOT"/tools/jdk-21*)")"
export PATH="$(cygpath -u "$JAVA_HOME")/bin:$PATH"
HEADLESS="$ROOT/tools/ghidra_12.1.4_PUBLIC/support/analyzeHeadless.bat"
PROJECT="$(cygpath -w "$ROOT/ghidra-project")"
mkdir -p "$ROOT/ghidra-project"

if [ ! -e "$ROOT/recomp/iop-imported-$MODULE" ]; then
  MSYS_NO_PATHCONV=1 "$HEADLESS" "$PROJECT" IOP \
    -import "$(cygpath -w "$ROOT/extracted/$MODULE")" \
    -processor "MIPS:LE:32:default" -overwrite > "$ROOT/recomp/iop-import-$MODULE.log" 2>&1
  touch "$ROOT/recomp/iop-imported-$MODULE"
fi

MSYS_NO_PATHCONV=1 "$HEADLESS" "$PROJECT" IOP \
  -process "$MODULE" -noanalysis -readOnly \
  -scriptPath "$(cygpath -w "$ROOT/scripts/ghidra")" \
  -postScript DecompileAt.java "$@" 2>&1 \
  | sed -n '/DecompileAt.java> /,$p' \
  | sed 's/^INFO  DecompileAt.java> //; s/ (GhidraScript)  *$//' \
  | grep -v "^INFO  \|^    C:"
