# Event scripts

Field event scripts are disc folder 0xc ('EV01' files, 318 of them). The VM that runs them is
described in `map/event-vm.md`; this folder maps the scripts.

**Event ids.** The folder is in groups of 18 files per event: the script of event N is file
18*N and slot 3 (file 18*N + 3) holds its map/texture data; the other slots are empty. Area
changes (`ChangeArea(event, entrance)`), effect module users and these files use N. Blitzball
is event 62 (file 1116).

## All scripts (`scripts/map-events.py`)

- `events.csv` - one row per event: id, file, code size, workers, entries, native calls,
  distinct natives, text messages, effect modules it starts, area changes (constant
  `event:entrance` pairs: the event graph), battles it launches (constant ids before 7002
  LaunchBattle, battle area x 0x10000 + formation), `place` (the event's place names) and
  `place_ids`, location name ids its script sets itself, native group mix.
- `workers.csv` - one row per worker (10,003): kind, entries, size, native calls, a role from
  the natives it uses most (move, chr, camera, text, sg, screen, sound, map, object, state, hud,
  movie, battle; `common` = other group 0 natives; `idle` = none), top natives.
- `locations.csv` - the in-game location name list (349 names; folder 0x12 file 4, a text
  dictionary whose sections also hold Blitzball player names and techniques).
- Place names: each event's **script block** (file + `*(file+4)`, the pointer EventLoad passes
  to `EventSetupChar`, kept at event context +0x48) holds them: block +0x1e = count | 0x8000 and
  +0x28 = offset (from the block) of that many u16 location ids (16 in practice, one per map
  variant); without the flag, +0x1e is a single id. `LocationNameFromMap 0x148708` (native 00AD)
  picks entry i. 311 of 318 events have a place this way (event 62, the Blitzball match:
  "Stadium - Pool"); 7 scripts also set ids themselves (`SetLocationName` 00AC / 01BC).
- Roles are a summary of native use, not a reading of each worker.

## Tools

- `scripts/ev-disasm.py <file index>`: per worker and entry, size, natives called, workers
  called (op 33) and requested (ops 36-38, 45-53), and the event's own text the entry shows.
  `--list` writes the full listing to `recomp/events/ev_<N>.txt` (labels `wWWeEE` for entries,
  `wWWjN` for jump targets; TextSetMessage lines carry the message). `--worker W` limits both.
- `scripts/map-evuse.py`: native call counts over all event files (`map/native-use.csv`).

## File layout

EV01 header: +4 script block S, +8 text table, +0x18 file size. Block (from S): +0x00 code size
(counted from the code start), +0x20 offset of the script's data area, +0x30 code start, +0x34
worker count, +0x38 worker record offsets. Worker record: +0 kind, +2 variables, +4 int
constants, +6 float constants, +8 entries, +0xa jump targets, then table offsets: +0x14
variables, +0x18 int constants, +0x1c float constants, +0x20 entries, +0x24 jump targets.
Entries and jump targets are offsets from the code start; a jump operand is an index into the
current worker's jump table, a call (op 33) runs another worker's entry 0.

Variables are 8 bytes: a descriptor (bits 31-28 type: 0/1 u8/s8, 2/3 u16/s16, 4/5 u32/s32, 6
float; bits 27-25 storage; bit 24 array; bits 23-0 offset) and a count (low 16 bits elements,
high 16 bits the row length of a 2-D array). Storage (`ev_VarAddress 0x13ac58`): 0 = save data
(SaveRam 0x3162e0 + 0x1ec + offset), 1 = context +0x30 area, 2/3/4 = areas named by worker
record +0x28/+0x2c/+0x30 (3 goes through the context callback +0x54 when set), 5 = the worker
object, 6 = the script's data area (S + block +0x20).

Text table: 8-byte records, u16 offset from the table. Characters: 0x30-0x39 digits, 0x3a-0x4f
ASCII space to '/' and ':' to '?', 0x50-0x69 A-Z, 0x70-0x89 a-z; 0x02/0x03 line breaks, other
bytes below 0x30 are control codes with one parameter byte (0x10 choice, 0x12 variable).

## Blitzball (event 62, file 1116)

`ev_1116.csv` (not in the public repository: it maps a
decoded script) names the 41 workers. The whole game of Blitzball (menus, player AI, the ball,
cameras, HUD) is this one script: 4.6 MB of code, 1.84 million instructions, 155,720 jump
targets. The main program gives it only general natives; two natives are used by no other
script: `0213` (728 calls, per-player actor lookup) and `8067` (374 calls, map object values).
Its 55,000 SetSplashSprite calls draw the HUD and menus; the scoreboard uses
SetAnimatedTextureFrame. The opening ball effect is scene module 505 (`map/modules/`), started
by the ball worker (w12 e33).

Layout: w00 director, w01 cameras, w02-w06 and w0a-w0e the two teams' field players (one
209 KB body each, copied per player), w07/w0f the keepers, w12 the ball, w14 in-match menus,
w1f commentary, w20 sound, w24 the menus around matches (1.6 MB), w28 shared actor defaults.
Its own text holds the in-match menus: Movement (Auto, Manual A, Manual B, Forfeit), Formation,
technique choice with HP costs, Breakthrough (No Break, Break to ...), Action Commands (Pass,
Shoot, Dribble), Pass to, and a debug Movement entry; most other text comes from string macros.

Save data it uses (storage 0, offsets in the save RAM image):

| save offset | type | reads/writes | note |
|---|---|---|---|
| 0x0bec | u16 | 9 / 2 | |
| 0x0430, 0x0440 | s32 | 1 / 0, 1 / 3 | |
| 0x11ec, 0x12dc | s32[60] each | 2 / 2 | per player (60 player slots) |
| 0x13cc, 0x140c | s32[16] each | 1 / 17 | |
| 0x1452 | u8[60 x 5] | 377 / 2 | per player, 5 values |
| 0x157e, 0x15ba | u8[60] each | 256 / 0, 105 / 0 | per player |
| 0x15f6 | u8[16] | 1508 / 1509 | most used: match working values kept in the save |
| 0x1606 | u8[6 x 8] | 16 / 0 | per team, 8 slots (rosters) |
| 0x163e-0x1640 | u8 x 3 | | |
| 0x1641 | u8[16] | 179 / 0 | |
| 0x1651, 0x167a, 0x16a0, 0x16a1 | u8 | | |
| 0x16a2 | u8[100] | 0 / 48 | |
| 0x1714, 0x1715 | u8 | | |
| 0x17cc | u16[100] | 0 / 12 | |
| 0x1a0c, 0x1afc | s32[60] each | 1 / 0 | per player |

The "60 players" and "6 teams x 8" readings come from the array shapes only.
