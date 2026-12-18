#!/usr/bin/env bash
# Imports the FFX boot ELF into a headless Ghidra project, runs auto-analysis
# with the Emotion Engine extension, and exports PS2Recomp's TOML + CSV map.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"  # the repository root
export JAVA_HOME="$(cygpath -w "$(ls -d "$ROOT"/tools/jdk-21*)")"
export PATH="$(cygpath -u "$JAVA_HOME")/bin:$PATH"
GHIDRA="$ROOT/tools/ghidra_12.1.4_PUBLIC"
SCRIPTS="$ROOT/tools/PS2Recomp/ps2xRecomp/tools/ghidra"
ELF="$ROOT/extracted/SLUS_203.12"
OUT="$ROOT/recomp"

mkdir -p "$OUT" "$ROOT/ghidra-project"

MSYS_NO_PATHCONV=1 "$GHIDRA/support/analyzeHeadless.bat" \
  "$(cygpath -w "$ROOT/ghidra-project")" FFX \
  -import "$(cygpath -w "$ELF")" \
  -processor "r5900:LE:32:default" \
  -overwrite \
  -scriptPath "$(cygpath -w "$SCRIPTS")" \
  -postScript ExportPS2Functions.java \
    "$(cygpath -w "$OUT/config.toml")" \
    "$(cygpath -w "$OUT/functions.csv")" \
  -log "$(cygpath -w "$OUT/ghidra-analysis.log")" \
  -scriptlog "$(cygpath -w "$OUT/ghidra-script.log")"
