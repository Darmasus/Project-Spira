# Contributing

Thanks for helping. Bug reports, fixes, map work (names, structures, notes) and new options are
all welcome.

## The one rule: nothing from the game

Never commit anything that comes from the game or is generated from it. That covers:

- disc images, `SLUS_203.12`, IRX modules, the game's files, memory cards and saves;
- recompiled code (`recomp/output`, `port/ffx_code_module_*.cpp`, `port/ffx_interp_ops_*.cpp`,
  `port/ffx_vu1_programs.cpp`, the IOP code in `tools/PS2Recomp`), and decompiler output;
- screenshots, captures, sound, textures and models;
- the game's text: dialogue, item, place and character names in bulk. Short labels in notes are
  fine.

`.gitignore` already covers what `build.py` writes. If you're unsure about a file, ask in an
issue first.

## Where things go

- **FFX-specific runtime code:** `port/ffx_overrides.cpp`. Hooks use `ffxHook(runtime, "Name", fn)`
  with names from the code map. See `map/MODDING.md`.
- **Changes to PS2Recomp or paraLLEl-GS:** make them in `tools/PS2Recomp` or `tools/parallel-gs`
  after a build, then run `python scripts/make-patches.py` to update `port/patches`. Commit the
  patch, not the upstream tree.
- **Code map:** `map/curated.csv` holds the hand-made names; give each a confidence level and the
  evidence for it. The other map files are rebuilt from it with `scripts/map-evnative.py`, then
  `scripts/map-curated.py`, then `scripts/map-inventory.py`. These read a Ghidra decompile of your
  own `SLUS_203.12` (`scripts/decompile.sh`; it stays on your PC). Building the game needs
  neither Ghidra nor the decompile.
- **Structures:** `map/structs/*.csv`. `python scripts/struct-gen.py` regenerates
  `port/ffx_structs.h`.

## Testing a change

`python build.py --iso <your disc> --from runner` rebuilds the game after a change to `port/`, the
runtime or the patches. If you changed the recompiler or the map names, use `--from recompile`.
Test with copies of your saves, not the originals.

## Licence

Contributions are accepted under the GNU General Public License v3.0, the project's licence.
