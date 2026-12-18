# Android port: status (2026-12-17)

## What works

The whole runner builds for Android arm64 with the NDK (27.1, SDK CMake 3.22.1 + Ninja), as
`libps2EntryRunner.so` (1.36 GB unstripped): the runtime, all 42,369 recompiled FFX functions
(named from the code map), the scene-module code, the native VU1 programs and the FFX port
code (`port/*.cpp`). No project symbol is left undefined; it needs only Android system libraries
(EGL, GLESv2, OpenSL ES, libandroid, liblog). SSE intrinsics run on NEON through `sse2neon.h`
(`USE_SSE2NEON`, set by the top-level CMakeLists on ARM).

Configure and build (from `tools/PS2Recomp`, after `scripts/sync-runner.py`):

```sh
SDK=$LOCALAPPDATA/Android/Sdk; CM=$SDK/cmake/3.22.1/bin
$CM/cmake -S . -B out/android-arm64 -G Ninja -DCMAKE_MAKE_PROGRAM=$CM/ninja \
  -DCMAKE_TOOLCHAIN_FILE=$SDK/ndk/27.1.12297006/build/cmake/android.toolchain.cmake \
  -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-28 -DCMAKE_BUILD_TYPE=Release \
  -DPS2X_BUILD_RECOMP=OFF -DPS2X_BUILD_ANALYZER=OFF -DPS2X_BUILD_TEST=OFF -DPS2X_BUILD_STUDIO=OFF \
  -DPS2X_ENABLE_SCCACHE=OFF -DPS2X_RUNNER_UNITY_BUILD_BATCH_SIZE=32 "-DANDROID_CPP_FEATURES=rtti exceptions" \
  -DPS2X_DEFAULT_BOOT_ELF=/storage/emulated/0/Android/data/com.ps2x.runner/files/SLUS_203.12
$CM/ninja -C out/android-arm64 ps2EntryRunner      # about 40 minutes from scratch
```

Fixes that were needed (all no-ops on Windows):

- x86 intrinsic headers included directly (`<smmintrin.h>`, `<xmmintrin.h>`) in
  `ps2_vu1_jit_ops.h`, `gs_cpu_backend.cpp`, `ps2_gfx_thread.cpp`, `ps2_vif1_interpreter.cpp`,
  `ps2_vu1_jit.cpp`: now `sse2neon.h` under `USE_SSE2NEON`, like `ps2_runtime.h` already did.
- `_fseeki64` (MSVC only) in `ps2_disc.cpp` and `port/ffx_overrides.cpp`: `fseeko` elsewhere.
- MSVC's `__m128::m128_f32` in `port/ffx_overrides.cpp`: `vfLane()` (store + index).
- `-Werror=format-security` on forwarded format strings in `gs_frontend.cpp` and
  `ps2_vu1_jit.cpp` (debug printers whose formats are literals at every call site).

## The app (2026-12-17)

- **Renderer:** the paraLLEl-GS bridge builds for Android too (`libps2x_pgs.so`, Vulkan, loaded
  with `dlopen`): configure `tools/pgs-bridge` with the same NDK toolchain into
  `tools/pgs-bridge/build-android` (Granite's "null" platform; no GameActivity needed).
- **Startup** (`ps2xRuntime/src/lib/ps2_android_runtime.cpp`, called from `main.cpp`): the game
  data is read from the app's own APKs. Every file of an installed data folder
  (`scripts/install-data.py`) sits under `assets/data/` *stored* (uncompressed) in the base APK or
  in data split APKs, and `ps2_disc::openPacked` reads it in place (the APK paths come from
  `ApplicationInfo.sourceDir/splitSourceDirs`; the ZIP directory gives each file's offset). The
  boot files are copied to the internal files folder. Saves (`Saves/mc0`, `mc1`), `settings.ini`,
  `switches.ini` (KEY=VALUE switches) and `logs/game.log` are in the external files folder.
  Splits keep every APK under the 4 GB APK limit; install them together with
  `adb install-multiple base.apk split_*.apk`.
- **Touch controls** (`include/runtime/ps2_touch.h`): stick, D-pad, face and shoulder buttons,
  Select/Start, options (L3) and fast forward (R3), merged into `ps2_gamepad::read()`; hidden while a
  controller is connected (`PS2X_TOUCH=0` hides them, `=1` shows them on a PC with the mouse).
- Both libraries link with 16 KB page alignment (Android 15+ devices with 16 KB pages).
- Not yet tested on a phone. The x86_64 emulator image with ARM translation (API 36.1 Play Store)
  boots, but it was too short of memory to install the APKs while another build ran.

## Still to do

1. A run on a real phone: performance of the recompiled code, Vulkan on the phone's GPU.
2. Pausing and resuming the app (raylib recreates the GL context; the frame texture must be
   uploaded again).
3. Back button and the options panel by touch on small screens.

## Earlier notes (before the app)

## Not done yet (next steps, in order)

1. APK: `android/app/build.gradle` asks for NDK 28.2 (not installed; either install it or set
   `ndkVersion '27.1.12297006'`) and builds arm64 + x86_64; for a first APK keep `arm64-v8a`
   only. There is no Gradle wrapper; Gradle 8.13 is in `~/.gradle/wrapper/dists`.
2. Game data on the device: the runner reads the installed data (`disc.map` / `data/`, about
   4 GB) or the ISO; push it to `/storage/emulated/0/Android/data/com.ps2x.runner/files/` and
   point `PS2X_DEFAULT_BOOT_ELF` there. Memory cards: `PS2X_MEMCARD_DIR` under the same folder.
3. Renderer: on Windows the GPU renderer is paraLLEl-GS in `ps2x_pgs.dll` (Vulkan). Android has
   Vulkan, but the bridge is not built for it; until then the software GS runs (the profile on a
   desktop CPU already shows 4 GS raster threads at ~25% each), which will be too slow on a
   phone. Porting the bridge (CMake target `ps2x_pgs` as an Android shared library, loaded with
   `dlopen`) is the main piece of work.
4. Input: raylib's Android touch/keys go through `PSPadBackend`; the SDL3 controller path is
   Windows-only (`PS2X_IS_ANDROID` skips it). A gamepad mapping for Android controllers is
   needed.
5. Settings/logs: `PS2X_USER_DIR` defaults to `%LOCALAPPDATA%` on Windows; on Android it should
   be the app's files directory.
6. Size: strip the library for the APK (`llvm-strip`), keep the unstripped one for symbolizing.
