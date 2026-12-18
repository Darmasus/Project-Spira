#!/usr/bin/env bash
# Runs the FFX runner for <secs> seconds and captures the window at the given
# times. Usage: run-shots.sh <tag> <secs> <t1> [t2 ...]
# Screenshots: recomp/shot-<tag>-<t>.png, log: recomp/run-<tag>.log.
# Extra environment (PS2X_*) is passed through to the runner.
set -u
tag=$1
secs=$2
shift 2
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"  # the repository root
bin=$root/tools/PS2Recomp/out/build/ps2xRuntime/Release
cd "$bin" || exit 1
PS2X_WINDOW_TAG="shots-$tag" PS2X_FFX_FPS=${PS2X_FFX_FPS:-1} PS2X_HIDE_DEBUG_UI=${PS2X_HIDE_DEBUG_UI:-1} \
    timeout "$secs" ./ps2EntryRunner.exe "$(cygpath -m "$root/extracted/SLUS_203.12")" > "$root/recomp/run-$tag.log" 2>&1 &
runner=$!
start=$(date +%s)
for t in "$@"; do
    while [ $(( $(date +%s) - start )) -lt "$t" ]; do
        sleep 1
    done
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$(cygpath -m "$root/scripts/screenshot-window.ps1")" \
        -TitlePart "shots-$tag" -OutFile "$(cygpath -m "$root/recomp/shot-$tag-$t.png")" > /dev/null 2>&1
done
wait "$runner"
echo "done $tag"
