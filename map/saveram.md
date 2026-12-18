# Save RAM (0x3162e0)

The block at 0x3162e0 is the save-game record that lives in memory: everything that goes to the
memory card. `SaveRam()` (0x124820) returns it; 99 functions call that, and about 110 more use
addresses inside it directly.

- Native C057 copies 0x64a0 bytes from a buffer (offset +0x40) into it, with the debug text
  "copy to saveram" (0x137dd8).
- New-game init (`SaveRam_NewGame`, 0x1bb670, native 023D) clears 0x64b8 bytes, then fills it from
  default tables in file folder 0xd.

## Layout known so far

Offsets are from 0x3162e0.

| Offset | Size | Meaning | Evidence |
|---|---|---|---|
| +0x00 | u16 | current event (area script) id; `EventLoad` loads folder 0xc index id*0x12 | 0x124c40, 0x124df8 |
| +0x02 | u16 | previous event id | 0x124cc0 |
| +0x04 | u16 | current field map id: folder 0x13 pair (texture bank 2n, geometry 2n+1) | 0x124b58, 0x1728b8 |
| +0x06 | u16 | previous field map id | 0x124b58 |
| +0x08 | u16 | map "variant": passed to the async geometry loader | 0x146db0, 0x1725b0 |
| +0x0a | u16 | previous variant | 0x124b58 |
| +0x0c | u8 | entrance id given with the area change | 0x124cc0 |
| +0x0d | u8 | previous entrance | 0x124cc0 |
| +0x11 | u8 | fade kind for area changes (0 or 1) | 0x139f08 |
| +0x12 | u8 | frames before an area change takes effect | 0x139ee8 |
| +0x2a | u8 | when set, `SaveRam_SetMap` first restores the saved previous map | 0x124b58 |
| +0x2b | u8 | script-visible byte (natives 00F9 get, 00FA set), meaning unknown | 0x124640 |
| +0xb8 / +0xba | u8 / u16 | return entrance / event, used when an area change passes event < 0 | 0x124cc0 |
| +0xc2 / +0xce | u16 / u8 | saved previous event / entrance | 0x1245a0 |
| +0xc6 / +0xca | u16 / u16 | saved previous map / variant | 0x1245b8 |
| +0x3d0c | 0x1c | `conf` defaults (config); bit 3 of the first word picks a text variant (`0x1bc460`, used by every text lookup) | 0x1bb670 |
| +0x3d10 | u32 | Al Bhed Primer bits (26) | `AlBhedPrimerSet` 0x200bf8 |
| +0x3d28 | 0x20 | `menu_panel` header | 0x1bb670 |
| +0x3d48 | ... | `party_data` defaults; its +4 word is added into the RNG seed; +0x44 holds 8 starting item ids, +0x54 their counts | 0x1bb670 |
| +0x3ecc | u16 x 256 | item ids (0xff = empty slot) | 0x1bb670 |
| +0x40cc | u8 x 256 | item counts | 0x1bb670 |
| +0x448c | 0x80 bits | key items obtained (id & 0xfff) | `KeyItemSet` 0x1dc828 |
| +0x449c | 200 x 0x16 | equipment list (`wep_data`); entry +0x2 byte = in use, +0x6 = owner character; ids 0x5000 + slot | 0x1bb670, 0x1bf2c0, `EquipAdd` 0x1bf6a0 |
| +0x55cc | 18 x 0x94 | character records (`ply_data`); +0x55f9 / +0x55fa = two equipped-entry indices (0xff = none), probably weapon and armour | 0x1bb670, 0x1bf2c0 |
| +0x634c | 18 x 0x14 | character and aeon names (defaults from `ply_data`; the name-entry screen edits them) | `SaveRam_CharName` 0x1bce88, 0x1bb670 |

## Area change flow

1. A script runs native 0011/00AB (with a fade) or 010B/010C (without). Each pops the entrance,
   then the event.
2. `ChangeArea` (0x139f28) runs only while context bit 0x80 is set. It calls `SaveRam_SetEvent`,
   which moves the current values to "previous" and marks a change pending (0x564c44). It then
   sets the countdown (0x564c48) from +0x12 and starts a fade.
3. Every frame, `EventChangeTick` (0x124e98) counts down. At zero it calls `EventSwitch`
   (0x124df8), which resets the map systems and calls `EventLoad` (0x14e500) for the new event.
4. `EventLoad` calls `SetMapAndLoad`, which loads the field map pair through `LoadMapFiles`
   (0x171f78).
