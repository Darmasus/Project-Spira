"""Makes "Final Fantasy X.exe" (a copy of the runner) and its settings file next to it, so
the game starts by double-clicking the exe: no batch file, no console window, title
"Final Fantasy X".

    python scripts/make-game-exe.py [game folder] [--from-bat play-ffx.bat] [--runner <exe>]

The settings file ("Final Fantasy X.ini", read by the runner's main.cpp) gets
  [Game]      Elf, WorkingFolder, Log, AfterExit: what play-ffx.bat did around the game
  [Switches]  every "set PS2X_...=" / "set PGS_...=" line of the batch file
Edit the .ini to change switches; rerun this script after changing play-ffx.bat.
Also makes a desktop shortcut "Final Fantasy X" (--no-shortcut to skip).
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import argparse
import os
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(_FFX_ROOT + "")
ap = argparse.ArgumentParser()
ap.add_argument("folder", nargs="?", default=str(ROOT / "tools/PS2Recomp/out/build/ps2xRuntime/Release-user"))
ap.add_argument("--from-bat", default=str(ROOT / "play-ffx.bat"))
ap.add_argument("--runner", default=None, help="runner exe to copy (default: the folder's ps2EntryRunner.exe)")
ap.add_argument("--no-shortcut", action="store_true")
ap.add_argument("--set", action="append", default=[], help="extra or overriding switch NAME=value (repeatable)")
ap.add_argument("--game", action="append", default=[], help="override a [Game] key, e.g. Log=... (repeatable)")
args = ap.parse_args()

folder = Path(args.folder)
bat = Path(args.from_bat).read_text(encoding="utf-8", errors="replace").splitlines()
switches, elf, workdir, after = {}, None, None, None
for line in bat:
    s = line.strip()
    m = re.match(r"(?i)^set\s+((?:PS2X|PGS)_[A-Z0-9_]+)=(.*)$", s)
    if m:
        switches[m.group(1)] = m.group(2).strip()
        continue
    m = re.match(r'(?i)^cd\s+/d\s+(.+)$', s)
    if m:
        workdir = m.group(1).strip().strip('"')
    m = re.match(r'^"([^"]+ps2EntryRunner\.exe)"\s+"([^"]+)"', s)
    if m:
        elf = m.group(2)
    m = re.match(r'(?i)^call\s+"([^"]+)"', s)
    if m:
        after = m.group(1)
for kv in args.set:
    k, _, v = kv.partition("=")
    switches[k] = v
game = {"Elf": elf or str(ROOT / "extracted/SLUS_203.12"),
        "WorkingFolder": workdir or "",
        "Log": str(ROOT / "recomp/run-user-{time}.log"),
        "AfterExit": after or ""}
for kv in args.game:
    k, _, v = kv.partition("=")
    game[k] = v

runner = Path(args.runner) if args.runner else folder / "ps2EntryRunner.exe"
exe = folder / "Final Fantasy X.exe"
shutil.copy2(runner, exe)
lines = ["; Final Fantasy X: how \"Final Fantasy X.exe\" starts (scripts/make-game-exe.py, from play-ffx.bat).",
         "; [Switches] are the runtime switches (environment variables); one set in the environment wins.",
         "", "[Game]"] + [f"{k}={v}" for k, v in game.items() if v] + ["", "[Switches]"] + [f"{k}={v}" for k, v in switches.items()] + [""]
ini = exe.with_suffix(".ini")
ini.write_text("\n".join(lines), encoding="utf-8")
print(f"{exe}\n{ini}: {len(switches)} switches")

if not args.no_shortcut:
    desktop = Path(os.path.expandvars("%USERPROFILE%")) / "Desktop"
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "[Environment]::GetFolderPath('Desktop')"], capture_output=True, text=True).stdout.strip()
        if out:
            desktop = Path(out)
    except OSError:
        pass
    lnk = desktop / "Final Fantasy X.lnk"
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
          f"$s.TargetPath='{exe}';$s.WorkingDirectory='{folder}';$s.IconLocation='{exe},0';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=False)
    print(f"shortcut: {lnk}")
