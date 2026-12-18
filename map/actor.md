# Actor record (main program)

Every 3D character or object on screen (field NPCs, party members, battle models) has an
actor record of 0x840 bytes. The table is at `*0x2fd6e4`, its count at `*0x2fd6e8`
(`ActorsClearFrameFlags`, `ActorsUpdate`, `ActorsDraw` walk it). A script worker reaches its
actor through `ev_WorkerActor` (worker +0x9c).

Field meanings come from the accessor functions (`map/names.csv`, prefix `Actor`) and the
script natives that call them. Native names marked "community" are from Karifean's
FFXDataParser (MIT); the ones checked against this program's code are noted. Offsets not
listed are unknown.

## Fields

| Offset | Type | Meaning | Accessors / evidence |
|---|---|---|---|
| +0x60 / +0x64 / +0x68 | float | scale x / y / z | `ActorSetScale`, `ActorSetScaleXYZ`, `ActorScaleX/Y/Z` (native ScaleActor) |
| +0x70 / +0x74 / +0x78 | float | draw offset | `ActorSetOffset` (native SetOffset) |
| +0x160 | float | movement speed | `ActorSetSpeed`, `ActorGetSpeed` |
| +0x164, +0x174 | float | yaw (target and current) | `ActorSetYaw` (native SetRotationYaw) |
| +0x178 | float | ground height | `ActorSetGroundHeight` |
| +0x17c | float | walk -> run speed threshold | `ActorSetRunThreshold` (native SetMoveSetChangeRun) |
| +0x180 | float | clip distance (stored x10) | `ActorSetClipZ` |
| +0x188 | float | shadow height | `ActorSetShadowHeight` |
| +0x18c | u8 | flags (bit 0 tested) | 0x110758, 0x110760, 0x110908 |
| +0x18d | u8 | hide-calc | `ActorSetHideCalc` |
| +0x18e | u8 | gravity mode | `ActorSetGravityMode` |
| +0x18f | u8 | shadow mode | `ActorSetShadowMode` |
| +0x190 | u8 | set when a model is loaded / linked to a battle chr | `ActorSetChrByte190` |
| +0x191 | u8 | field mode (also picks the default motion) | `ActorSetFieldMode`, 0x105320 |
| +0x192 | u8 | motion type: picks the base-motion routine (0x107600 / 0x1078c0) | `ActorSetMotionType`, `ActorsMotionTick` |
| +0x193 | u8 | set by 0x10c790 | |
| +0x194 | u8 | point-light mask | `ActorSetPLight`, `ActorSetPLightMask` |
| +0x198 | u32 | set by 0x110b50 | |
| +0x1a0 | u64 | flag word, see below | |
| +0x1a8 | ptr | actor this one is attached to (copies its +0x1c4) | `ActorSetAttachedTo` |
| +0x1c0 | float | bind scale | `ActorSetBindScale` |
| +0x1c8 | ptr | model parts, 0x30 bytes each: +4, +8, +0x14 alpha, +0x18 hide | `ActorPartSetHide`, `ActorPartSetAlpha` |
| +0x1cc | ptr | model header (+4 version; +6, +0xa read when version > 0x830) | 0x10b920, 0x10b948 |
| +0x1d0 | ptr | model defaults: +0x14 motion data, +0x1c..+0x30 default thickness / camera height ... | 0x110910, 0x1109e0, 0x110af0 |
| +0x320 | ptr | bone records, 0x140 bytes each (+0x90 matrix, +0xd4, +0xe8) | 0x1072f8, 0x107408, 0x108db8 |
| +0x34c..+0x354 | | transparency fade (target, frames) | `ActorSetTransparency` |
| +0x358 | block | shade parameters | `ActorSetShade` |
| +0x370..+0x378 | | second fade block (same shape as +0x34c) | 0x110548 |
| +0x404 | u32 | set/read by 0x110b80 / 0x110b78 | |
| +0x411 | u8 | neck mode: 1 off, 2 face an actor, 3 face a point, 4 fixed angles | `ActorNeck*` |
| +0x424 | float | neck turn speed (0 -> 6.0) | `ActorSetNeckSpeed` |
| +0x428 / +0x42c | float | neck limits (set together) | 0x10a270 |
| +0x4d0..+0x4dc | | neck target (actor, point or angles) | `ActorNeck*` |
| +0x4e0 | u8 | mouth (lip) movement on | `ActorSetMouthMovement` |
| +0x4e4 | u32 | copy of 0x5605e0 | 0x109bf8 |
| +0x4f0 / +0x4f8 / +0x4fc | float | thickness values (<= 0 -> model default) | `ActorSetThickness` |
| +0x500 | float | camera height (battle) | `ActorCamHeight` |
| +0x504 | u32 | set by 0x110848 | |
| +0x50c | float | weight | `ActorSetWeight` |
| +0x510 | float | accumulator (0x110160 adds to it) | |
| +0x53c + n*0x10 | float | per-slot values tested by 0x1088e0 | |
| +0x6e0 | int | draw sort key (0x10c768 compares two actors by it) | |
| +0x6f0 / +0x6f4 | ptr / u16 | CLUT list and count | `ActorTexSetClutBase` |
| +0x6f8 / +0x6fc | ptr / u16 | image list (0x70 bytes each) and count | `ActorTexSetImageBase`, 0x10d2c0 |
| +0x708 / +0x70c | | texture animation present / id | `ActorTexAnimStart` |
| +0x710 | ptr | 0x10-byte records (+0, +4) | 0x117bf8, 0x117c18 |
| +0x720, +0x738, +0x7f4 | | motion state, cleared together by 0x105e08 | |
| +0x730 | u16 | motion flags (0x105e18) | |
| +0x732 | u16 | motion loop | `ActorSetMotionLoop` |
| +0x734, +0x73c | | motion reset (0, 1) | `ActorMotionReset` |
| +0x742 | u8 | one-shot (scripted) motion playing | `ActorMotionPlaying`, `ActorPlayAnim` |
| +0x743 | u8 | set by 0x105750 | |
| +0x744 | | set with +0x742 by `ActorPlayAnim` | |
| +0x746 | u16 | motion blend (interpolation) frames | `ActorSetMotionBlend` (native SetMotionHokan) |
| +0x748 | u16 | next motion blend frames | `ActorSetNextMotionBlend` |
| +0x74c | float | current motion frame | `ActorMotionFrame` |
| +0x75c | u16 | motion speed | `ActorSetMotionSpeed` |
| +0x768 / +0x76c / +0x770 | u32 | idle / walk / run motions | `ActorSetMotionMoves`, `ActorBaseMotion` |
| +0x810..+0x81c | | wind parameters (battle) | `ActorSetWind` |
| +0x828 | u64 | cloth flags (bit 32 gravity) | `ActorSetClothGravity` |
| +0x82e | u16 | read by 0x110b58 | |
| +0x830 | u32 | sound / colour bits (bits 7-8, 9-10, 11-12, 15-16; bits 17+ a 15-bit colour, default 0x4210) | 0x121aa0..0x121c08, 0x1229d0 |

## Flag word +0x1a0

| Bit | Meaning | Accessor |
|---|---|---|
| 0 | calculate normals | `ActorSetCalcNormals` (native SetCalcNorm) |
| 2 | set by 0x107c20 | |
| 3, 4 | set by 0x107b98 / 0x107bc0 when bit 0 is clear | |
| 10 | set by 0x110348 | |
| 11 | clip | `ActorSetClip` |
| 13 | set by 0x10b788 | |
| 18 | shade | `ActorSetShadeFlag` |
| 19 | draw cull | `ActorSetDrawCull` |
| 20 | keep frame rate | `ActorSetKeepFps` |
| 22 | cloth simulation | `ActorSetCloth` |
| 24-26 | per-frame flags, cleared every frame | `ActorsClearFrameFlags` |
| 30 | overlap hit | `ActorSetOverlapHit`, `ActorOverlapHit` |
| 33 | set by 0x114968 | |
| 34 | set by 0x110c50 | |
| 35 | VU1 clip mode | `ActorSetVu1ClipMode` |
| 40 | set by 0x10b9b8 | |
