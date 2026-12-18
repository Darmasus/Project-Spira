# What scene skips wait on

Measured 2026-12-15 with `PS2X_FFX_WAIT_PROFILE=1` (sandbox build, ffx_overrides.cpp). During a
skip, the profiler wraps the event tick (FUN_0013c7f8) and the native poll stage (`ev_NativePoll`,
FUN_0014b830). For every native whose poll says "not done", it counts the event ticks in which at
least one script thread was blocked on it. The table is printed when the skip ends.

Route: Zanarkand save (mc-zk), the first scene, then the post-battle scene that holds the Sin
movie (scratchpad zkmovie.sh). A tick is one logic step; the game normally runs 30 a second.

| Native | Name | First scene: 784 ticks, 2.1 s | Post-battle + movie: 2320 ticks, 5.8 s |
|---|---|---|---|
| 005F | ev_WaitForever (idle threads; never the hold-up) | 100% | 100% |
| 001A | ev_WaitMove: a character's scripted walk | 63% | 16% |
| 601A | ev_CamWaitPart1: camera move | 44% | 3% |
| 5003 | ev_WaitActorAnim: a character's one-shot animation | 34% | 36% |
| 0000 | ev_Wait: N frames | 29% | 22% |
| 00D6 | ev_PlayQueuedVoiceWhenFree | 6% | 3% |
| 6038 | ev_CamWaitPart0: camera move | 4% | 2% |
| 00D9 | ev_WaitVoiceEnd | - | 10% |
| 504F | ev_WaitChrLoaded: character data read | - | 7% |
| 5063 | ev_WaitChrMotionLoaded | - | 1% |
| 00DE | ev_WaitModuleDone: code module's effect program finished | - | 1% |
| B004 | movie close | - | 0.5% |
| 0084 | ev_TextWaitConfirm: dialogue box (auto-confirmed while skipping) | 0.8% | 0.3% |

Waits overlap, because several threads block at once, so the columns don't add up to 100%.

## What it means for a faster skip

- A skip still plays every tick of the scene. It already runs about 370-400 ticks a second (12-13x
  real time). The rest of the cost is the length of the scene in ticks.
- Scenes are paced by walks, animations, camera moves and plain frame waits. Voice and loading
  waits are small. A near-instant skip therefore needs ticks to get cheaper, or these four waits to
  end early.
- Ending a wait early is not free. `ev_WaitMove` ending early leaves a character short of its
  destination unless the move controller is also finished (position set to the target).
  `ev_WaitActorAnim` and the camera waits are cosmetic once the scene is over. `ev_Wait` is pure
  timing.

## Experiment: ending the timing waits early (2026-12-15, test build only)

`PS2X_FFX_FAST_SKIP=1` (`ffx_overrides.cpp`, off by default and never deployed): while a skip
runs, the polls of `0000`, `5003`, `501E`, `5049`, `601A` and `6038` report "done" at once (the
frame counter of `0000` is zeroed). Walks still run. `PS2X_SKIP_DUMP=<prefix>` writes EE RAM at
each skip end, for comparing the state a skip leaves.

| scene (Zanarkand save) | normal skip | fast waits |
|---|---|---|
| first scene, into the battle | 2.4 s | 1.4 s (save data identical apart from play time, +0xbc) |
| post-battle scene with the Sin movie | 5.6 s | 4.8 s in one run; **hung on a white screen** in another |

The hang: a thread sat in `00DE ev_WaitModuleDone`, the code-module loader in state 5 waiting for
completion id `0x8014`. That id is sent only by the module's effect program when it reaches its
"terminate" op (`EffectOpTerminate` -> `EffectTerminateNotify`, kind 0x80 -> state 6). With
frame waits cut short, a later script step ended or replaced the effect before it got there, so
the message never came; whether it does depends on timing. So **frame waits are load-bearing**:
scripts use them to let effects and other asynchronous work finish. Ending them early is not
safe in general and the experiment stays off.

A profile of a normal skip found no single hot spot either (scheduler ~10%, function lookup ~6%,
game code spread thin), so a safe 2x from making ticks cheaper isn't there without deeper work.
