#!/usr/bin/env bash
# Lists instructions: scripts/listat.sh 0x10a700:64
# Ghidra project. Usage: scripts/decompile.sh 0x2515f8 [0x...]
# Code module: GHIDRA_PROJECT=FFX_OVL_1B00000 GHIDRA_PROGRAM=OVL_1B00000.elf scripts/decompile.sh ...
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"  # the repository root
export JAVA_HOME="$(cygpath -w "$(ls -d "$ROOT"/tools/jdk-21*)")"
export PATH="$(cygpath -u "$JAVA_HOME")/bin:$PATH"

MSYS_NO_PATHCONV=1 "$ROOT/tools/ghidra_12.1.4_PUBLIC/support/analyzeHeadless.bat" \
  "$(cygpath -w "$ROOT/ghidra-project")" "${GHIDRA_PROJECT:-FFX}" \
  -process "${GHIDRA_PROGRAM:-SLUS_203.12}" -noanalysis -readOnly \
  -scriptPath "$(cygpath -w "$ROOT/scripts/ghidra")" \
  -postScript ListAt.java "$@" 2>&1 \
  | sed -n 's/^INFO  ListAt.java> //p; /^[^I]/p' \
  | sed 's/ (GhidraScript)  *$//'
