# Third-party components and credits

This project builds on the work below. `build.py` downloads the upstream projects at fixed
commits and applies our changes from `port/patches`. Nothing from them is copied into this
repository except those patches.

## Built into the game

| Component | Licence | Used for |
|---|---|---|
| [PS2Recomp](https://github.com/ran-j/PS2Recomp) by ran-j and contributors, commit `eb8688b` | GPL-3.0 | the static recompiler and the PS2 runtime the game runs on; `port/patches/ps2recomp-ffx.patch` holds our changes |
| [paraLLEl-GS](https://github.com/Arntzen-Software/parallel-gs), Copyright (c) Hans-Kristian Arntzen, commit `cc6184a` | LGPL-3.0 | the PS2 graphics chip on Vulkan; built as its own library, `ps2x_pgs.dll`, which you can replace with your own build of the same interface; `port/patches/parallel-gs-ffx.patch` holds our changes |
| [Granite](https://github.com/Themaister/Granite), Copyright (c) 2017-2026 Hans-Kristian Arntzen | MIT | Vulkan backend used by paraLLEl-GS; `port/patches/granite-ffx.patch` |
| [FFmpeg](https://ffmpeg.org) (avcodec, avformat, avutil, swresample, swscale), prebuilt LGPL shared libraries from [ffmpeg-msvc-prebuilt](https://github.com/System233/ffmpeg-msvc-prebuilt) | LGPL-2.1+ | movie playback |
| FFmpeg's own dependencies in that package: libjxl, libwebp, brotli, OpenEXR / Imath, FreeType, HarfBuzz, SDL2, zlib | BSD-style, MIT, FTL, zlib (each its own) | loaded by FFmpeg |
| [raylib](https://github.com/raysan5/raylib) | zlib | window, input, audio output |
| [Dear ImGui](https://github.com/ocornut/imgui) | MIT | debug interface |
| [SDL3](https://github.com/libsdl-org/SDL), built from Granite's copy (`third_party/sdl3`) | zlib | game controllers |
| [ELFIO](https://github.com/serge1/ELFIO), [toml11](https://github.com/ToruNiina/toml11), [{fmt}](https://github.com/fmtlib/fmt), [rabbitizer](https://github.com/Decompollaborate/rabbitizer), [libdwarf](https://github.com/davea42/libdwarf-code), [sse2neon](https://github.com/DLTcollab/sse2neon), [rlImGui](https://github.com/raylib-extras/rlImGui) | MIT, BSD, LGPL-2.1 (libdwarf, recompiler only) | the recompiler and runtime (fetched by PS2Recomp's CMake files) |
| Microsoft Visual C++ runtime | Visual Studio licence terms | redistributed next to the exe |

The libraries the build downloads come from the projects' own repositories and releases, through
PS2Recomp's and paraLLEl-GS's CMake files. The game folder's `LICENSES` folder lists them.

## Used for the code map

- **[FFXDataParser](https://github.com/Karifean/FFXDataParser)** by Karifean, MIT licence. Part of
  the event-script function names and the battle property names in `map/` (`map/event-vm.md`,
  `map/structs/btlchr-properties.csv`) come from its `ScriptConstants` and `ScriptCallTargetLib`.
  Where the game's code shows what an id does, it agreed (exceptions are noted in
  `map/event-vm.md`). Notice:

  > MIT License
  >
  > Copyright (c) 2026 Karifean
  >
  > Permission is hereby granted, free of charge, to any person obtaining a copy of this software
  > and associated documentation files (the "Software"), to deal in the Software without
  > restriction, including without limitation the rights to use, copy, modify, merge, publish,
  > distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the
  > Software is furnished to do so, subject to the following conditions:
  >
  > The above copyright notice and this permission notice shall be included in all copies or
  > substantial portions of the Software.
  >
  > THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING
  > BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
  > NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM,
  > DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
  > OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

- [Ghidra](https://github.com/NationalSecurityAgency/ghidra) (Apache-2.0) made the function
  lists in `recomp/` (scripts in `scripts/ghidra`). You don't need it to build.

## The game

FINAL FANTASY X © SQUARE ENIX CO., LTD. This project contains none of the game's code, data,
text, images or sound. You supply them from your own disc, and the build reads them on your PC
only. FINAL FANTASY is a registered trademark of Square Enix Holdings Co., Ltd. This project is
not affiliated with or endorsed by Square Enix or Sony Interactive Entertainment.
