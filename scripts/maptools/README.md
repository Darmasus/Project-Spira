# maptools: helpers for reading and naming functions in the code map

All read the map files in `map/` and the Ghidra dump `recomp/decomp/main.c`.

| tool | use |
|---|---|
| `blk.py lo hi [-l N] [--all]` | unknown functions in a range with callers, callees, scene-module use and a compact body (`--all` lists named ones too) |
| `fsum.py [-l N] addr...` | compact body of functions (param_1 shown as W, param_3 as T; known names substituted) |
| `unknowns.py [lo hi] [--by callers/size/addr/summary] [-n N]` | functions with no name and no system |
| `rangeview.py lo hi` | every function in a range: size, name/system, callers, named callees |
| `who.py addr...` | every jal / j / address-building / data word in the main program that references an address |
| `ptrtabs.py [lo hi]` | data tables of function pointers that contain functions in a range |
| `xref.py 564918 ...` | functions that mention DAT_ globals |
| `addnames.py < rows` | appends rows `addr|name|system|note|confidence` to `map/curated.csv` (rejects duplicate addresses and names; `--auto` appends `_<addr>` to a clashing name) |
| `modsum.py N [-l N] [--unnamed]` | functions of scene module N from its decompile (`recomp/modules/mod_N/mod_N.c`) with library and main-program names |
| `grpsum.py [--unnamed] [--min-mods M] [--from K] [--count C] [-l N] [shape...]` | module function shapes, most common first, from any decompiled member |
| `grpcalls.py shape...` | a module shape's main-program calls, module callees and callers |
| `dis.py addr[:n]...` | MIPS disassembly of the main program with names (shows the containing function) |
| `hidsum.py file.c mods.json [-l N]` | compact bodies of a scratch decompile, most module-used first |
| `evmodules.py [out.csv]` | field scripts that start a scene module (writes `map/modules/event-starts.csv`) |
| `cmdeffects.py` | battle command tables (command, item, monmagic1/2) with names and effect numbers |
| `hiddenentries.py` | main-program call targets of the modules that are not Ghidra function starts |
| `blk.py lo hi --attr` | only functions that have a system but no name (the last round worked through these) |
| `patnames.py` | rows for battle-object accessors (`BtlChrGet/Set<off>`) and player-record getters |
| `patfield.py Getter...` | rows for one-call field accessors: `<Getter>Get/Ptr/Set<off>` (e.g. `PlyData`, `SaveRam`, `BtlObj`) |
| `patimm.py` | rows for `DAT_006470b0` packet wrappers (`Imm<callee>`) |
| `patpkt.py VAR PREFIX` | rows for wrappers of any packet-pointer global (`DAT_0067750c MenuPkt`, `DAT_0067f99c MPkt`, `DAT_0068788c SgPkt`) |
| `libadd.py < rows` | appends module shape names `group6|name|note|confidence` to `map/modules/library.csv` |
| `modauto.py [--write]` | automatic names (confidence `auto`) for module shapes without a hand name; rewrites only auto rows |
| `review.py [lo hi] [--conf low] [--sys P] [--count N] [-l N] [--sites N]` | functions by name confidence with note, callers, callees, calling lines and a compact body (for re-reading names) |
| `addnames.py --update < rows` | replaces curated rows by address; `=` keeps a field, a note starting with `+` is appended |
| `confup.py high a.. medium b..` | prints `addr|=|=|=|conf` rows for `addnames.py --update` |
| `autoverify.py [--max B] [--write F]` | small functions whose name carries the address/offset they touch; every token found in the body -> high |
| `modreview.py [--conf low,auto] [--role RE] [--count N]` | module library shapes by confidence with a member's compact decompile |
| `libupdate.py < rows` | replaces `library.csv` rows by group (`group6|name|note|conf`, `=` keeps, `+note` appends) |
| `modcluster.py [--role RE] [-n N]` | clusters library shapes by normalized decompile (addresses/numbers/locals masked); writes the clusters for `clusterapply.py` |
| `clusterapply.py < rows` | `C<i>|Role|note|conf` -> renames every member of cluster i to `<label>_<Role>_<g4>` |
| `moddis.py group6 [n]` | raw disassembly of a module shape's first member |
| `rebuild.sh` | reruns the map chain (evnative, curated, wrappers, systems, sources, inventory, layout) and prints coverage |

`scripts/map-refs.py` (rerun only when `map/functions.csv` changes) writes `map/refs.csv` and `map/edges.csv`,
which `map-systems.py` uses for dead code, scene-module-only functions and the call edges the decompile missed.

Scene modules (`map/modules/`): `scripts/map-modules.py`, then `scripts/module-funcs.py`;
`scripts/decompile-module.sh N --starts` decompiles one. Event scripts (`map/events/`):
`scripts/ev-disasm.py`.
