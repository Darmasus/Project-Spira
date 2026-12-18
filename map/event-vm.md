# FFX event script VM (main program)

Worked out 2026-12-14 from the Ghidra decompile of `FUN_00140a00` and its helpers. Names
are the map's (`map/names.csv`); addresses are the PS2 ones.

## Shape

- `ev_RunThread` (`0x140a00`) runs one script thread of a worker until it waits, ends or
  hits the runaway guard (more than 0x10000 instructions in one run -> `ev_Error` 6).
- The event context is `*0x5721d0` (bit 1 = player has control, bit 31 = battle; see
  `ffx_overrides.cpp`). It holds callbacks: `+0x58` before a run, `+0x5c` after, `+0x28` on
  some thread ends.
- Workers live in a table at `*(context + 0x1c)` in four sizes (0xB58, 0x558, 0x5B8,
  0x2E8 bytes). Each has 9 script threads at `+0x12c`, 0x4c bytes apiece: position `+0x18`,
  wait word `+0x1c`, call depth `+0x1d`, native-call stage `+0x1e`, state `+0x1f`
  (0 run, 1 waiting on a request, 2 waiting for another worker's entry), int registers A/B
  `+0x20/+0x24`, float register `+0x28`, wait target `+0x2c/+0x2e/+0x30`.
- Instructions are fetched as `opcode << 24 | operand` (24-bit operand) by `ev_Fetch`.
- A typed operand stack: integers and floats (`ev_PushInt/PopInt/PushFloat/PopFloat`,
  `ev_TopIsInt` picks integer or float math). Per-worker registers: 4 int, 10 float.
- Script header: int constants at `+0x18`, float constants at `+0x1c` (indexed by operand).

## Opcodes (118 handled, others -> error 7)

| op | meaning |
|---|---|
| 00 1d 1e 76 | no-op |
| 01 / 02 | logical or / and |
| 03 04 05 | bitwise or, xor, and |
| 06 / 07 | equal / not equal (int or float) |
| 08 0d | greater / less-or-equal, unsigned (floats: ordered) |
| 09 0c | greater-or-equal / less, unsigned |
| 0a 0f | greater / less-or-equal, signed |
| 0b 0e | greater-or-equal / less, signed |
| 10 / 11 | bit test / bit test inverted |
| 12 13 | shift left / arithmetic shift right |
| 14 15 16 17 | add, subtract, multiply, divide (int or float) |
| 18 | modulo |
| 19 | logical not |
| 1a | float negate |
| 1c | bitwise not |
| 1f | operand-driven push via `FUN_0013d538` (not yet read) |
| 20 21 23 24 | store to a script variable (21/24: second store mode; 23/24 indexed) |
| 22 | push a script variable |
| 25 / 26 | pop / push the float register |
| 27 | `FUN_0013d590` (variable or array read, not yet read) |
| 28 29 / 2a 2c | push / pop int registers A, B |
| 2b | `FUN_0013cdf8` result pushed (likely duplicate top) |
| 2d / 2f | push int / float constant from the script's tables |
| 2e | push signed 16-bit immediate |
| 30 / 31 / 32 | jump / jump if A != 0 / jump if A == 0 |
| 55 56 57 | pop into A, then 30 / 31 / 32 |
| 33 / 34 | call / return (stack depth 3; errors 4 and 5) |
| 35 58 | **native call** by id (start -> poll -> finish); 58 then pops into the float register |
| 36 45-49 | `FUN_001408b8` op group (not yet read) |
| 37 4a-4e | `FUN_001405a8` op group (not yet read) |
| 38 4f-53 | `FUN_00140730` op group (not yet read) |
| 39 3a 3b | request: run an entry on another worker (no wait / wait for start / wait for end) |
| 3c-3f 54 | end the thread (variants: context callback, pop a value, release) |
| 40 | pending event slots (`context + 100`, 4 x 16 bytes): run a handler for this entry |
| 59-5c / 5d-66 | pop into int registers 0-3 / float registers 0-9 |
| 67-6a / 6b-74 | push int / float registers |
| 75 | push a system value from the table at `0x308948` |
| 77 78 | wait until another worker's entry finishes |
| 79 | `FUN_0013a270` with three popped values (not yet read) |
| 7a | push `FUN_00143e70(a, b)` (not yet read) |

## Native functions

`id = group << 12 | index`. `*(0x5727a8 + group*4)` points at a table of 16-byte entries
{start, poll, finish returning float, finish returning int}; `ev_NativeEntry` finds it.
Without a poll function a call is done at once. Groups installed at boot by
`FUN_00145808`: 0, 1, 4, 5, 6, 7, 8, 9, b, c, d (others use the default table 0x308a40).
All 1,492 ids and their functions: `map/event-native.csv`; each function is named after its
native (`ev_<Name>_<role>` where the native has a name).

Known ids: `B004` movie close (poll `0x1587f0`).

### Native names (`map/native-names.csv`)

- 67 ids were worked out from this program's code (confidence high/medium, evidence column
  gives the functions).
- 752 more take their names from the FFX modding community's script function list:
  `ScriptCallTargetLib` in Karifean's FFXDataParser (MIT licence), checked out 2026-12-15 at
  commit 1a874b9. Its ids match this build: every id read from the code agreed in meaning
  except where noted (0102 is a BGM load, not a plain wait; B001/B004 kept the code-read
  names). Rows from it have confidence medium (low where the community name itself carries
  a "?") and the evidence "FFXDataParser". 414 of them include the developers' internal
  function name (e.g. 7002 `btlExe`, 7024 `btlGetBtlScene`).
- Group names (same source): 0 Common, 1 Math, 4 SgEvent, 5 ChEvent (characters), 6 Camera,
  7 Battle, 8 Map, 9 Mount, B Movie, C Debug, D AbilityMap. `map-evnative.py` tags native
  functions with their group (event:battle, event:camera, ...); group 0 keeps the catch-all
  tag event:native.
- The other 673 ids (2026-12-15, round 4) were read from the code one by one: the evidence
  column names their functions. Many are getters and setters whose purpose is not known yet;
  their names then say what they touch (e.g. `ev_SetEventFlag22`, `ev_Set2DLayer24`) and the
  meaning column gives the address, so they can be renamed once a reader is found. Every
  native function now has an `ev_` name.
- Notable finds: `507E` (12,977 calls, the most used native) and `5076` turn an actor's lip
  flap on/off; `5068` waits until no disc read is queued; `0060`/`0031`/`0032` hand pad
  control to or from the worker's actor; `00AC`-`00AE`/`01BC` set and read the location name
  that menus and save files show (save RAM +0xe, override +0xd4); `0138` sets the gil;
  `C047`-`C04E` read and write any save RAM offset (debug); `C000`/`C001` dump the save to a
  host file on a dev unit.

### Native usage (`map/native-use.csv`)

`scripts/map-evuse.py` decodes the script code of all 318 field event files on the disc and
counts calls per native id (`id, calls, files`): 1,086,176 calls, 737 of the 1,492 ids used
(2026-12-17: the code size word is counted from the code start; the first count, 979,974 calls
and 710 ids, cut the end of every file).
Battle (monster AI) scripts are separate files and are not counted, so group 7 ids with 0
calls can still be used in battle. Ids with 0 calls here and outside group 7 are most likely
dead or debug-only.

## Script files

File layout, variable storage, the text encoding and per-script maps: `map/events/`
(`scripts/ev-disasm.py` disassembles a script).
