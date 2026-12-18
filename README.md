# Project Spira: Final Fantasy X, natively on PC

A Windows build of **Final Fantasy X** (PlayStation 2, USA, SLUS-20312) made by *static
recompilation*. The game's own MIPS code is translated into C++ and compiled into a normal
Windows program. Its graphics run on your graphics card through Vulkan.

**This repository contains no part of the game.** You build the game yourself from your own
disc. Every file made from the game is generated on your PC by `build.py` and never leaves it.

What you get, compared with the PS2:

- up to 4x the PS2's resolution (F5);
- 16:9 widescreen with a wider view (F8);
- frame interpolation: 60 fps, or 120 fps on a 120 Hz display (F7, `PS2X_INTERP_FRAMES`);
- enhanced lighting (F3) and PC-quality audio resampling (F6);
- the detailed cutscene character models everywhere;
- Xbox, DualShock and DualSense controllers, plus keyboard;
- cutscene and movie skip, fast forward, and 2x/4x speed (F2);
- an options panel (F10, or L3 on a controller) with optional assists: random encounters
  off, always-full Overdrive, HP/MP always full, double or quadruple AP and Gil, and an
  enemy info overlay.

## What you need

- **Your own copy of Final Fantasy X for PS2, USA release (SLUS-20312)**, as a disc image
  (`.iso`) you made from your own disc. Other regions and the International or HD versions
  will not work: the build checks the game's main program and stops if it doesn't match.
- Windows 10 or 11, 64-bit.
- A graphics card with Vulkan 1.1 and current drivers (NVIDIA GTX 900 / AMD RX 400 / Intel Arc
  or newer).
- [Visual Studio 2022 or newer](https://visualstudio.microsoft.com/), or its free Build Tools,
  with the **Desktop development with C++** workload.
- [Python 3.10+](https://www.python.org/downloads/) and [Git](https://git-scm.com/download/win).
- About 40 GB of free disk space while building, and an internet connection: the build downloads
  PS2Recomp, paraLLEl-GS and their libraries.

## Building

```
git clone https://github.com/Darmasus/Project-Spira.git
cd Project-Spira
python build.py --iso "D:\Games\Final Fantasy X (USA).iso"
```

The first build takes about an hour, most of it compiling about 42,000 generated C++ files.
The result is a `Final Fantasy X` folder containing `Final Fantasy X.exe`. You can move that
folder anywhere.

Steps you can run on their own (`python build.py --list` shows them all):

| Step | What it does |
|---|---|
| `fetch`, `patch` | gets PS2Recomp and paraLLEl-GS at the tested commits and applies `port/patches` |
| `extract` | reads the disc: boot files, the game's files, the main program (checked) |
| `tools`, `recompile` | builds the recompiler, then translates the main program to C++ |
| `modules`, `interp`, `vu1`, `iop` | the code that is loaded at run time, the VU1 microcode and the sound processor's code, all from your disc |
| `runner`, `bridge` | compiles the game and the Vulkan renderer |
| `package` | puts the program, its libraries and the game data together |

Each step logs to `build\logs\<step>.log`. Steps that already finished are skipped when you run
the build again; use `--from <step>` to redo from a step.

## Playing

Start `Final Fantasy X.exe`.

| Keyboard | PS2 |  | Keyboard | PS2 |
|---|---|---|---|---|
| Arrows / WASD | D-pad | | Enter | Start |
| X / Space | Cross | | Backspace | Select |
| C / Esc | Circle | | Q / E | L1 / R1 |
| Z | Square | | Left / Right Shift | L2 / R2 |
| V | Triangle | | | |

| Key | |
|---|---|
| F2 | speed: 1x / 2x / 4x |
| F3 | lighting: enhanced / stronger / original |
| F4 | replacement textures on / off (when a texture pack is installed) |
| F5 | resolution: 2x / 3x / 4x the PS2's, or the PS2's own (starts at 3x) |
| F6 | audio: PC quality / exactly like the PS2 |
| F7 | motion smoothing (frame interpolation) on / off |
| F8 | widescreen 16:9 / original 4:3 |
| F10 (L3) | options panel |
| Tab (hold) | fast forward |
| F11, Alt+Enter | fullscreen |

**Skipping a cutscene or movie:** press Start (the game pauses), then Select. The scene plays
out at full speed behind a black screen, and you get control back where it ends.

**Your files:** saves and settings are in `Documents\My Games\Final Fantasy X` (`Saves\mc0` is
memory card 1, `Saves\mc1` is memory card 2). The log is
`%LOCALAPPDATA%\Final Fantasy X\logs\game.log`; please attach it when you report a problem.
Switches not covered by the in-game settings are in `Final Fantasy X.ini`, next to the exe.

## What's in this repository

| Folder | |
|---|---|
| `build.py` | the whole build, from disc image to game folder |
| `port/` | the FFX-specific code: game hooks, options, native rewrites of hot functions, struct headers; `port/patches` holds our changes to PS2Recomp and paraLLEl-GS |
| `map/` | a map of the game's code: names, call graph, structures and systems for every function in the main program and its run-time modules (see `map/MAP.md`, `map/MODDING.md`) |
| `scripts/` | the generators `build.py` runs, plus the tools used to make the map |
| `tools/pgs-bridge/` | the Vulkan renderer bridge (built as `ps2x_pgs.dll`) |
| `recomp/` | recompiler settings and function lists |

## Please don't share your build

Your `Final Fantasy X` folder, and everything else `build.py` generates, contains the game's
code and data. Keep it to yourself: don't upload it, and don't commit it here. `.gitignore`
already keeps the generated files out of git.

## Licence

This project is licensed under the GNU General Public License v3.0 (`LICENSE`), the same licence
as PS2Recomp, which it builds on. The renderer, paraLLEl-GS, is LGPL-3.0 and kept in its own
library. See `THIRD_PARTY.md` for all components and credits.

This is a fan project, not affiliated with or endorsed by Square Enix or Sony Interactive
Entertainment. FINAL FANTASY is a registered trademark of Square Enix Holdings Co., Ltd.
PlayStation is a registered trademark of Sony Interactive Entertainment Inc.
