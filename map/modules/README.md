# Scene (effect) code modules

Disc folder 0x11 holds 579 run-time code modules (398 MB, mostly effect data). Each is a visual
effect with its own code, started **by number**: `ModuleLoad` (`0x1cd490`) picks the file through
`MagicListEntry 0x1cbba8` (the kernel `magic_list` table at `*0x3141a0`), reads it to
`0x1B00000`, starts the overlay effect system (`op_ovl_effect_init`) and calls the module's
leading entry table: word 0 Start (with a completion id the effect sends back when done;
`ModuleLoaderStep 0x1cd670`), word 3 Tick and word 4 Draw every frame (`ModuleHooksRun
0x1cc458`, for the field module and for each battle character's module at battle object
+0xc3c), word 1 Release at the end (then `op_ovl_effect_free`); word 7 is a flag word the battle
code reads. Field scripts start one with native 00DB (WaitModuleLoaded, the
community's loadAndPlayMagic) after pushing its number: `event-starts.csv` lists the 66 modules
field scripts start this way and where (`scripts/maptools/evmodules.py`). Blitzball's script
pushes 505 (ball worker w12 e33), and module file 505 is the one that runs there (its function
starts match all 26 entry points a coverage run recorded).

Which module is which: the battle command records (kernel folder 0xd: command file 2, item 13,
monmagic1 19, monmagic2 20; `BtlCommandRecord` -> `DataTableRecord`) carry two effect numbers at
+0x10/+0x12 (`0x1d0e50` picks one; a few modes use fixed numbers 0x2b3-0x2ba), the battle loader
`0x1cbbf0` loads that number, and the kernel `magic_list` (folder 0xd file 0x1c) maps every
number to the module file of the same number. `modules.csv` column `used_by` lists the commands
(by their in-game names) and field scripts that use each module: 516 of the 579 have one.

Families (by the library code they link; `scripts/module-funcs.py`):
- **fx** - battle effect helpers (224 modules): effect owners (the caster and targets: their
  actors, battle slots, positions, bones, scale, visibility, motions), damage, lights, fog, map
  colours, a node pool and lists, tasks running particle programs.
- **opu** - a particle-program runner with its own op table and an RCNT0 timing profiler
  (about 128 modules).
- **ego** - a small object library (`EgoNode`, `EgoVec`, `EgoListItm` type names; about 116
  modules).
- **effect commands** - an effect command interpreter whose handlers read their arguments from
  a command stream and return the next command (79 modules; `fxCmd*`).
- Field-script effects such as module 505 use a step sequencer (`tt_scene_init/close`); 39
  modules kept those debug strings.

Code is a small part of each module (code area median 40 KB); the rest is models, textures and
particle programs the main program's effect system runs.

## Function names

92,461 functions in 579 modules (`functions.csv`; split by `module-funcs.py`, checked against
Ghidra on module 505). Most are library copies: a function's *shape* (its words with
module-relative addresses masked: calls inside the module, `lui` of a module address and every
access through that register) is the same in every module that links it. 4,433 distinct shapes;
1,509 shared shapes cover 89,518 functions (97%), and only 2,924 shapes occur in one module.

- `library.csv` - names for shapes (group, name, note, confidence). Every shape is named and,
  since the 2026-12-17 confidence pass, every one is medium (3,354) or high (714): the 548 low hand
  names were re-read and confirmed or renamed; the 2,896 automatic names (`scripts/maptools/
  modauto.py`) were re-read as well: 883 kept their pattern role (`SceneSetup` loads the module's
  ppp file, `ProgStart`, `MotionWait`/`TaskWait`, `TaskCreate`, `HitTimer`, `ParticleSpawn`,
  `rcfxSpawn`, `MotionCmd`, `BubbleSpawn`, `ChildrenUpdate`, `<EgoType>Init`) with a note saying
  what the pattern means; the 562 `Loop`/`Set`/`Init`/`Calc`/`VecLoop` shapes were clustered by
  normalized code (`modcluster.py`) and given real roles per template (`ListRunKind`,
  `Vu0Sqrt`, `ListFindByKey`, `SlotsReleaseAll`, `TaskFreeIfSet`, `GsRegsPacket5`...); of the
  1,451 `Use<callee>` shapes, 343 in the biggest clusters were renamed by role, 68 large ego-node
  builders became `EgoSceneBuild`, and the other 1,040 keep `Use<callee>` as a mechanical name
  (noted: named after their least common main-program call). Name form for these:
  `<module label>_<role>_<4 hex of the shape>` (`Shared_` when the shape is in several modules).
  Prefixes of the hand names: `fx` battle-effect helpers, `fxCmd` effect commands, `opu`
  particle runner (`opuOpNN` by position in the op table), `ego`/`Ego*` object library, `rcfx`
  battle-effect object wrappers, `Tt`/`tt` step sequencer, `Bubble*`, family names (`Shots*`,
  `Reels*`, `Hellfire*`, `Zanmato*`). `names.csv` carries a confidence column (from the library,
  the entry-table role or the curated file): 92,461 functions, 55,404 medium and 37,057 high.
- `names.csv` - every module function's name: curated (`mod_<N>.csv`, 39), entry-table slot
  (`m<N>_<User>_entry<k>` / `_Start` / `_Tick`..., 379), library (92,043; see above).
- Small families (10-20 modules) are one character's move set: Wakka's Shots (446, 543-546,
  555-559), the Reels (565, 644, 691-698), Delta Attack (515, 519, 611, 667, 668), the Death /
  Doom group, Zanmato (434, 610), Hellfire (563, 612), Thor's Hammer.
- `groups.csv` - one row per shape: size, module count, first member, name.
- `main-entries.csv` - main-program entry points the modules call that are **not** Ghidra
  function starts (small functions Ghidra merged into the one before them, e.g.
  `ActorGet404`/`ActorSet404` inside `ActorGet82e`, `VuRandSigned`, `EffObjGet`): 76 such
  targets, all 76 named, each with its containing function. 132 other module call targets were
  ordinary but unnamed main-program functions; their names went into `map/curated.csv`
  (2026-12-17). All 251 targets were decompiled in a scratch Ghidra import (no analysis,
  functions created at exactly these addresses): `recomp/modules/main-entries/` (`hidden.c`,
  `hidden-mods.json` module counts, `hidden-true.json` the 76); `scripts/maptools/hidsum.py`
  summarises it.

## Files and tools

- `modules.csv` - one row per module (`scripts/map-modules.py`): size, entry table, code area,
  main-program functions its code calls (by our names), scene step names, `used_by` (field
  starts show the event's place, e.g. `event 57 (Stadium - VIP Seats) w19e06`).
- `event-starts.csv` - field scripts that start a module (`scripts/maptools/evmodules.py`).
- `functions.csv`, `groups.csv`, `library.csv`, `names.csv`, `main-entries.csv` - see above.
- `mod_<N>.csv` - curated function names of module N (address,name,note,confidence).
- Decompiles: `scripts/decompile-module.sh <N> [--starts] [extra starts]` ->
  `recomp/modules/mod_<N>/` (`mod_<N>.bin`, `MOD_<N>.elf`, `mod_<N>.c`; Ghidra project
  `FFX_MOD_<N>`). `--starts` uses this map's function starts; tail jumps into the main program
  are made call-and-return (`ghidra/FixTailJumps.java`). All 579 modules are decompiled
  (2026-12-17, about 9 s each at below-normal priority).
- `scripts/maptools/`: `modsum.py <N>` summarises a module; `grpsum.py [--unnamed]` prints
  shapes, most common first, from any decompiled member; `grpcalls.py` shows a shape's calls and
  callers; `cmdeffects.py` reads the command tables; `hiddenentries.py`, `dis.py` and
  `hidsum.py` cover the main-program entry points.
- Rebuild order: `scripts/map-modules.py` (needs `event-starts.csv`), then
  `scripts/module-funcs.py` (needs `modules.csv` and `library.csv`; writes `functions.csv`,
  `groups.csv`, `names.csv`).

## Module 505: Blitzball intro effect

Named (`mod_505.csv`, 39 functions). Entry table: Start `0x1b05b60`, Tick `0x1b05d48`, Draw
`0x1b05e00` (the step sequencer runs in Draw), Release a stub. A small step sequencer (`TtSceneInit/Tick/Close`) runs three steps, each with
init/tick/close: the spinning ball (`scene_spnball_init`), the ball rising (`scene_ballup_init`)
and the bubbles (`s2_bubble_init`, a 100-bubble sprite pool). It does **not** contain the match:

**Blitzball's match logic is an event script**, event folder 0xc file 1116: 4.6 MB of script
code with 171,161 native calls (55,626 SetSplashSprite for the on-screen graphics, and 34 of the
58 SetAnimatedTextureFrame calls in the game - the scoreboard). Mapped in `map/events/`.
