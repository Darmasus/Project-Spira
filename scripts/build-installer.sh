#!/usr/bin/env bash
# Builds the Final Fantasy X installer from the current Release build.
#   scripts/build-installer.sh [version]
# 1. scripts/package-install.py refreshes install/Final Fantasy X (exe, DLLs, saves, README)
#    - data/ must already exist (scripts/install-data.py <iso> "install/Final Fantasy X/data")
# 2. Inno Setup (per-user install: winget install JRSoftware.InnoSetup --scope user)
#    compiles scripts/installer/ffx.iss to install/setup.
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
iscc="${LOCALAPPDATA:-$HOME/AppData/Local}/Programs/Inno Setup 6/ISCC.exe"
[ -x "$iscc" ] || iscc="/c/Program Files (x86)/Inno Setup 6/ISCC.exe"
version="${1:-$(date +%Y.%m.%d)}"

python -I "$root/scripts/package-install.py"
"$iscc" //Q "//DAppVersion=$version" "$(cygpath -w "$root/scripts/installer/ffx.iss")"
ls -la "$root/install/setup"
