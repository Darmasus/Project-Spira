# FFX menu system (main program)

Worked out 2026-12-15 from the decompile plus a live trace on a sandbox save copy
(`PS2X_TRACE_CALLS` on the screen open/close functions while each main-menu entry was opened).
Names are in `map/curated.csv`; `map/systems.csv` tags 841 more menu-only helpers `~ui:menu`.

## How a menu runs

The menu is not part of the field loop: it runs its own frame loop and returns when closed.

1. Something calls `MenuRequest(mode)` (`0x11b0a8`): the main loop's `MenuRunPending`
   (`0x11b0d0`, Triangle press = mode 0), script native `401D ev_OpenMenu` (title Load,
   save spheres, shops, naming, tutorials), `BattleEnd` (spoils), the reward natives
   `015B`/`01A7`, or `PauseCheck` (pause screen).
2. Next main-loop pass: `MenuEnter` (`0x21d530`) -> `MenuRun` (`0x242998`). `MenuRun` zeroes
   0x1B00000-0x2000000: **the menu borrows the code-module area as work memory** (the scene
   module there is reloaded afterwards).
3. `MenuLoop` (`0x242188`) saves the field picture from GS memory (`MenuSaveFieldVram`,
   `MenuSaveScreen`), registers the screens for the mode (`MenuScreensSetup`), then each frame
   runs `MenuUpdateAll` + `MenuDrawAll` until `MenuStillOpen` is zero.
4. Mode bit 24 runs `PauseLoop` (`0x2425f8`) instead: picture saved, wait for Start.

## Mode word

`bits 16-23` kind, `bit 24` pause, `bit 30` set by scripts/battle (masked off), low 16 bits =
argument passed to the first screen's Open.

| kind | screen | opened by |
|---|---|---|
| 0x00 | main menu (slot 1) | Triangle in the field |
| 0x01 | battle spoils (slot 0x11) | `BattleEnd` (arg 2); reward natives when equipment does not fit (arg 1) |
| 0x02 | item shop (slot 0xd) | scripts (arg = shop) |
| 0x04 | weapon shop (slot 0xc) | scripts (arg = shop) |
| 0x08 | name entry (slot 0xe) | scripts (arg = character 0-0x11) |
| 0x10 | load (slot 0x10) | title Load (native 401D, mode 0x40100000, traced) |
| 0x20 | save (slot 0xf) | save spheres |
| 0x40 | help (slot 0xb) | scripts (arg = topic) |
| 0x80 | tutorial (slot 0x16) | scripts (arg = tutorial 0-5) |

## Screens

25 slots (table `0x67e4c8`, active bits `0x67e52c`). A screen class is 0x28 bytes: six methods
`Update, Draw, Init(this, mode), Open(this, arg), Close, Release`, then state bytes `+0x18`
(active) `+0x19` and a step counter `+0x1c`. `MenuScreenOpen(slot, arg)` /
`MenuScreenClose(slot)` switch between them; screens open each other (Item closes itself and
reopens the main menu on Circle).

| slot | class | screen | evidence |
|---|---|---|---|
| 0 | 0x323250 | common background (loads 0x2a/0 to 0x1d60000) | registered for every kind |
| 1 | 0x323b60 | main menu (party panel, command list; Formation runs inside it) | trace + screenshot |
| 2 | 0x323c10 | Ability | trace + screenshot |
| 3 | 0x323be8 | Item | trace + screenshot |
| 4 | 0x3226e8 | Equip | trace + screenshot |
| 6 | 0x322660 | Status | trace + screenshot |
| 7 | 0x322828 | Aeons | trace + screenshot |
| 9 | 0x3228b0 | Customize (probable) | main-menu command 7, equipment lists, a tutorial uses it |
| 0xa | 0x322e18 | Config | trace + screenshot |
| 0xb | 0x323c38 | Help | trace + screenshot |
| 0xc | 0x322e50 | weapon shop | loads 0x2f/0, 0x2f/2 (shop stock lists), 0x2f/4 (equipment records) |
| 0xd | 0x322f58 | item shop | loads 0x2f/1 (252 item prices) and 0x2f/3 (item shop lists) |
| 0xe | 0x322b48 | name entry | reads the names at save RAM +0x634c |
| 0xf | 0x3231f8 | save | kind 0x20, shares Update/Draw/Close with load |
| 0x10 | 0x323220 | load | trace (title Load) |
| 0x11 | 0x323278 | battle spoils | runs after every won battle in coverage runs 2-4 |
| 0x13 | 0x323bc0 | Sphere Grid | trace + screenshot (exit needs "Exit to Menu? Yes") |
| 0x14 | 0x323db8 | unknown (main-menu command 0x14) | not in the traced save's menu |
| 0x15 | 0x322888 | Overdrive | trace + screenshot |
| 0x16 | 0x323110 | tutorial | debug strings "TK:..."; table 0x3230a0 {screen, tag, folder 0x2a, file 4-9}: backs up save RAM, loads a preset save, opens the screen, restores |
| 0x17 | 0x3225c8 | full-screen picture from folder 0x12 (probably the Map item) | opened from the Item screen |

Main-menu commands (`FUN_002471a0`): 0 Item, 1 Ability, 2 Equip, 4 Status, 5 Aeons,
7 Customize, 8 Config, 10 Save, 0xf Overdrive, 0x14 slot 0x14; Sphere Grid (after a character
pick) and Help open from `MainMenu_Update` directly.

## Panel tasks

Inside screens, boxes, lists and cursors are tasks from a pool of 32 x 0x98 bytes at
`0x67e540`: `MenuTaskAlloc` / `MenuTaskStart` / `MenuTaskFree`; callbacks `+8` start, `+0xc`
update, `+0x10` draw, `+0x14` done check, `+0x18` free; update layer `+0x3f`, draw layer `+0x3e`
(layers 0-8, run by `MenuTasksUpdate` / `MenuTasksDraw`).

## Data the menus use

- Files: folder 0x2a (menu graphics, tutorial saves 4-9), folder 0x2f (shop and price tables),
  loaded with `FileLoadAsync(folder, index, dest)` through the disc file interface
  `FileIface` (`0x772158`, Square's `libmscd.c`).
- Save RAM (`map/saveram.md`): items +0x3ecc/+0x40cc, key-item bits +0x448c, equipment +0x449c,
  Al Bhed primers +0x3d10, character names +0x634c.
