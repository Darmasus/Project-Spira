#!/usr/bin/env bash
# Lists references to addresses or lo:hi ranges.
# Usage: scripts/xrefs.sh 0x76e988:0x76ea48
# IOP module: GHIDRA_PROJECT=IOP GHIDRA_PROGRAM=IOPSOUND.IRX scripts/xrefs.sh ...
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"  # the repository root
export JAVA_HOME="$(cygpath -w "$(ls -d "$ROOT"/tools/jdk-21*)")"
export PATH="$(cygpath -u "$JAVA_HOME")/bin:$PATH"

MSYS_NO_PATHCONV=1 "$ROOT/tools/ghidra_12.1.4_PUBLIC/support/analyzeHeadless.bat" \
  "$(cygpath -w "$ROOT/ghidra-project")" "${GHIDRA_PROJECT:-FFX}" \
  -process "${GHIDRA_PROGRAM:-SLUS_203.12}" -noanalysis -readOnly \
  -scriptPath "$(cygpath -w "$ROOT/scripts/ghidra")" \
  -postScript XrefsTo.java "$@" 2>&1 \
  | sed -n 's/^INFO  XrefsTo.java> //p; /^[^I]/p' \
  | sed 's/ (GhidraScript)  *$//'
