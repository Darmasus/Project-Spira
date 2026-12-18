#!/usr/bin/env bash
# Rebuilds ps2_recomp, regenerates the recompiled sources (boot ELF and every
# code module in recomp/ovl_*) and the MMI / VU0 macro test tables, syncs the runner,
# builds and runs both differential tests, then builds the runner.
# Usage: regen-and-build.sh <tag>   (logs go to recomp/*-<tag>.log)
set -u
tag=$1
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"  # the repository root
CMAKE="/c/Program Files/Microsoft Visual Studio/18/Community/Common7/IDE/CommonExtensions/Microsoft/CMake/CMake/bin/cmake.exe"
cd "$root" || exit 1
"$CMAKE" --build tools/PS2Recomp/out/build --config Release --target ps2_recomp --parallel 24 > "recomp/recomp-build-$tag.log" 2>&1 || { echo "ps2_recomp build failed"; exit 1; }
python -I scripts/map-recomp-names.py > "recomp/recomp-names-$tag.log" || { echo "map names failed"; exit 1; }
python -I scripts/map-names-table.py >> "recomp/recomp-names-$tag.log" || { echo "name table failed"; exit 1; }
python -I scripts/struct-gen.py >> "recomp/recomp-names-$tag.log" || { echo "struct headers failed"; exit 1; }
rm -rf recomp/output
./tools/PS2Recomp/out/build/ps2xRecomp/Release/ps2_recomp.exe "$(cygpath -m "$PWD/recomp/ffx.toml")" > "recomp/recomp-run-$tag.log" 2>&1 || { echo "recompile failed"; exit 1; }
# Every run-time-loaded code module (recomp/ovl_<name>, from add-code-module.sh).
for dir in recomp/ovl_*/; do
    dir=${dir%/}
    name=${dir#recomp/ovl_}
    rm -rf "$dir/output"
    ./tools/PS2Recomp/out/build/ps2xRecomp/Release/ps2_recomp.exe "$(cygpath -w "$dir/config.toml")" > "$dir/recomp.log" 2>&1 || { echo "module $name recompile failed"; exit 1; }
    python -I scripts/build-code-module.py "$dir" "$(ls "$dir"/OVL_*.elf)" "port/ffx_code_module_$name.cpp"
done
python -I scripts/mmi-test-gen.py recomp/output recomp/mmitest/mmi_cases.cpp
python -I scripts/vu0-macro-test-gen.py recomp/output recomp/vu0test/vu0_macro_cases.cpp
python -I scripts/apply-constant-hooks.py
python -I scripts/port-sync-symbols.py || { echo "port symbol sync failed"; exit 1; }
python -I scripts/sync-runner.py
cd tools/PS2Recomp || exit 1
"$CMAKE" --build out/build --config Release --target vu0_macro_test mmi_test --parallel 24 > "$root/recomp/tests-build-$tag.log" 2>&1 || { echo "test build failed"; grep -n "error C\|error LNK" "$root/recomp/tests-build-$tag.log" | head -5; exit 1; }
./out/build/ps2xRuntime/Release/mmi_test.exe 300 > "$root/recomp/mmitest/result-$tag.txt"
echo "mmi: $(tail -1 "$root/recomp/mmitest/result-$tag.txt")"
PS2X_EE_RZ=1 ./out/build/ps2xRuntime/Release/vu0_macro_test.exe 300 > "$root/recomp/vu0test/result-$tag.txt"
echo "vu0: $(tail -1 "$root/recomp/vu0test/result-$tag.txt")"
"$CMAKE" --build out/build --config Release --target ps2EntryRunner --parallel 24 > "$root/recomp/runner-build-$tag.log" 2>&1
status=$?
echo "runner exit $status"
grep -n "error C\|error LNK" "$root/recomp/runner-build-$tag.log" | head -5
exit $status
