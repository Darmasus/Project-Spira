// Final Fantasy X (USA) runtime overrides for SLUS_203.12.
//
// FFX streams almost all of its data by raw disc sector rather than through
// ISO9660 file names, so the runtime needs the full disc image, not just the
// extracted root files. The image path comes from PS2X_CD_IMAGE when set,
// otherwise the ISO one directory above the extracted ELF.
#include "game_overrides.h"
#include "ffx_structs.h"
#include "ffx_function_names.h"
#include "ffx_btl_properties.h"
#include "runtime/ps2_widescreen.h"
#include "runtime/ps2_disc.h"
#include "runtime/ps2_skip.h"
#include "runtime/ps2_game_keys.h"
#include "runtime/ps2_game_menu.h"
#include "runtime/ps2_speed.h"
#include "runtime/ps2_voice_tap.h"
#include "ps2_runtime.h"
#include "runtime/ee_scheduler.h"
#include "ps2_runtime_macros.h"
#include <ps2_recompiled_functions.h>

#include <algorithm>
#include <atomic>
#include <bitset>
#include <cctype>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <iostream>
#include <string>
#include <tuple>
#include <unordered_map>
#include <vector>

void ps2HitchFrameEnd(double workMs, double throttledMs, double idleMs); // ps2_hitch.cpp (PS2X_HITCH_MS)
void ps2CoverageSetPhase(const char *phase); // ps2_profiler.cpp (PS2X_COVERAGE)
void ps2CoverageSetContext(uint32_t context); // ps2_profiler.cpp (PS2X_COVERAGE)

void ps2GsDrawLogNote(const char *text); // runtime gs_frontend.cpp

namespace
{
    constexpr uint32_t kFfxUsaEntry = 0x00100008u;
    constexpr uint32_t kFfxUsaCrc32 = 0x16A75C59u;

    // PS2X_FFX_TRACE_UPLOADS: notes each call of the texture-upload routine
    // FUN_002cc600 and its callers (with $ra) in the PS2X_GS_DRAWLOG capture.
    template <uint32_t Address, void (*Original)(uint8_t *, R5900Context *, PS2Runtime *)>
    void tracedUploadCall(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        char note[96];
        std::snprintf(note, sizeof(note), "call 0x%06x ra=0x%08x a0=0x%08x a1=0x%08x", Address, GPR_U32(ctx, 31),
                      GPR_U32(ctx, 4), GPR_U32(ctx, 5));
        ps2GsDrawLogNote(note);
        Original(rdram, ctx, runtime);
    }

    std::filesystem::path locateDiscImage(const std::filesystem::path &elfDirectory)
    {
        if (const char *fromEnv = std::getenv("PS2X_CD_IMAGE"); fromEnv && *fromEnv)
        {
            return fromEnv;
        }

        std::error_code ec;
        for (const auto &entry : std::filesystem::directory_iterator(elfDirectory.parent_path(), ec))
        {
            if (entry.is_regular_file(ec) && entry.path().extension() == ".iso")
            {
                return entry.path();
            }
        }
        return {};
    }

    // Bring-up tracing (PS2X_FFX_TRACE): logs each call to the wait-for-N-VBlanks
    // routine with its frame count, caller and the current VBlank counter.
    constexpr uint32_t kVBlankCounterAddress = 0x0076EDC0u;

    uint32_t readGuestU32(const uint8_t *rdram, uint32_t address)
    {
        uint32_t value = 0;
        std::memcpy(&value, rdram + (address & PS2_RAM_MASK), sizeof(value));
        return value;
    }

    void tracedWaitVBlanks(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        static uint32_t calls = 0;
        if (calls++ < 200u)
        {
            std::cerr << "[ffx] waitVBlanks n=" << GPR_S32(ctx, 4) << " counter="
                      << readGuestU32(rdram, kVBlankCounterAddress) << " ra=0x" << std::hex << GPR_U32(ctx, 31)
                      << std::dec << std::endl;
        }
        VSyncWait_0x2d10c8(rdram, ctx, runtime);
    }

    // fileio calls the runtime does not implement. Left as recompiled code they
    // RPC an IOP fileio server that is never bound and wait forever. With no PS2
    // HDD attached, every one of them answers -ENODEV, which FFX treats as
    // "HDD Enable:0".
    constexpr int32_t kEnodev = -19;

    void failFileCall(const char *name, uint8_t *rdram, R5900Context *ctx)
    {
        static std::vector<std::string> reported;
        if (std::find(reported.begin(), reported.end(), name) == reported.end())
        {
            reported.emplace_back(name);
            std::string path;
            const uint32_t pathAddress = GPR_U32(ctx, 4) & PS2_RAM_MASK;
            for (uint32_t i = 0; i < 64u && pathAddress + i < PS2_RAM_SIZE; ++i)
            {
                const char c = static_cast<char>(rdram[pathAddress + i]);
                if (c == '\0' || c < 0x20 || c > 0x7E)
                    break;
                path.push_back(c);
            }
            std::cerr << "[ffx] " << name << "(\"" << path << "\") -> ENODEV" << std::endl;
        }
        SET_GPR_S32(ctx, 2, kEnodev);
        ctx->pc = GPR_U32(ctx, 31);
    }

#define FFX_UNSUPPORTED_FILE_CALL(NAME) \
    void unsupported_##NAME(uint8_t *rdram, R5900Context *ctx, PS2Runtime *) { failFileCall(#NAME, rdram, ctx); }

    FFX_UNSUPPORTED_FILE_CALL(sceIoctl2)
    FFX_UNSUPPORTED_FILE_CALL(sceMkdir)
    FFX_UNSUPPORTED_FILE_CALL(sceFormat)
    FFX_UNSUPPORTED_FILE_CALL(sceAddDrv)
    FFX_UNSUPPORTED_FILE_CALL(sceDopen)
    FFX_UNSUPPORTED_FILE_CALL(sceDclose)
    FFX_UNSUPPORTED_FILE_CALL(sceDread)
    FFX_UNSUPPORTED_FILE_CALL(sceGetstat)
    FFX_UNSUPPORTED_FILE_CALL(sceChstat)
    FFX_UNSUPPORTED_FILE_CALL(sceRename)
    FFX_UNSUPPORTED_FILE_CALL(sceSync)
    FFX_UNSUPPORTED_FILE_CALL(sceMount)
    FFX_UNSUPPORTED_FILE_CALL(sceLseek64)
    FFX_UNSUPPORTED_FILE_CALL(sceDevctl)
    FFX_UNSUPPORTED_FILE_CALL(sceSymlink)
    FFX_UNSUPPORTED_FILE_CALL(sceReadlink)

#undef FFX_UNSUPPORTED_FILE_CALL

    // sceCdPause (0x2DEDC8) without the N-command callback. FFX registers a CD callback
    // only for movies (FUN_0015b550 records the last completed function code at
    // 0x575cc0); closing a movie (script call 0xB004, FUN_001587f0) pauses the drive and
    // then, in the same call, waits for that code to say "read finished" (1). On hardware
    // the pause completes milliseconds later, after that check. The runtime stub's
    // callback (7) arrived first; the movie thread then saw "busy", reset the code to 0
    // and nothing ever set it again: black screen with music after the Besaid Cloister
    // FMV. Nothing in FFX waits for the pause callback itself.
    void ffxCdPause(uint8_t *, R5900Context *ctx, PS2Runtime *)
    {
        std::cerr << "[ffx] movie close: sceCdPause (no callback)" << std::endl;
        SET_GPR_S32(ctx, 2, 1);
        ctx->pc = GPR_U32(ctx, 31);
    }

    // Scene skip (Start, then Select; runtime/ps2_skip.h). FFX's event system keeps its
    // state in the word at *0x5721d0: bit 1 = the player has control (free roam, swim
    // and other controllable moments), bit 31 = battle. Anything else with control off is
    // a scene: cutscenes, dialogue, movies, the opening.
    constexpr uint32_t kEventContextPtr = 0x005721D0u;
    constexpr uint32_t kPauseFlag = 0x0057371Au;     // byte, set by the pause loop FUN_002425f8
    constexpr uint32_t kTextBoxState = 0x00572444u;  // 1 opening, 2 waiting for a button, 3 closing
    constexpr uint32_t kMoviePlaying = 0x00573C50u;  // movie system state (0 = none)
    constexpr uint32_t kMovieState = 0x00573C54u;
    constexpr uint32_t kMovieFlags = 0x000505C0u;    // +movie state: 8 stop, 0x1000 last frame

    bool ffxInScene(const uint8_t *rdram)
    {
        const uint32_t context = readGuestU32(rdram, kEventContextPtr);
        if (context == 0u || context >= PS2_RAM_SIZE)
            return false;
        const uint32_t state = readGuestU32(rdram, context);
        // 0x400: title screen and loading from it (no scene to skip there).
        return (state & 0x2u) == 0u && (state & 0x80000000u) == 0u && (state & 0x400u) == 0u;
    }

    bool ffxPaused(const uint8_t *rdram)
    {
        return rdram[kPauseFlag] != 0u;
    }

    bool ffxWaitsForConfirm(const uint8_t *rdram)
    {
        return readGuestU32(rdram, kTextBoxState) == 2u;
    }

    // Logic ticks per rendered frame (FUN_00116068): 1, or more for the developers'
    // fast mode (debug pad; its preset at 0x563482 is 6). Skipping runs many ticks per
    // frame, so the scene plays out with a fraction of the drawing.
    constexpr uint32_t kLogicTicksPerFrame = 0x0030096Cu;
    // 16: the drawing each frame still costs while skipping, so fewer frames go faster
    // (8: 6.8 s, 16: 3.5 s for the first Zanarkand scene; 32 is no faster, and 64 slows
    // the skip's own per-frame checks). PS2X_SKIP_TICKS=<n> (1-120; the byte is signed).
    uint8_t ffxSkipTicksPerFrame()
    {
        static const uint8_t ticks = []
        {
            const char *e = std::getenv("PS2X_SKIP_TICKS");
            return static_cast<uint8_t>(std::clamp(e ? std::atoi(e) : 16, 1, 120));
        }();
        return ticks;
    }
    uint8_t g_ffxTicksBeforeSkip = 1u;

    void ffxSkipBegin(uint8_t *rdram)
    {
        g_ffxTicksBeforeSkip = std::max<uint8_t>(1u, rdram[kLogicTicksPerFrame]);
        rdram[kLogicTicksPerFrame] = ffxSkipTicksPerFrame();
    }

    // Movies play in real time even at full speed: stop each one as it starts, the way
    // the script's own "close movie" call does (flag 8). Scripts also follow the movie's
    // frame number (call 0xB003 -> 0x30a45c, set each frame from +0x50528), so the movie
    // is moved to its last frame and marked as there (0x1000), like FFX's own watchdog
    // for a stuck movie (FUN_001576b0).
    constexpr uint32_t kMovieFrame = 0x00050528u;
    constexpr uint32_t kMovieFrameCount = 0x00050708u;

    void ffxSkipDuring(uint8_t *rdram)
    {
        const uint32_t movie = readGuestU32(rdram, kMovieState);
        // PS2X_SKIP_TRACE=1: the movie player's state whenever it changes.
        static const bool trace = std::getenv("PS2X_SKIP_TRACE") != nullptr;
        if (trace)
        {
            static uint32_t last[4] = {~0u, ~0u, ~0u, ~0u};
            const bool valid = movie != 0u && movie + kMovieFrameCount + 4u <= PS2_RAM_SIZE;
            const uint32_t now[4] = {readGuestU32(rdram, kMoviePlaying), movie,
                                     valid ? readGuestU32(rdram, movie + kMovieFlags) : 0u,
                                     valid ? readGuestU32(rdram, movie + kMovieFrameCount) : 0u};
            if (std::memcmp(now, last, sizeof(now)) != 0)
            {
                std::fprintf(stderr, "[ffx] skip: movie playing=%x state=%x flags=%x frames=%u\n", now[0], now[1], now[2], now[3]);
                std::memcpy(last, now, sizeof(now));
            }
        }
        if (readGuestU32(rdram, kMoviePlaying) == 0u || movie == 0u || movie + kMovieFrameCount + 4u > PS2_RAM_SIZE)
            return;
        uint32_t flags = readGuestU32(rdram, movie + kMovieFlags);
        const uint32_t frames = readGuestU32(rdram, movie + kMovieFrameCount);
        if ((flags & 0x8008u) != 0u || frames == 0u)
            return; // already stopping or finished, or not started yet
        flags |= 0x1008u;
        std::memcpy(rdram + movie + kMovieFlags, &flags, sizeof(flags));
        std::memcpy(rdram + movie + kMovieFrame, &frames, sizeof(frames));
        std::cerr << "[ffx] skip: movie stopped (" << frames << " frames)" << std::endl;
    }

    // Scene progress for the skip's stall check: every event-script thread's position and
    // wait state (worker table at *(context + 0x1c), see the event VM notes), the text box
    // and the movie frame.
    uint64_t ffxSceneProgress(const uint8_t *rdram)
    {
        const uint32_t context = readGuestU32(rdram, kEventContextPtr);
        if (context == 0u || context + 0x20u >= PS2_RAM_SIZE)
            return 0u;
        auto half = [rdram](uint32_t a) { uint16_t v; std::memcpy(&v, rdram + a, 2); return uint32_t(v); };
        const uint32_t count = half(context + 0x0C), c14 = half(context + 0x14), c16 = half(context + 0x16),
                       c18 = half(context + 0x18), base = readGuestU32(rdram, context + 0x1C);
        const uint32_t big = count - std::min(count, c14 + c16 + c18);
        uint64_t hash = 1469598103934665603ull;
        auto mix = [&hash](uint64_t v) { hash = (hash ^ v) * 1099511628211ull; };
        for (uint32_t i = 0; i < count && i < 256u; ++i)
        {
            uint32_t worker = base, j = i;
            if (j < big) worker += j * 0xB58u;
            else if ((j -= big, worker += big * 0xB58u, j < c16)) worker += j * 0x558u;
            else if ((j -= c16, worker += c16 * 0x558u, j < c14)) worker += j * 0x5B8u;
            else worker += c14 * 0x5B8u + (j - c14) * 0x2E8u;
            if (worker == 0u || worker + 0x12Cu + 9u * 0x4Cu >= PS2_RAM_SIZE)
                break;
            for (uint32_t slot = 0; slot < 9u; ++slot)
            {
                const uint32_t thread = worker + 0x12Cu + slot * 0x4Cu;
                mix(readGuestU32(rdram, thread + 0x18u));              // script position
                mix(readGuestU32(rdram, thread + 0x1Cu));              // call / request wait state
            }
        }
        mix(readGuestU32(rdram, kTextBoxState));
        const uint32_t movie = readGuestU32(rdram, kMovieState);
        if (movie != 0u && movie + kMovieFrame + 4u <= PS2_RAM_SIZE)
            mix(readGuestU32(rdram, movie + kMovieFrame));
        return hash;
    }

    // PS2X_FFX_FAST_SKIP=1 (experiment, map/skip-waits.md): while a scene skip runs, the
    // script waits that only pace a scene end at once: frame waits (native 0000), one-shot
    // animation waits (5003, 501E, 5049: actor +0x742) and camera-move waits (601A, 6038).
    // Walks and turns (001A, 001B) still run to their targets, so actors end where the
    // scene puts them. Each hook replaces the native's poll; "done" is the poll's own value.
    struct FfxFastWait
    {
        uint32_t address;
        uint32_t done;
        PS2Runtime::RecompiledFunction original;
    };
    FfxFastWait g_ffxFastWaits[] = {
        {0x00126D28u, 1u, nullptr}, // 0000 ev_Wait (a1 = the call's frame counter)
        {0x001506B8u, 5u, nullptr}, // 5003 ev_WaitActorAnim
        {0x00150F58u, 5u, nullptr}, // 501E ev_WaitActorAnimB
        {0x00152138u, 5u, nullptr}, // 5049 ev_WaitActorAnimC
        {0x00155330u, 5u, nullptr}, // 601A ev_CamWaitPart1
        {0x00155800u, 5u, nullptr}, // 6038 ev_CamWaitPart0
    };
    uint64_t g_ffxFastWaitsEnded = 0u;

    template <size_t I>
    void ffxFastWait(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const FfxFastWait &wait = g_ffxFastWaits[I];
        if (!ps2_skip::active())
        {
            wait.original(rdram, ctx, runtime);
            return;
        }
        if constexpr (I == 0)
        {
            const uint32_t counter = GPR_U32(ctx, 5) & 0x01FFFFFFu;
            if (counter + 4u <= PS2_RAM_SIZE)
                std::memset(rdram + counter, 0, 4u);
        }
        ++g_ffxFastWaitsEnded;
        SET_GPR_U32(ctx, 2, wait.done);
        ctx->pc = GPR_U32(ctx, 31);
    }

    void installFastSkip(PS2Runtime &runtime)
    {
        const char *on = std::getenv("PS2X_FFX_FAST_SKIP");
        if (!on || !*on || std::string(on) == "0")
            return;
        constexpr PS2Runtime::RecompiledFunction hooks[] = {&ffxFastWait<0>, &ffxFastWait<1>, &ffxFastWait<2>,
                                                            &ffxFastWait<3>, &ffxFastWait<4>, &ffxFastWait<5>};
        static_assert(std::size(hooks) == std::size(g_ffxFastWaits));
        for (size_t i = 0; i < std::size(g_ffxFastWaits); ++i)
        {
            g_ffxFastWaits[i].original = runtime.lookupFunction(g_ffxFastWaits[i].address);
            runtime.replaceFunction(g_ffxFastWaits[i].address, hooks[i]);
        }
        std::cerr << "[fastskip] on" << std::endl;
    }

    void ffxSkipEnd(uint8_t *rdram)
    {
        rdram[kLogicTicksPerFrame] = g_ffxTicksBeforeSkip;
        if (g_ffxFastWaitsEnded != 0u)
        {
            std::fprintf(stderr, "[fastskip] %llu waits ended early\n", static_cast<unsigned long long>(g_ffxFastWaitsEnded));
            g_ffxFastWaitsEnded = 0u;
        }
        // PS2X_SKIP_DUMP=<path prefix>: EE RAM at each skip end -> <prefix>-<n>.bin, to compare
        // the game state a skip leaves (scripts: diff the save RAM block 0x3162e0, 0x64a0 bytes).
        static unsigned dumps = 0u;
        if (const char *prefix = std::getenv("PS2X_SKIP_DUMP"))
        {
            const std::string path = std::string(prefix) + "-" + std::to_string(++dumps) + ".bin";
            if (std::FILE *f = std::fopen(path.c_str(), "wb"))
            {
                std::fwrite(rdram, 1, PS2_RAM_SIZE, f);
                std::fclose(f);
                std::fprintf(stderr, "[skip] RAM -> %s\n", path.c_str());
            }
        }
    }

    struct FunctionBinding
    {
        uint32_t address;
        PS2Runtime::RecompiledFunction function;
    };

    // Entry addresses in SLUS_203.12, from the analyzer's SDK signature matches.
    constexpr FunctionBinding kUnsupportedFileCalls[] = {
        {0x002FA460u, &unsupported_sceIoctl2},
        {0x002FA800u, &unsupported_sceMkdir},
        {0x002FA9D0u, &unsupported_sceFormat},
        {0x002FAC40u, &unsupported_sceAddDrv},
        {0x002FAD80u, &unsupported_sceDopen},
        {0x002FAE48u, &unsupported_sceDclose},
        {0x002FAFB0u, &unsupported_sceDread},
        {0x002FB108u, &unsupported_sceGetstat},
        {0x002FB2A8u, &unsupported_sceChstat},
        {0x002FB4E8u, &unsupported_sceRename},
        {0x002FB6F8u, &unsupported_sceSync},
        {0x002FB890u, &unsupported_sceMount},
        {0x002FBB20u, &unsupported_sceLseek64},
        {0x002FBD58u, &unsupported_sceDevctl},
        {0x002FBF88u, &unsupported_sceSymlink},
        {0x002FC168u, &unsupported_sceReadlink},
    };

    // Sound-driver command handshake: FUN_0024f098 sends [1, ++sent] to IOP RPC
    // 0x1001 with end function FUN_0024ef20, which copies the IOP's reply word
    // into the acknowledged counter that FUN_0024efc0 spins on.
    constexpr uint32_t kSoundSentCounter = 0x00323DF0u;
    constexpr uint32_t kSoundAckCounter = 0x00323DF4u;
    constexpr uint32_t kSoundSendBufferPtr = 0x00323DFCu;
    constexpr uint32_t kSoundReplyBufferPtr = 0x00323E04u;

    void dumpWords(const char *label, const uint8_t *rdram, uint32_t address, uint32_t count)
    {
        std::cerr << "  " << label << " @0x" << std::hex << address << ":";
        for (uint32_t i = 0; i < count; ++i)
        {
            std::cerr << " " << readGuestU32(rdram, address + i * 4u);
        }
        std::cerr << std::dec << std::endl;
    }

    void tracedSoundAck(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        std::cerr << "[ffx] soundAck sent=" << readGuestU32(rdram, kSoundSentCounter)
                  << " ack(before)=" << readGuestU32(rdram, kSoundAckCounter) << std::endl;
        dumpWords("send", rdram, readGuestU32(rdram, kSoundSendBufferPtr), 4u);
        dumpWords("reply", rdram, readGuestU32(rdram, kSoundReplyBufferPtr), 4u);
        SoundReplyHandle_0x24ef20(rdram, ctx, runtime);
        std::cerr << "[ffx] soundAck ack(after)=" << readGuestU32(rdram, kSoundAckCounter) << std::endl;
    }

    // Render-context matrices FUN_00175528 uploads to VU1 every frame: the
    // projection (+0x67f50, VU 0x08) and the camera (+0x67f90, VU 0x0c).
    void dumpMatrix(const char *label, const uint8_t *rdram, uint32_t address)
    {
        std::cerr << "  " << label << " @0x" << std::hex << address << std::dec << ":";
        for (uint32_t i = 0; i < 16u; ++i)
        {
            const uint32_t bits = readGuestU32(rdram, address + i * 4u);
            float value = 0.0f;
            std::memcpy(&value, &bits, sizeof(value));
            std::cerr << (i % 4u == 0u ? " |" : " ") << value;
        }
        std::cerr << std::endl;
    }

    float readGuestF32(const uint8_t *rdram, uint32_t address)
    {
        const uint32_t bits = readGuestU32(rdram, address);
        float value = 0.0f;
        std::memcpy(&value, &bits, sizeof(value));
        return value;
    }

    // One-line matrix summary: rotation row 0 and translation row.
    void summarizeMatrix(const uint8_t *rdram, uint32_t address)
    {
        std::cerr << " r0=(" << readGuestF32(rdram, address) << ',' << readGuestF32(rdram, address + 4u) << ','
                  << readGuestF32(rdram, address + 8u) << ") t=(" << readGuestF32(rdram, address + 48u) << ','
                  << readGuestF32(rdram, address + 52u) << ',' << readGuestF32(rdram, address + 56u) << ')';
    }

    uint32_t g_traceLines = 0u;
    bool g_uploadSeen = false;

    void tracedMatrixUpload(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        g_uploadSeen = true;
        if (g_traceLines++ < 400u)
        {
            std::cerr << "[ffx] upload ctx=0x" << std::hex << GPR_U32(ctx, 4) << std::dec << " camera";
            summarizeMatrix(rdram, GPR_U32(ctx, 4) + 0x67F90u);
            std::cerr << std::endl;
        }
        MapFrustumBuild_0x175528(rdram, ctx, runtime);
    }

    // FUN_00172ca8(camera): camera x matrix@0x5e3d50 -> the three VU camera slots.
    void tracedCameraUpdate(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const bool trace = g_uploadSeen && g_traceLines++ < 400u;
        const uint32_t source = GPR_U32(ctx, 4);
        if (trace)
        {
            std::cerr << "[ffx] cameraUpdate src=0x" << std::hex << source << " ra=0x" << GPR_U32(ctx, 31)
                      << std::dec << " src";
            if (source != 0u)
                summarizeMatrix(rdram, source);
            std::cerr << std::endl;
        }
        CameraUpload_0x172ca8(rdram, ctx, runtime);
    }

    // newlib cosf/sinf feeding the look-at camera's roll (FUN_001ac0d8).
    template <void (*Original)(uint8_t *, R5900Context *, PS2Runtime *)>
    void tracedTrig(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime, const char *name)
    {
        static uint32_t calls = 0;
        const float input = ctx->f[12];
        const uint32_t caller = GPR_U32(ctx, 31);
        Original(rdram, ctx, runtime);
        if (calls++ < 60u)
            std::cerr << "[ffx] " << name << "(" << input << ") = " << ctx->f[0] << " ra=0x" << std::hex << caller
                      << std::dec << std::endl;
    }

    void tracedCosf(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        tracedTrig<&cosf_0x2e56f0>(rdram, ctx, runtime, "cosf");
    }

    void tracedSinf(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        tracedTrig<&sinf_0x2e5a68>(rdram, ctx, runtime, "sinf");
    }

    // FUN_001ac0d8(roll, out, eye, target, up): look-at camera builder.
    void dumpVector(const char *label, const uint8_t *rdram, uint32_t address)
    {
        std::cerr << ' ' << label << "=(" << readGuestF32(rdram, address) << ',' << readGuestF32(rdram, address + 4u)
                  << ',' << readGuestF32(rdram, address + 8u) << ',' << readGuestF32(rdram, address + 12u) << ')';
    }

    void tracedLookAt(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        static uint32_t logged = 0;
        static uint32_t calls = 0;
        static float lastEye[3] = {};
        ++calls;
        const uint32_t eye = GPR_U32(ctx, 5);
        const uint32_t target = GPR_U32(ctx, 6);
        const float eyeNow[3] = {readGuestF32(rdram, eye), readGuestF32(rdram, eye + 4u), readGuestF32(rdram, eye + 8u)};
        const bool degenerate = eyeNow[0] == readGuestF32(rdram, target) && eyeNow[1] == readGuestF32(rdram, target + 4u) &&
                                eyeNow[2] == readGuestF32(rdram, target + 8u);
        const bool moved = std::memcmp(eyeNow, lastEye, sizeof(lastEye)) != 0;
        std::memcpy(lastEye, eyeNow, sizeof(lastEye));
        if ((degenerate || moved) && logged++ < 80u)
        {
            std::cerr << "[ffx] lookAt#" << calls << (degenerate ? " DEGENERATE" : "") << " roll=" << ctx->f[12]
                      << " ra=0x" << std::hex << GPR_U32(ctx, 31) << std::dec;
            dumpVector("eye", rdram, GPR_U32(ctx, 5));
            dumpVector("target", rdram, GPR_U32(ctx, 6));
            dumpVector("up", rdram, GPR_U32(ctx, 7));
            std::cerr << " @eye=0x" << std::hex << GPR_U32(ctx, 5) << " @target=0x" << GPR_U32(ctx, 6) << std::dec
                      << std::endl;
        }
        CameraViewMatrixBuild_0x1ac0d8(rdram, ctx, runtime);
    }

    // PS2X_FFX_FACE_CAM=<chr hex>,<bone>,<front bone>,<distance>: a debugging camera for
    // looking at a model's face: the look-at camera (FUN_001ac0d8: a1 eye, a2 target) is
    // pointed at the front bone of the first actor of that chr, from <distance> units out
    // along head bone -> front bone. Bones are read in model space (node +0xc0) and moved
    // to the world by the actor's matrix (+0x1f0, rows, translation in the last). Several
    // faces, separated by ';', take turns every PS2X_FFX_FACE_CAM_CYCLE seconds (default 4).
    // Only cameras within PS2X_FFX_FACE_CAM_REACH units of their target (default 500: the
    // field's view camera, not a top-down one far above) are moved.
    void faceCamLookAt(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        static const std::vector<std::vector<float>> specs = []
        {
            std::vector<std::vector<float>> all;
            const char *p = std::getenv("PS2X_FFX_FACE_CAM");
            while (p && *p)
            {
                std::vector<float> v;
                for (int k = 0; *p && k < 4; ++k)
                {
                    char *end = nullptr;
                    v.push_back(k == 0 ? float(std::strtoul(p, &end, 16)) : std::strtof(p, &end));
                    p = (*end == ',') ? end + 1 : end;
                }
                all.push_back(v);
                p = (*p == ';') ? p + 1 : p + std::strlen(p);
            }
            return all;
        }();
        static const double cycle = []
        {
            const char *env = std::getenv("PS2X_FFX_FACE_CAM_CYCLE");
            return env ? std::max(0.5, std::atof(env)) : 4.0;
        }();
        static const float reach = []
        {
            const char *env = std::getenv("PS2X_FFX_FACE_CAM_REACH");
            return env ? std::strtof(env, nullptr) : 500.0f;
        }();
        static const auto camStart = std::chrono::steady_clock::now();
        const size_t turn =
            specs.empty() ? 0
                          : size_t(std::chrono::duration<double>(std::chrono::steady_clock::now() - camStart).count() / cycle) %
                                specs.size();
        static const std::vector<float> none;
        const std::vector<float> &spec = specs.empty() ? none : specs[turn];
        // Only the view camera: others (a top-down one far above its target) stay.
        const float gameEye[3] = {readGuestF32(rdram, GPR_U32(ctx, 5)), readGuestF32(rdram, GPR_U32(ctx, 5) + 4u),
                                  readGuestF32(rdram, GPR_U32(ctx, 5) + 8u)};
        const float gameTarget[3] = {readGuestF32(rdram, GPR_U32(ctx, 6)), readGuestF32(rdram, GPR_U32(ctx, 6) + 4u),
                                     readGuestF32(rdram, GPR_U32(ctx, 6) + 8u)};
        const float gameDistance = std::sqrt((gameEye[0] - gameTarget[0]) * (gameEye[0] - gameTarget[0]) +
                                             (gameEye[1] - gameTarget[1]) * (gameEye[1] - gameTarget[1]) +
                                             (gameEye[2] - gameTarget[2]) * (gameEye[2] - gameTarget[2]));
        static uint32_t listed = 0;
        if (gameDistance < reach && (listed++ % 300u) == 0u)
        {
            uint32_t actors, count;
            std::memcpy(&actors, rdram + 0x2FD6E4u, 4);
            std::memcpy(&count, rdram + 0x2FD6E8u, 4);
            std::fprintf(stderr, "[ffx-facecam] actors:");
            for (uint32_t i = 0; actors && i < count && i < 256u; ++i)
            {
                const uint32_t actor = actors + i * 0x840u;
                uint16_t id;
                std::memcpy(&id, rdram + (actor & PS2_RAM_MASK), 2);
                if (rdram[(actor + 2u) & PS2_RAM_MASK])
                    std::fprintf(stderr, " %04x", id);
            }
            std::fprintf(stderr, "\n");
        }
        if (spec.size() == 4 && gameDistance < reach)
        {
            uint32_t actors, count;
            std::memcpy(&actors, rdram + 0x2FD6E4u, 4);
            std::memcpy(&count, rdram + 0x2FD6E8u, 4);
            for (uint32_t i = 0; actors && i < count && i < 256u; ++i)
            {
                const uint32_t actor = actors + i * 0x840u;
                uint16_t id;
                std::memcpy(&id, rdram + (actor & PS2_RAM_MASK), 2);
                if (!rdram[(actor + 2u) & PS2_RAM_MASK] || id != uint16_t(spec[0]))
                    continue;
                uint32_t nodes;
                std::memcpy(&nodes, rdram + ((actor + 0x320u) & PS2_RAM_MASK), 4);
                if (!nodes)
                    break;
                float m[16];
                std::memcpy(m, rdram + ((actor + 0x1F0u) & PS2_RAM_MASK), sizeof(m));
                auto world = [&](uint32_t bone, float out[3])
                {
                    float p[3];
                    std::memcpy(p, rdram + ((nodes + bone * 0x140u + 0xC0u) & PS2_RAM_MASK), sizeof(p));
                    for (int k = 0; k < 3; ++k)
                        out[k] = p[0] * m[k] + p[1] * m[4 + k] + p[2] * m[8 + k] + m[12 + k];
                };
                float head[3], front[3];
                world(uint32_t(spec[1]), head);
                world(uint32_t(spec[2]), front);
                float dir[3] = {front[0] - head[0], front[1] - head[1], front[2] - head[2]};
                const float len = std::sqrt(dir[0] * dir[0] + dir[1] * dir[1] + dir[2] * dir[2]);
                if (len <= 0.0f)
                    break;
                float eye[3];
                for (int k = 0; k < 3; ++k)
                    eye[k] = front[k] + dir[k] / len * spec[3];
                static uint32_t logged = 0;
                if (logged++ % 120u == 0u)
                    std::fprintf(stderr, "[ffx-facecam] game eye (%.0f %.0f %.0f) target (%.0f %.0f %.0f) | head (%.0f %.0f %.0f) front (%.0f %.0f %.0f) actor at (%.0f %.0f %.0f)\n",
                                 readGuestF32(rdram, GPR_U32(ctx, 5)), readGuestF32(rdram, GPR_U32(ctx, 5) + 4u),
                                 readGuestF32(rdram, GPR_U32(ctx, 5) + 8u), readGuestF32(rdram, GPR_U32(ctx, 6)),
                                 readGuestF32(rdram, GPR_U32(ctx, 6) + 4u), readGuestF32(rdram, GPR_U32(ctx, 6) + 8u), head[0],
                                 head[1], head[2], front[0], front[1], front[2], m[12], m[13], m[14]);
                std::memcpy(rdram + (GPR_U32(ctx, 5) & PS2_RAM_MASK), eye, sizeof(eye));
                std::memcpy(rdram + (GPR_U32(ctx, 6) & PS2_RAM_MASK), front, sizeof(front));
                // PS2X_FFX_FACE_CAM_POSE=1: every 120 frames, the local pose of bones 99-143.
                static const bool pose = std::getenv("PS2X_FFX_FACE_CAM_POSE") != nullptr;
                static uint32_t frames = 0;
                if (pose && (frames++ % 120u) == 0u)
                {
                    std::fprintf(stderr, "[ffx-pose] actor %08x chr %04x frame %u\n", actor, id, frames - 1u);
                    for (uint32_t b = 99; b <= 143; ++b)
                    {
                        float f[9];
                        std::memcpy(f, rdram + ((nodes + b * 0x140u + 0xF0u) & PS2_RAM_MASK), 12);
                        std::memcpy(f + 3, rdram + ((nodes + b * 0x140u + 0x100u) & PS2_RAM_MASK), 12);
                        std::memcpy(f + 6, rdram + ((nodes + b * 0x140u + 0x110u) & PS2_RAM_MASK), 12);
                        std::fprintf(stderr, "[ffx-pose]   %3u %8.4f %8.4f %8.4f | %8.1f %8.1f %8.1f | %6.3f %6.3f %6.3f\n", b, f[0],
                                     f[1], f[2], f[3], f[4], f[5], f[6], f[7], f[8]);
                    }
                }
                break;
            }
        }
        CameraViewMatrixBuild_0x1ac0d8(rdram, ctx, runtime);
    }

    // PS2X_FFX_FACE_LOG=<file> (with PS2X_FFX_FPS): every game frame, the voice line playing
    // and the local pose of every bone of each party actor (chr 1-8 and their cutscene
    // versions 0x65-0x6c), for finding the bones that move the mouth. Records: "FRM0",
    // frame, voice clip, voice seconds (f32), actor count; per actor: address, chr id (u16),
    // bone count (u16), then per bone rotation, translation, scale (9 f32).
    void logFacePoses(const uint8_t *rdram)
    {
        static std::FILE *out = []
        {
            const char *path = std::getenv("PS2X_FFX_FACE_LOG");
            return path ? std::fopen(path, "wb") : nullptr;
        }();
        if (!out)
            return;
        static uint32_t frame = 0;
        ++frame;
        uint32_t actors, count;
        std::memcpy(&actors, rdram + 0x2FD6E4u, 4);
        std::memcpy(&count, rdram + 0x2FD6E8u, 4);
        std::vector<uint32_t> party;
        for (uint32_t i = 0; actors && i < count && i < 256u; ++i)
        {
            const uint32_t actor = actors + i * 0x840u;
            uint16_t id;
            std::memcpy(&id, rdram + (actor & PS2_RAM_MASK), 2);
            uint32_t nodes;
            std::memcpy(&nodes, rdram + ((actor + 0x320u) & PS2_RAM_MASK), 4);
            if (rdram[(actor + 2u) & PS2_RAM_MASK] && nodes && ((id >= 1u && id <= 8u) || (id >= 0x65u && id <= 0x6Cu)))
                party.push_back(actor);
        }
        const ps2_voice_tap::Playing voice = ps2_voice_tap::current();
        const float seconds = float(voice.seconds);
        const uint32_t head[4] = {0x304D5246u /* FRM0 */, frame, voice.clip, uint32_t(party.size())};
        std::fwrite(head, 4, 3, out);
        std::fwrite(&seconds, 4, 1, out);
        std::fwrite(&head[3], 4, 1, out);
        for (const uint32_t actor : party)
        {
            uint32_t block, nodes;
            uint16_t id, bones = 0;
            std::memcpy(&id, rdram + (actor & PS2_RAM_MASK), 2);
            std::memcpy(&block, rdram + ((actor + 0x1CCu) & PS2_RAM_MASK), 4);
            std::memcpy(&nodes, rdram + ((actor + 0x320u) & PS2_RAM_MASK), 4);
            if (block)
                std::memcpy(&bones, rdram + ((block + 10u) & PS2_RAM_MASK), 2);
            bones = std::min<uint16_t>(bones, 512u);
            std::fwrite(&actor, 4, 1, out);
            std::fwrite(&id, 2, 1, out);
            std::fwrite(&bones, 2, 1, out);
            for (uint32_t b = 0; b < bones; ++b)
                std::fwrite(rdram + ((nodes + b * 0x140u + 0xF0u) & PS2_RAM_MASK), 4, 3, out),
                    std::fwrite(rdram + ((nodes + b * 0x140u + 0x100u) & PS2_RAM_MASK), 4, 3, out),
                    std::fwrite(rdram + ((nodes + b * 0x140u + 0x110u) & PS2_RAM_MASK), 4, 3, out);
        }
        if (frame % 60u == 0u)
            std::fflush(out);
    }

    // PS2X_FFX_VOICE_WHO=1: at every voice line the game starts (FUN_002d4738, called by the
    // event script ops), the running script worker (*0x5721d0; workers 0x238 bytes from
    // 0x571248) and which actors hold a reference to it, for finding the speaker.
    PS2Runtime::RecompiledFunction g_ffxPlayVoice = nullptr;

    void logVoiceWho(const uint8_t *rdram, R5900Context *ctx)
    {
        uint32_t worker;
        std::memcpy(&worker, rdram + 0x5721D0u, 4);
        const uint32_t index = (worker - 0x571248u) / 0x238u;
        std::fprintf(stderr, "[voice-who] voice a0=%x worker %08x (index %u) ra %08x words:", GPR_U32(ctx, 4), worker, index,
                     GPR_U32(ctx, 31));
        for (uint32_t o = 0; o < 0x80u; o += 4u)
        {
            uint32_t w;
            std::memcpy(&w, rdram + ((worker + o) & PS2_RAM_MASK), 4);
            std::fprintf(stderr, " %x", w);
        }
        std::fprintf(stderr, "\n");
        uint32_t actors, count;
        std::memcpy(&actors, rdram + 0x2FD6E4u, 4);
        std::memcpy(&count, rdram + 0x2FD6E8u, 4);
        for (uint32_t i = 0; actors && i < count && i < 256u; ++i)
        {
            const uint32_t actor = actors + i * 0x840u;
            if (!rdram[(actor + 2u) & PS2_RAM_MASK])
                continue;
            uint16_t id;
            std::memcpy(&id, rdram + (actor & PS2_RAM_MASK), 2);
            std::string hits;
            for (uint32_t o = 0; o < 0x840u; o += 2u)
            {
                uint32_t w = 0;
                uint16_t h;
                std::memcpy(&h, rdram + ((actor + o) & PS2_RAM_MASK), 2);
                if (o % 4u == 0u)
                    std::memcpy(&w, rdram + ((actor + o) & PS2_RAM_MASK), 4);
                if (w == worker)
                    hits += " ptr@" + std::to_string(o);
                else if (o >= 4u && h == index && index < 200u && o % 4u == 0u)
                    hits += " idx@" + std::to_string(o);
            }
            std::fprintf(stderr, "[voice-who]   actor %u chr %04x%s\n", i, id, hits.c_str());
        }
    }

    // PS2X_FFX_FPS: FFX's frame loop waits for VBlank through FUN_002d10c8 once
    // per game frame, so its call rate is the game's frame rate.
    void countedWaitVBlanks(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        logFacePoses(rdram);
        using Clock = std::chrono::steady_clock;
        static Clock::time_point windowStart = Clock::now();
        static Clock::time_point lastFrame = Clock::now();
        static double slowestFrame = 0.0; // ms, the longest single game frame in the window
        // Pacing: the EE cycles guest code charged in each frame, as PS2 time, and how long the
        // scheduler held the game back because those cycles ran ahead of the clock.
        static double mostWork = 0.0, heldBack = 0.0;
        static EeScheduler::PacingStats lastPacing{};
        const EeScheduler::PacingStats &pacing = runtime->eeScheduler().pacingStats();
        const double workMs = static_cast<double>(pacing.workCycles - lastPacing.workCycles) * 1000.0 /
                              static_cast<double>(EeScheduler::kEeClockHz);
        const double throttledMs = static_cast<double>(pacing.throttledNs - lastPacing.throttledNs) / 1e6;
        const double idleMs = static_cast<double>(pacing.idleNs - lastPacing.idleNs) / 1e6;
        lastPacing = pacing;
        mostWork = std::max(mostWork, workMs);
        heldBack += throttledMs;
        static uint32_t frames = 0;
        ++frames;
        {
            const Clock::time_point now = Clock::now();
            slowestFrame = std::max(slowestFrame, std::chrono::duration<double, std::milli>(now - lastFrame).count());
            lastFrame = now;
        }
        ps2HitchFrameEnd(workMs, throttledMs, idleMs);
        // PS2X_FFX_MOVIE_LOG=1: the movie player's state (playing word, state pointer) on change.
        static const bool movieLog = std::getenv("PS2X_FFX_MOVIE_LOG") != nullptr;
        if (movieLog)
        {
            static uint32_t lastPlaying = ~0u, lastState = ~0u;
            const uint32_t playing = readGuestU32(rdram, 0x00573C50u), state = readGuestU32(rdram, 0x00573C54u);
            if (playing != lastPlaying || state != lastState)
            {
                static const Clock::time_point logStart = Clock::now();
                const double t = std::chrono::duration<double>(Clock::now() - logStart).count();
                std::cerr << "[ffx] movie t=" << t << " playing=" << std::hex << playing << " state=" << state << std::dec << std::endl;
                lastPlaying = playing;
                lastState = state;
            }
        }
        // PS2X_COVERAGE_AUTO=1 (with PS2X_COVERAGE): name the coverage phase from the game's
        // state each frame (event context word, movie, pause), and log that word on change,
        // so function coverage sorts itself by what the game is doing.
        static const bool coverageAuto = std::getenv("PS2X_COVERAGE") && std::getenv("PS2X_COVERAGE_AUTO");
        if (coverageAuto)
        {
            const uint32_t context = readGuestU32(rdram, kEventContextPtr);
            const uint32_t state = (context != 0u && context < PS2_RAM_SIZE) ? readGuestU32(rdram, context) : 0u;
            const char *phase = context == 0u ? "boot"
                                : (state & 0x400u) ? "title"
                                : (state & 0x80000000u) ? "battle"
                                : readGuestU32(rdram, kMoviePlaying) != 0u ? "movie"
                                : rdram[kPauseFlag] != 0u ? "pause"
                                : (state & 0x2u) ? "field"
                                                 : "scene";
            ps2CoverageSetPhase(phase);
            // Calls into interpreted code are tagged with the event whose code module is at
            // 0x1B00000 (the module loader FUN_001cd490 stores it at 0x316130).
            ps2CoverageSetContext(readGuestU32(rdram, 0x00316130u));
            static uint32_t lastState = ~0u;
            if (state != lastState)
            {
                std::fprintf(stderr, "[coverage] state %08x -> %s%c", state, phase, 10);
                lastState = state;
            }
        }
        ps2GsDrawLogNote("ffx frame end (vblank wait)");
        // PS2X_FFX_DUMP_RAM_AT=<seconds>: write EE RAM to ffx_ram.bin at the first frame end after that time.
        static const double dumpAt = std::getenv("PS2X_FFX_DUMP_RAM_AT") ? std::atof(std::getenv("PS2X_FFX_DUMP_RAM_AT")) : -1.0;
        static const Clock::time_point processStart = Clock::now();
        static bool dumped = false;
        if (!dumped && dumpAt >= 0.0 && std::chrono::duration<double>(Clock::now() - processStart).count() >= dumpAt)
        {
            dumped = true;
            if (std::FILE *f = std::fopen("ffx_ram.bin", "wb"))
            {
                std::fwrite(rdram, 1, PS2_RAM_SIZE, f);
                std::fclose(f);
                std::cerr << "[ffx] dumped EE RAM to ffx_ram.bin" << std::endl;
            }
        }
        const auto elapsed = std::chrono::duration<double>(Clock::now() - windowStart).count();
        if (elapsed >= 2.0)
        {
            std::cerr << "[ffx] fps=" << frames / elapsed << " slowest frame=" << static_cast<int>(slowestFrame) << " ms"
                      << " | most PS2 work in a frame=" << static_cast<int>(mostWork + 0.5) << " ms, held back "
                      << static_cast<int>(heldBack + 0.5) << " ms" << std::endl;
            frames = 0;
            slowestFrame = 0.0;
            mostWork = 0.0;
            heldBack = 0.0;
            windowStart = Clock::now();
        }
        VSyncWait_0x2d10c8(rdram, ctx, runtime);
    }

    // ---- Mod hooks by code map name -------------------------------------------------
    // ffxHook(runtime, "BtlApplyResult", &fn) puts fn in place of the named game function
    // (names: map/names.csv, compiled into port/ffx_function_names.h) and returns the game's
    // own function, which fn calls to run the original. nullptr when the name is unknown or
    // the function is not recompiled. Records: port/ffx_structs.h (map/structs).
    PS2Runtime::RecompiledFunction ffxHook(PS2Runtime &runtime, const char *name, PS2Runtime::RecompiledFunction fn)
    {
        const uint32_t address = ffx_names::addressOf(name);
        if (!address || !runtime.hasFunction(address))
        {
            std::fprintf(stderr, "[ffx-mod] no function %s\n", name);
            return nullptr;
        }
        PS2Runtime::RecompiledFunction original = runtime.lookupFunction(address);
        runtime.replaceFunction(address, fn);
        std::fprintf(stderr, "[ffx-mod] hooked %s (0x%06x)\n", name, address);
        return original;
    }

    // PS2X_FFX_COMBAT_LOG=1 (example mod, read-only): each hit applied to a battle character
    // (BtlApplyResult(attacker, .., target, ..)) is logged with the target's HP / MP / status
    // before and after, read through ffx::BtlChr.
    PS2Runtime::RecompiledFunction g_ffxApplyResult = nullptr;

    void ffxCombatLogApplyResult(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t attacker = GPR_U32(ctx, 4) & 0xffu, target = GPR_U32(ctx, 6) & 0xffu;
        const ffx::BtlChr *b = ffx::btlChr(rdram, target);
        const uint32_t hp = b ? b->hp : 0u, mp = b ? b->mp : 0u;
        const unsigned st = b ? b->status_flags : 0u, st2 = b ? b->status_flags2 : 0u;
        g_ffxApplyResult(rdram, ctx, runtime);
        if (b)
            std::fprintf(stderr, "[ffx-combat] %02x -> %02x hp %u -> %u/%u (%+d) mp %u -> %u/%u status %04x -> %04x, %04x -> %04x ctb %u od %u/%u\n",
                         attacker, target, hp, b->hp, b->max_hp, static_cast<int>(b->hp) - static_cast<int>(hp), mp, b->mp, b->max_mp, st,
                         static_cast<unsigned>(b->status_flags), st2, static_cast<unsigned>(b->status_flags2), static_cast<unsigned>(b->ctb),
                         static_cast<unsigned>(b->limit_gauge), static_cast<unsigned>(b->limit_gauge_max));
    }

    // ---- Game options (hotkeys; all off unless switched on) ------------------------------
    // F10 (PS2X_FFX_NO_ENCOUNTERS=1 at start): random encounters off. EventMapPrepare calls
    // BtlEncounterPick (0x1adb68) with the distance walked while the area allows random
    // battles; with the option on it returns at once (no distance counted, no roll), which is
    // what the No Encounters ability does through its flag 0x314227. Scripted battles and
    // the battles you start yourself are unaffected.
    PS2Runtime::RecompiledFunction g_ffxEncounterPick = nullptr;
    std::atomic<bool> g_ffxNoEncounters{false};

    void ffxEncounterPick(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        if (g_ffxNoEncounters.load(std::memory_order_relaxed))
        {
            static uint64_t skipped = 0;
            if (++skipped % 1800u == 0u)
                std::fprintf(stderr, "[ffx-option] encounters off: %llu encounter rolls skipped\n", static_cast<unsigned long long>(skipped));
            SET_GPR_U32(ctx, 2, 0u);
            ctx->pc = GPR_U32(ctx, 31);
            return;
        }
        g_ffxEncounterPick(rdram, ctx, runtime);
    }

    // Scene skip without drawing (experiment, PS2X_FFX_SKIP_NODRAW=<bits>): while a skip runs,
    // nothing reaches the screen, but the game still built every frame's draw packets. These
    // draw-only passes return at once during a skip instead (all void; none of them reaches
    // the RNG or writes game state outside their packet areas):
    //   ActorsDrawPass (0x10c798) actor packets, EffDrawFrame (0x2af8e8) effect layers,
    //   op_md_draw (0x2b4bf8) the effect model draw dispatcher.
    PS2Runtime::RecompiledFunction g_ffxActorsDrawPass = nullptr, g_ffxEffDrawFrame = nullptr, g_ffxMdDraw = nullptr;

    template <PS2Runtime::RecompiledFunction *Original>
    void ffxSkipNoDraw(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        if (ps2_skip::active())
        {
            ctx->pc = GPR_U32(ctx, 31);
            return;
        }
        (*Original)(rdram, ctx, runtime);
    }

    void installSkipNoDraw(PS2Runtime &runtime)
    {
        // PS2X_FFX_SKIP_NODRAW=<bits>: 1 actors, 2 effect layers, 4 effect models (0 = off)
        const char *e = std::getenv("PS2X_FFX_SKIP_NODRAW");
        // Measured on the new-game opening (14.4 s): actors 14.4 s (no gain), effect layers
        // 13.6 s but one save RAM byte (+0xbc) ends different, effect models stall the scene
        // (effect programs wait on their model draws). So it stays off by default.
        const int bits = e ? std::atoi(e) : 0;
        if (bits & 1)
            g_ffxActorsDrawPass = ffxHook(runtime, "ActorsDrawPass", &ffxSkipNoDraw<&g_ffxActorsDrawPass>);
        if (bits & 2)
            g_ffxEffDrawFrame = ffxHook(runtime, "EffDrawFrame", &ffxSkipNoDraw<&g_ffxEffDrawFrame>);
        if (bits & 4)
            g_ffxMdDraw = ffxHook(runtime, "op_md_draw", &ffxSkipNoDraw<&g_ffxMdDraw>);
    }

    // Battle boosters (options panel; off by default), applied once per frame on the game
    // thread while a battle runs (BattleActive = byte 0x314130) to the party's battle records:
    //   always overdrive: overdrive gauge kept full; HP/MP always full: living members' HP
    //   and MP kept at their maximum (KO stays KO).
    std::atomic<bool> g_ffxAlwaysOverdrive{false}, g_ffxFullHpMp{false}, g_ffxEnemyInfo{false};
    std::atomic<int> g_ffxApRate{1}, g_ffxGilRate{1};
    uint8_t *g_ffxRdram = nullptr;
    constexpr uint32_t kFfxBattleActive = 0x00314130u;

    void ffxBoostersFrame(uint8_t *rdram)
    {
        const bool overdrive = g_ffxAlwaysOverdrive.load(std::memory_order_relaxed);
        const bool full = g_ffxFullHpMp.load(std::memory_order_relaxed);
        if ((!overdrive && !full) || rdram[kFfxBattleActive] == 0u)
            return;
        for (uint32_t id = 0; id < 8u; ++id)
        {
            ffx::BtlChr *b = ffx::btlChr(rdram, id);
            if (!b || b->max_hp == 0u)
                continue;
            if (overdrive && b->limit_gauge_max != 0u)
                b->limit_gauge = b->limit_gauge_max;
            if (full && b->hp != 0u)
            {
                b->hp = b->max_hp;
                b->mp = b->max_mp;
            }
        }
    }

    // AP and Gil rates: BtlExpShare adds a defeated monster's AP into the per-character
    // "AP gained" words (0x31ca80 + chr*4); BattleRewardsCompute adds the Gil into 0x31cacc.
    // With a rate above 1x, whatever the call added is multiplied (capped at 999,999,999).
    PS2Runtime::RecompiledFunction g_ffxExpShare = nullptr, g_ffxRewards = nullptr;
    constexpr uint32_t kFfxApGained = 0x0031CA80u, kFfxGilGained = 0x0031CACCu;

    void ffxScaleGained(uint8_t *rdram, uint32_t address, uint32_t before, int rate)
    {
        uint32_t after;
        std::memcpy(&after, rdram + address, 4);
        if (rate <= 1 || after <= before)
            return;
        const uint64_t scaled = std::min<uint64_t>(before + uint64_t(after - before) * uint64_t(rate), 999999999u);
        const uint32_t v = static_cast<uint32_t>(scaled);
        std::memcpy(rdram + address, &v, 4);
        std::fprintf(stderr, "[ffx-option] reward x%d at 0x%06x: +%u -> +%u\n", rate, address, after - before, v - before);
    }

    void ffxExpShare(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        uint32_t before[18];
        std::memcpy(before, rdram + kFfxApGained, sizeof(before));
        g_ffxExpShare(rdram, ctx, runtime);
        const int rate = g_ffxApRate.load(std::memory_order_relaxed);
        for (uint32_t i = 0; i < 18u; ++i)
            ffxScaleGained(rdram, kFfxApGained + i * 4u, before[i], rate);
    }

    void ffxRewards(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        uint32_t before;
        std::memcpy(&before, rdram + kFfxGilGained, 4);
        g_ffxRewards(rdram, ctx, runtime);
        ffxScaleGained(rdram, kFfxGilGained, before, g_ffxGilRate.load(std::memory_order_relaxed));
    }

    // Enemy info overlay: every monster of the battle (battle records 0x14-0x1e) with HP / MP,
    // its elemental weaknesses and immunities and the overkill threshold, read from ffx::BtlChr.
    std::string ffxText(const uint8_t *s, size_t n)
    {
        static const char *punct = "0123456789 !\"#$%&'()*+,-./:;<=>?";
        std::string out;
        for (size_t i = 0; i < n && s[i]; ++i)
        {
            const uint8_t c = s[i];
            if (c >= 0x30 && c < 0x50)
                out += punct[c - 0x30];
            else if (c >= 0x50 && c < 0x6a)
                out += static_cast<char>('A' + (c - 0x50));
            else if (c >= 0x70 && c < 0x8a)
                out += static_cast<char>('a' + (c - 0x70));
        }
        return out;
    }

    std::string ffxElements(uint8_t bits)
    {
        static const char *names[] = {"fire", "ice", "thunder", "water", "holy"};
        std::string out;
        for (int i = 0; i < 5; ++i)
            if (bits & (1u << i))
                out += (out.empty() ? "" : " ") + std::string(names[i]);
        return out;
    }

    std::vector<std::string> ffxEnemyInfoLines()
    {
        std::vector<std::string> lines;
        uint8_t *rdram = g_ffxRdram;
        if (!rdram || !g_ffxEnemyInfo.load(std::memory_order_relaxed) || rdram[kFfxBattleActive] == 0u)
            return lines;
        for (uint32_t id = 0x14u; id < 0x1Fu; ++id)
        {
            const ffx::BtlChr *b = ffx::btlChr(rdram, id);
            if (!b || b->max_hp == 0u)
                continue;
            std::string name = ffxText(b->name, sizeof(b->name));
            if (name.empty())
                name = "Enemy " + std::to_string(id - 0x13u);
            std::string line = name + "  HP " + std::to_string(b->hp) + "/" + std::to_string(b->max_hp) + "  MP " + std::to_string(b->mp) +
                               "  overkill " + std::to_string(b->overkill_hp);
            lines.push_back(line);
            std::string el;
            if (const std::string w = ffxElements(b->element_weak); !w.empty())
                el += "weak: " + w;
            if (const std::string r = ffxElements(b->element_resist); !r.empty())
                el += std::string(el.empty() ? "" : "  ") + "resists: " + r;
            if (const std::string n0 = ffxElements(b->element_null); !n0.empty())
                el += std::string(el.empty() ? "" : "  ") + "immune: " + n0;
            if (const std::string a = ffxElements(b->element_absorb); !a.empty())
                el += std::string(el.empty() ? "" : "  ") + "absorbs: " + a;
            if (!el.empty())
                lines.push_back("   " + el);
        }
        return lines;
    }

    int ffxRateIndex(int rate) { return rate >= 4 ? 2 : rate >= 2 ? 1 : 0; }
    int ffxRateFromIndex(int i) { return i == 2 ? 4 : i == 1 ? 2 : 1; }

    void installGameOptions(PS2Runtime &runtime)
    {
        g_ffxRdram = runtime.memory().getRDRAM();
        auto envOn = [](const char *name) { const char *e = std::getenv(name); return e && e[0] == '1'; };
        auto envRate = [](const char *name) { const char *e = std::getenv(name); return e ? ffxRateFromIndex(ffxRateIndex(std::atoi(e))) : 1; };
        g_ffxNoEncounters.store(envOn("PS2X_FFX_NO_ENCOUNTERS"));
        g_ffxAlwaysOverdrive.store(envOn("PS2X_FFX_ALWAYS_OVERDRIVE"));
        g_ffxFullHpMp.store(envOn("PS2X_FFX_FULL_HPMP"));
        g_ffxEnemyInfo.store(envOn("PS2X_FFX_ENEMY_INFO"));
        g_ffxApRate.store(envRate("PS2X_FFX_AP_RATE"));
        g_ffxGilRate.store(envRate("PS2X_FFX_GIL_RATE"));
        g_ffxEncounterPick = ffxHook(runtime, "BtlEncounterPick", &ffxEncounterPick);
        g_ffxExpShare = ffxHook(runtime, "BtlExpShare", &ffxExpShare);
        g_ffxRewards = ffxHook(runtime, "BattleRewardsCompute", &ffxRewards);
        using ps2_game_menu::Option;
        ps2_game_menu::add(Option{"Game speed", {"normal", "2x", "4x"},
                                  [] { return ffxRateIndex(ps2_speed::speedFactor()); },
                                  [](int i) { ps2_speed::speedFactorFlag().store(ffxRateFromIndex(i)); }});
        if (g_ffxEncounterPick)
            ps2_game_menu::add(Option{"Random encounters", {"on", "off"},
                                      [] { return g_ffxNoEncounters.load() ? 1 : 0; },
                                      [](int i) { g_ffxNoEncounters.store(i == 1); std::fprintf(stderr, "[ffx-option] random encounters %s\n", i ? "off" : "on"); }});
        ps2_game_menu::add(Option{"Always overdrive", {"off", "on"},
                                  [] { return g_ffxAlwaysOverdrive.load() ? 1 : 0; },
                                  [](int i) { g_ffxAlwaysOverdrive.store(i == 1); }});
        ps2_game_menu::add(Option{"HP/MP always full", {"off", "on"},
                                  [] { return g_ffxFullHpMp.load() ? 1 : 0; },
                                  [](int i) { g_ffxFullHpMp.store(i == 1); }});
        if (g_ffxExpShare)
            ps2_game_menu::add(Option{"AP earned", {"normal", "2x", "4x"},
                                      [] { return ffxRateIndex(g_ffxApRate.load()); },
                                      [](int i) { g_ffxApRate.store(ffxRateFromIndex(i)); }});
        if (g_ffxRewards)
            ps2_game_menu::add(Option{"Gil earned", {"normal", "2x", "4x"},
                                      [] { return ffxRateIndex(g_ffxGilRate.load()); },
                                      [](int i) { g_ffxGilRate.store(ffxRateFromIndex(i)); }});
        ps2_game_menu::add(Option{"Enemy info in battle", {"off", "on"},
                                  [] { return g_ffxEnemyInfo.load() ? 1 : 0; },
                                  [](int i) { g_ffxEnemyInfo.store(i == 1); }});
        ps2_game_menu::addOverlay(&ffxEnemyInfoLines);
    }

    void installMods(PS2Runtime &runtime)
    {
        if (std::getenv("PS2X_FFX_COMBAT_LOG"))
            g_ffxApplyResult = ffxHook(runtime, "BtlApplyResult", &ffxCombatLogApplyResult);
    }

    // ---- Native rewrites of game functions ------------------------------------------------
    // A native rewrite keeps the recompiled code's PS2 float rules and VU0 flag updates (the
    // same PS2_VMUL / PS2_VADD / ps2Vu0FmacFlags statements, the same READ/WRITE macros), so its
    // memory writes and VU0 state are bit-identical; only the integer bookkeeping (loads,
    // pointer arithmetic, loop control, per-instruction pc and delay-slot updates) becomes plain
    // C++. Integer scratch registers (t0-t8, a0, at) are not reproduced: they are dead after the
    // call (MIPS ABI; the callers are compiled C).
    //   PS2X_FFX_NATIVE=1         use them (off by default; Vu0PointsTransformB: 1.83 us per
    //                             call against 5.08 us recompiled, 2,100 calls/s in the field)
    //   PS2X_FFX_NATIVE_VERIFY=1  run each native call with its RAM writes captured, then the
    //                             recompiled original for real, and compare writes + VU0 state
    //   PS2X_FFX_NATIVE_TIME=1    print the average host time per call every 2000 calls
    struct NativeCapture
    {
        std::vector<std::pair<uint32_t, __m128i>> writes;
    };

    template <bool Capture>
    void pointsTransformB(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime, NativeCapture *cap)
    {
        auto load128 = [&](uint32_t addr) -> __m128i
        {
            addr &= ~0xFu;
            if constexpr (Capture)
                for (auto it = cap->writes.rbegin(); it != cap->writes.rend(); ++it)
                    if (it->first == addr)
                        return it->second;
            return READ128(addr);
        };
        auto store128 = [&](uint32_t addr, __m128i v)
        {
            addr &= ~0xFu;
            if constexpr (Capture)
                cap->writes.emplace_back(addr, v);
            else
                WRITE128(addr, v);
        };
        uint32_t pts = GPR_U32(ctx, 4);
        const uint32_t out = GPR_U32(ctx, 5), mtx = GPR_U32(ctx, 6);
        // lqc2 vf4-vf7 = matrix rows; f22 parked at 0x564c10 while the scale (gp-0x7c94) is read
        ctx->vu0_vf[4] = _mm_castsi128_ps(load128(mtx));
        ctx->vu0_vf[5] = _mm_castsi128_ps(load128(mtx + 0x10u));
        ctx->vu0_vf[6] = _mm_castsi128_ps(load128(mtx + 0x20u));
        ctx->vu0_vf[7] = _mm_castsi128_ps(load128(mtx + 0x30u));
        {
            uint32_t f22;
            std::memcpy(&f22, &ctx->f[22], 4);
            if constexpr (Capture)
            {
                // a 4-byte store: captured as the 16-byte line it lands in
                __m128i line = load128(0x564C10u);
                alignas(16) uint32_t w[4];
                std::memcpy(w, &line, 16);
                w[0] = f22;
                std::memcpy(&line, w, 16);
                store128(0x564C10u, line);
            }
            else
                WRITE32(0x564C10u, f22);
        }
        const uint32_t scale = READ32(GPR_U32(ctx, 28) - 0x7C94u);
        {
            // qmtc2 t0 -> vf11: t0 = mfc1 (sign-extended scale), upper 64 bits as they were
            alignas(16) uint32_t w[4];
            const __m128i t0 = GPR_VEC(ctx, 8);
            std::memcpy(w, &t0, 16);
            w[0] = scale;
            w[1] = (scale & 0x80000000u) ? 0xFFFFFFFFu : 0u;
            __m128i v;
            std::memcpy(&v, w, 16);
            ctx->vu0_vf[11] = _mm_castsi128_ps(v);
        }
        ctx->vu0_vf[9] = ctx->vu0_vf[0]; // vmove.xyzw vf9, vf0
        auto s16 = [&](uint32_t a) { return static_cast<int32_t>(static_cast<int16_t>(READ16(a))); };
        auto transform = [&](int target) // vmula/vmadda x3 + vmaddw.xyz into vf<target>
        {
            { __m128 res = PS2_VMUL(ctx->vu0_vf[4], _mm_shuffle_ps(ctx->vu0_vf[8], ctx->vu0_vf[8], _MM_SHUFFLE(0,0,0,0))); ctx->vu0_acc = _mm_blendv_ps(ctx->vu0_acc, res, _mm_castsi128_ps(_mm_set_epi32(0, -1, -1, -1))); ps2Vu0FmacFlags(ctx, res, 0xEu); }
            { __m128 mul_res = PS2_VMUL(ctx->vu0_vf[5], _mm_shuffle_ps(ctx->vu0_vf[8], ctx->vu0_vf[8], _MM_SHUFFLE(1,1,1,1))); __m128 res = PS2_VADD(ctx->vu0_acc, mul_res); ctx->vu0_acc = _mm_blendv_ps(ctx->vu0_acc, res, _mm_castsi128_ps(_mm_set_epi32(0, -1, -1, -1))); ps2Vu0FmacFlags(ctx, res, 0xEu, mul_res); }
            { __m128 mul_res = PS2_VMUL(ctx->vu0_vf[6], _mm_shuffle_ps(ctx->vu0_vf[8], ctx->vu0_vf[8], _MM_SHUFFLE(2,2,2,2))); __m128 res = PS2_VADD(ctx->vu0_acc, mul_res); ctx->vu0_acc = _mm_blendv_ps(ctx->vu0_acc, res, _mm_castsi128_ps(_mm_set_epi32(0, -1, -1, -1))); ps2Vu0FmacFlags(ctx, res, 0xEu, mul_res); }
            { __m128 mul_res = PS2_VMUL(ctx->vu0_vf[7], _mm_shuffle_ps(ctx->vu0_vf[0], ctx->vu0_vf[0], _MM_SHUFFLE(3,3,3,3))); __m128 res = PS2_VADD(ctx->vu0_acc, mul_res); __m128i mask = _mm_set_epi32(0, -1, -1, -1); ctx->vu0_vf[target] = _mm_blendv_ps(ctx->vu0_vf[target], res, _mm_castsi128_ps(mask)); ps2Vu0FmacFlags(ctx, res, 0xEu, mul_res); }
        };
        // 1: plain points, 8 bytes each (x, y, z s16; index u16): out[index] = M (x y z 1)
        {
            const uint32_t count = READ16(pts);
            const uint32_t end = pts + count * 8u + 4u;
            for (pts += 4u; pts != end; pts += 8u)
            {
                const int32_t x = s16(pts), y = s16(pts + 2u), z = s16(pts + 4u);
                const uint32_t index = READ16(pts + 6u);
                ctx->vu0_vf[3] = _mm_castsi128_ps(_mm_set_epi32(z >> 31, z, y, x)); // pextlw/pcpyld/qmtc2
                { __m128i src = _mm_castps_si128(ctx->vu0_vf[3]); __m128 res = _mm_cvtepi32_ps(src); res = _mm_mul_ps(res, _mm_set1_ps(1.0f)); __m128i mask = _mm_set_epi32(0, -1, -1, -1); ctx->vu0_vf[8] = _mm_blendv_ps(ctx->vu0_vf[8], res, _mm_castsi128_ps(mask)); }
                transform(9);
                store128(index * 16u + out, _mm_castps_si128(ctx->vu0_vf[9]));
            }
        }
        // 2 and 3: weighted points, 10 bytes each (x, y, z s16; index u16; weight u16):
        // out[index] = M (x y z 1) * weight * scale; list 3 adds onto out[index]
        for (int list = 0; list < 2; ++list)
        {
            const uint32_t count = READ16(pts);
            pts += 2u;
            const uint32_t end = pts + count * 10u;
            for (; count != 0u && pts != end; pts += 10u)
            {
                const int32_t x = s16(pts), y = s16(pts + 2u), z = s16(pts + 4u);
                const uint32_t index = READ16(pts + 6u), weight = READ16(pts + 8u);
                ctx->vu0_vf[3] = _mm_castsi128_ps(_mm_set_epi32(static_cast<int32_t>(weight), z, y, x));
                { __m128i src = _mm_castps_si128(ctx->vu0_vf[3]); __m128 res = _mm_cvtepi32_ps(src); res = _mm_mul_ps(res, _mm_set1_ps(1.0f)); __m128i mask = _mm_set_epi32(-1, -1, -1, -1); ctx->vu0_vf[8] = _mm_blendv_ps(ctx->vu0_vf[8], res, _mm_castsi128_ps(mask)); }
                { __m128 res = PS2_VMUL(ctx->vu0_vf[8], _mm_shuffle_ps(ctx->vu0_vf[11], ctx->vu0_vf[11], _MM_SHUFFLE(0,0,0,0))); __m128i mask = _mm_set_epi32(-1, 0, 0, 0); ctx->vu0_vf[8] = _mm_blendv_ps(ctx->vu0_vf[8], res, _mm_castsi128_ps(mask)); ps2Vu0FmacFlags(ctx, res, 0x1u); }
                transform(1);
                const uint32_t dest = index * 16u + out;
                if (list == 1)
                    ctx->vu0_vf[3] = _mm_castsi128_ps(load128(dest));
                { __m128 res = PS2_VMUL(ctx->vu0_vf[1], _mm_shuffle_ps(ctx->vu0_vf[8], ctx->vu0_vf[8], _MM_SHUFFLE(3,3,3,3))); __m128i mask = _mm_set_epi32(0, -1, -1, -1); ctx->vu0_vf[9] = _mm_blendv_ps(ctx->vu0_vf[9], res, _mm_castsi128_ps(mask)); ps2Vu0FmacFlags(ctx, res, 0xEu); }
                if (list == 1)
                { __m128 res = PS2_VADD(ctx->vu0_vf[9], ctx->vu0_vf[3]); __m128i mask = _mm_set_epi32(0, -1, -1, -1); ctx->vu0_vf[9] = PS2_VBLEND(ctx->vu0_vf[9], res, _mm_castsi128_ps(mask)); ps2Vu0FmacFlags(ctx, res, 0xEu); }
                store128(dest, _mm_castps_si128(ctx->vu0_vf[9]));
            }
        }
        SET_GPR_U32(ctx, 4, pts); // a0 = end of the lists (the original leaves it there)
        ctx->pc = GPR_U32(ctx, 31); // jr ra
    }

    PS2Runtime::RecompiledFunction g_ffxPointsTransformB = nullptr;

    void nativePointsTransformB(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        static const bool verify = std::getenv("PS2X_FFX_NATIVE_VERIFY") != nullptr;
        static const bool timing = std::getenv("PS2X_FFX_NATIVE_TIME") != nullptr;
        static uint64_t calls = 0, mismatches = 0, ticks = 0;
        const auto t0 = timing ? std::chrono::steady_clock::now() : std::chrono::steady_clock::time_point{};
        if (!verify)
            pointsTransformB<false>(rdram, ctx, runtime, nullptr);
        else
        {
            R5900Context mine = *ctx;
            R5900Context *minePtr = &mine;
            NativeCapture cap;
            pointsTransformB<true>(rdram, minePtr, runtime, &cap);
            g_ffxPointsTransformB(rdram, ctx, runtime); // the recompiled original, for real
            bool same = std::memcmp(mine.vu0_vf, ctx->vu0_vf, sizeof(mine.vu0_vf)) == 0 &&
                        std::memcmp(&mine.vu0_acc, &ctx->vu0_acc, sizeof(mine.vu0_acc)) == 0 &&
                        mine.vu0_status == ctx->vu0_status && mine.vu0_mac_flags == ctx->vu0_mac_flags &&
                        GPR_U32(minePtr, 4) == GPR_U32(ctx, 4);
            std::unordered_map<uint32_t, __m128i> last; // the final value per address
            for (const auto &[addr, value] : cap.writes)
                last[addr] = value;
            for (const auto &[addr, value] : last)
                if (!PS2Runtime::isSpecialAddress(addr) && std::memcmp(&value, rdram + (addr & PS2_RAM_MASK), 16) != 0)
                    same = false;
            if (!same && mismatches++ < 20u)
            {
                std::fprintf(stderr, "[ffx-native] Vu0PointsTransformB MISMATCH (call %llu, %zu writes, a0 %08x/%08x status %04x/%04x mac %08x/%08x)\n",
                             static_cast<unsigned long long>(calls), cap.writes.size(), GPR_U32(minePtr, 4), GPR_U32(ctx, 4),
                             static_cast<unsigned>(mine.vu0_status), static_cast<unsigned>(ctx->vu0_status), mine.vu0_mac_flags, ctx->vu0_mac_flags);
                for (int r = 0; r < 32; ++r)
                    if (std::memcmp(&mine.vu0_vf[r], &ctx->vu0_vf[r], 16) != 0)
                    {
                        alignas(16) uint32_t a[4], b[4];
                        std::memcpy(a, &mine.vu0_vf[r], 16);
                        std::memcpy(b, &ctx->vu0_vf[r], 16);
                        std::fprintf(stderr, "[ffx-native]   vf%d native %08x %08x %08x %08x recompiled %08x %08x %08x %08x\n", r, a[0], a[1], a[2], a[3], b[0], b[1], b[2], b[3]);
                    }
                int shown = 0;
                for (const auto &[addr, value] : last)
                    if (!PS2Runtime::isSpecialAddress(addr) && std::memcmp(&value, rdram + (addr & PS2_RAM_MASK), 16) != 0 && shown++ < 3)
                    {
                        alignas(16) uint32_t a[4], b[4];
                        std::memcpy(a, &value, 16);
                        std::memcpy(b, rdram + (addr & PS2_RAM_MASK), 16);
                        std::fprintf(stderr, "[ffx-native]   %08x native %08x %08x %08x %08x recompiled %08x %08x %08x %08x\n", addr, a[0], a[1], a[2], a[3], b[0], b[1], b[2], b[3]);
                    }
            }
            if ((calls + 1u) % 20000u == 0u)
                std::fprintf(stderr, "[ffx-native] Vu0PointsTransformB verified %llu calls, %llu mismatches\n",
                             static_cast<unsigned long long>(calls + 1u), static_cast<unsigned long long>(mismatches));
        }
        ++calls;
        if (timing)
        {
            ticks += static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now() - t0).count());
            if (calls % 2000u == 0u)
                std::fprintf(stderr, "[ffx-native] Vu0PointsTransformB %s: %.2f us per call\n", verify ? "verify" : "native",
                             static_cast<double>(ticks) / 2000.0 / 1000.0), ticks = 0;
        }
    }

    // PS2X_FFX_NATIVE_TIME=1 without PS2X_FFX_NATIVE=1: times the recompiled original instead.
    void timedPointsTransformB(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        static uint64_t calls = 0, ticks = 0;
        const auto t0 = std::chrono::steady_clock::now();
        g_ffxPointsTransformB(rdram, ctx, runtime);
        ticks += static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now() - t0).count());
        if (++calls % 2000u == 0u)
            std::fprintf(stderr, "[ffx-native] Vu0PointsTransformB recompiled: %.2f us per call\n", static_cast<double>(ticks) / 2000.0 / 1000.0), ticks = 0;
    }

    void installNativeRewrites(PS2Runtime &runtime)
    {
        // Opt-in for now: 1.1 million calls verified identical, but one early verify run logged
        // 20 unexplained mismatches (before the detailed report existed).
        const char *native = std::getenv("PS2X_FFX_NATIVE");
        const bool on = native && native[0] == '1';
        if (on)
            g_ffxPointsTransformB = ffxHook(runtime, "Vu0PointsTransformB", &nativePointsTransformB);
        else if (std::getenv("PS2X_FFX_NATIVE_TIME"))
            g_ffxPointsTransformB = ffxHook(runtime, "Vu0PointsTransformB", &timedPointsTransformB);
    }

    // Portable helpers (MSVC's __m128 members and _fseeki64 do not exist on Android)
    inline float vfLane(__m128 v, int lane)
    {
        alignas(16) float f[4];
        _mm_store_ps(f, v);
        return f[lane];
    }

    inline int ffxFseek64(std::FILE *f, int64_t offset, int origin)
    {
#ifdef _WIN32
        return _fseeki64(f, offset, origin);
#else
        return fseeko(f, static_cast<off_t>(offset), origin);
#endif
    }

    uint32_t guestWordAt(const uint8_t *rdram, uint32_t address)
    {
        uint32_t v;
        std::memcpy(&v, rdram + (address & PS2_RAM_MASK), 4);
        return v;
    }

    // ---- Source-level game code ----------------------------------------------------------
    // Readable C++ versions of game functions, written against the code map (names) and the
    // record layouts (ffx_structs.h). PS2X_FFX_DECOMP=1 uses them; PS2X_FFX_DECOMP_VERIFY=1
    // also runs the game's own function on every call and compares the results.

    // Calls a game function from native code with a0-a3 set; returns v0. The callee keeps
    // the s registers and sp (MIPS ABI); ra is restored for our own return.
    uint32_t callGuest(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime, uint32_t address)
    {
        const __m128i ra = GPR_VEC(ctx, 31);
        runtime->lookupFunction(address)(rdram, ctx, runtime);
        ctx->r[31] = ra;
        return GPR_U32(ctx, 2);
    }

    // BtlGetChrValue (0x1d4610): the battle script's "chr value" read (natives
    // BtlGetChrValue / BtlGetOwnValue and the AI scripts' conditions).
    //   a0 = the asking chr, a1 = property, a2 = target spec, a3 = int *out (or 0)
    // For every battle character the target spec selects (BtlTargetMask), the property is read
    // and added up. Averaged properties (HP, MP, max HP, max MP, weak state) also count the
    // targets: then the function returns the count and *out gets the average; otherwise both
    // are the sum. Properties are a field of ffx::BtlChr, one bit of a flag field, or a helper
    // (table: ffx_btl_properties.h, names from map/structs/btlchr-properties.csv). Properties
    // not in the table run the game's own function.
    PS2Runtime::RecompiledFunction g_ffxBtlGetChrValue = nullptr;

    struct BtlValue
    {
        uint32_t ret;  // v0
        uint32_t out;  // value for *out
    };

    BtlValue btlGetChrValue(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime, const ffx_btl::Property &prop)
    {
        // targets: BtlTargetMask(asking chr, target spec, 0, 1)
        const __m128i own = GPR_VEC(ctx, 4), spec = GPR_VEC(ctx, 6);
        ctx->r[4] = own;
        ctx->r[5] = spec;
        SET_GPR_U32(ctx, 6, 0u);
        SET_GPR_U32(ctx, 7, 1u);
        const uint32_t targets = callGuest(rdram, ctx, runtime, 0x001B7050u);
        int32_t sum = 0, count = 0;
        for (uint32_t id = 0; id < 0x1Fu; ++id)
        {
            if (((static_cast<int32_t>(targets) >> id) & 1) == 0)
                continue;
            const uint32_t chr = guestWordAt(rdram, ffx::kBtlChrTablePtr) + id * 0xC40u; // BtlObj(id)
            int32_t value = 0;
            if (prop.kind == ffx_btl::Kind::AverageCall)
            {
                SET_GPR_U32(ctx, 4, id);
                value = static_cast<int32_t>(callGuest(rdram, ctx, runtime, prop.helper));
                ++count;
            }
            else
            {
                const uint32_t at = chr + prop.offset;
                switch (prop.size)
                {
                case 1: value = prop.sign ? static_cast<int8_t>(READ8(at)) : READ8(at); break;
                case 2: value = prop.sign ? static_cast<int16_t>(READ16(at)) : READ16(at); break;
                default: value = static_cast<int32_t>(READ32(at)); break;
                }
                if (prop.kind == ffx_btl::Kind::Bit)
                    value = (static_cast<uint32_t>(value) >> prop.shift) & 1u;
            }
            sum += value;
        }
        if (count > 0)
            return {static_cast<uint32_t>(count), static_cast<uint32_t>(sum / count)};
        return {static_cast<uint32_t>(sum), static_cast<uint32_t>(sum)};
    }

    void decompBtlGetChrValue(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        static const bool verify = std::getenv("PS2X_FFX_DECOMP_VERIFY") != nullptr;
        static uint64_t calls = 0, native = 0, mismatches = 0;
        const ffx_btl::Property *prop = ffx_btl::find(GPR_U32(ctx, 5));
        ++calls;
        if (!prop)
        {
            g_ffxBtlGetChrValue(rdram, ctx, runtime); // not in the table: the game's own code
            return;
        }
        ++native;
        const uint32_t outPtr = GPR_U32(ctx, 7), ra = GPR_U32(ctx, 31);
        if (!verify)
        {
            const BtlValue v = btlGetChrValue(rdram, ctx, runtime, *prop);
            if (outPtr)
                WRITE32(outPtr, v.out);
            SET_GPR_U32(ctx, 2, v.ret);
            ctx->pc = ra;
            return;
        }
        const uint32_t argSpec = GPR_U32(ctx, 6);
        const uint32_t outBefore = outPtr ? READ32(outPtr) : 0u;
        R5900Context mine = *ctx;
        R5900Context *minePtr = &mine;
        // the native side's guest calls (BtlTargetMask, helpers) get a stack well below the caller's
        SET_GPR_U32(minePtr, 29, (GPR_U32(ctx, 29) - 0x4000u) & ~0xFu);
        const BtlValue v = btlGetChrValue(rdram, minePtr, runtime, *prop);
        const uint32_t outMid = outPtr ? READ32(outPtr) : 0u;
        g_ffxBtlGetChrValue(rdram, ctx, runtime);
        const uint32_t pcAfter = ctx->pc;
        const uint32_t gameOut = outPtr ? READ32(outPtr) : v.out;
        if ((GPR_U32(ctx, 2) != v.ret || gameOut != v.out) && mismatches++ < 30u)
        {
            uint32_t off = 0u;
            const char *caller = ffx_names::nameAt(ra, &off);
            std::fprintf(stderr,
                         "[ffx-decomp] BtlGetChrValue MISMATCH property 0x%03x %s: native %u/%u game %u/%u (a0 %08x a2 %08x a3 %08x, from %s+0x%x; out %08x -> %08x -> %08x, pc after %08x ra %08x)\n",
                         prop->id, prop->name, v.ret, v.out, GPR_U32(ctx, 2), gameOut, GPR_U32(minePtr, 4), argSpec, outPtr, caller ? caller : "?", off,
                         outBefore, outMid, gameOut, pcAfter, ra);
        }
        if (native % 25u == 0u)
            std::fprintf(stderr, "[ffx-decomp] BtlGetChrValue %llu calls, %llu native, %llu mismatches\n", static_cast<unsigned long long>(calls),
                         static_cast<unsigned long long>(native), static_cast<unsigned long long>(mismatches));
    }

    void installDecomp(PS2Runtime &runtime)
    {
        if (std::getenv("PS2X_FFX_DECOMP") || std::getenv("PS2X_FFX_DECOMP_VERIFY"))
            g_ffxBtlGetChrValue = ffxHook(runtime, "BtlGetChrValue", &decompBtlGetChrValue);
    }

    // PS2X_TRACE_CALLS=<function>[,<function>...]: logs every call of those guest functions
    // (time, a0-a3, ra) and its v0, wrapping the recompiled function. A function is a hex
    // address or a code map name (map/names.csv, e.g. BtlApplyResult).
    std::vector<std::pair<uint32_t, PS2Runtime::RecompiledFunction>> g_tracedCalls;

    void tracedCall(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        static const auto start = std::chrono::steady_clock::now();
        const uint32_t entry = ctx->pc;
        PS2Runtime::RecompiledFunction original = nullptr;
        for (const auto &[address, function] : g_tracedCalls)
            if (address == entry)
                original = function;
        const double t = std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
        const uint32_t ra = GPR_U32(ctx, 31);
        uint32_t raOffset = 0u;
        const char *name = ffx_names::nameAt(entry);
        const char *caller = ffx_names::nameAt(ra, &raOffset);
        std::fprintf(stderr, "[call] t=%.2f %s 0x%06x(a0=%08x a1=%08x a2=%08x a3=%08x) ra=%08x %s+0x%x\n", t, name ? name : "?", entry,
                     GPR_U32(ctx, 4), GPR_U32(ctx, 5), GPR_U32(ctx, 6), GPR_U32(ctx, 7), ra, caller ? caller : "?", raOffset);
        // PS2X_TRACE_CALLS_MEM=<hex addr>:<hex len>: also dumps that guest range per call.
        static uint32_t memAddr = 0u, memLen = 0u;
        static const bool memParsed = []
        {
            if (const char *m = std::getenv("PS2X_TRACE_CALLS_MEM"))
            {
                char *colon = nullptr;
                memAddr = static_cast<uint32_t>(std::strtoul(m, &colon, 16));
                memLen = (colon && *colon == ':') ? static_cast<uint32_t>(std::strtoul(colon + 1, nullptr, 16)) : 0x10u;
            }
            return true;
        }();
        (void)memParsed;
        if (memLen != 0u)
        {
            std::fprintf(stderr, "[call]   mem %08x:", memAddr);
            for (uint32_t i = 0; i < memLen && memAddr + i < PS2_RAM_SIZE; ++i)
                std::fprintf(stderr, "%s%02x", (i % 4u) ? "" : " ", rdram[memAddr + i]);
            std::fprintf(stderr, "\n");
        }
        if (original)
            original(rdram, ctx, runtime);
        std::fprintf(stderr, "[call]   0x%06x -> v0=%08x\n", entry, GPR_U32(ctx, 2));
    }

    void installCallTraces(PS2Runtime &runtime)
    {
        const char *spec = std::getenv("PS2X_TRACE_CALLS");
        if (!spec)
            return;
        std::string list(spec);
        for (size_t pos = 0; pos < list.size();)
        {
            const size_t comma = list.find(',', pos);
            const std::string item = list.substr(pos, comma == std::string::npos ? std::string::npos : comma - pos);
            pos = comma == std::string::npos ? list.size() : comma + 1;
            char *end = nullptr;
            uint32_t address = static_cast<uint32_t>(std::strtoul(item.c_str(), &end, 16));
            if (item.empty() || *end != '\0')
                address = ffx_names::addressOf(item.c_str()); // a code map name
            if (address && runtime.hasFunction(address))
            {
                g_tracedCalls.emplace_back(address, runtime.lookupFunction(address));
                runtime.replaceFunction(address, &tracedCall);
            }
            else
                std::fprintf(stderr, "[call] no function '%s'\n", item.c_str());
        }
    }

    // PS2X_FFX_WAIT_PROFILE=1: while a scene skip runs, counts for every script native
    // whose poll says "not done" the event ticks in which at least one script thread was
    // blocked on it, and the thread-ticks. Printed when each skip ends ("[waitprof]").
    // Event ticks = calls of the event tick FUN_0013c7f8 (one per logic tick and context).
    struct FfxWaitProfile
    {
        bool active = false;
        uint64_t ticks = 0;
        std::chrono::steady_clock::time_point start;
        std::unordered_map<uint32_t, uint64_t> tickCount, threadTicks, lastTick;
    } g_ffxWaitProfile;

    void ffxWaitProfileReport()
    {
        auto &p = g_ffxWaitProfile;
        std::vector<std::pair<uint64_t, uint32_t>> rows;
        for (const auto &[id, ticks] : p.tickCount)
            rows.emplace_back(ticks, id);
        std::sort(rows.rbegin(), rows.rend());
        const double seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - p.start).count();
        std::fprintf(stderr, "[waitprof] skip %.2f s, %llu event ticks\n", seconds,
                     static_cast<unsigned long long>(p.ticks));
        for (const auto &[ticks, id] : rows)
            std::fprintf(stderr, "[waitprof]   %04x %6llu ticks %5.1f%% %7llu thread-ticks\n", id,
                         static_cast<unsigned long long>(ticks), p.ticks ? 100.0 * double(ticks) / double(p.ticks) : 0.0,
                         static_cast<unsigned long long>(p.threadTicks[id]));
    }

    void ffxWaitProfileTick(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        auto &p = g_ffxWaitProfile;
        const bool active = ps2_skip::active();
        if (active && !p.active)
        {
            p.start = std::chrono::steady_clock::now();
            p.ticks = 0;
            p.tickCount.clear();
            p.threadTicks.clear();
            p.lastTick.clear();
        }
        else if (!active && p.active)
            ffxWaitProfileReport();
        p.active = active;
        if (active)
            ++p.ticks;
        EventSetupRun_0x13c7f8(rdram, ctx, runtime);
    }

    void ffxWaitProfilePoll(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t id = GPR_U32(ctx, 4) & 0xFFFFu;
        ev_NativePoll_0x14b830(rdram, ctx, runtime);
        auto &p = g_ffxWaitProfile;
        if (!p.active || (GPR_U32(ctx, 2) & 1u) != 0u)
            return;
        ++p.threadTicks[id];
        uint64_t &last = p.lastTick[id];
        if (last != p.ticks)
        {
            last = p.ticks;
            ++p.tickCount[id];
        }
    }

    void installWaitProfile(PS2Runtime &runtime)
    {
        const char *on = std::getenv("PS2X_FFX_WAIT_PROFILE");
        if (!on || !*on || std::string(on) == "0")
            return;
        runtime.replaceFunction(0x0013C7F8u, &ffxWaitProfileTick);
        runtime.replaceFunction(0x0014B830u, &ffxWaitProfilePoll);
        std::cerr << "[waitprof] on" << std::endl;
    }

    // PS2X_FFX_TRACE_SPRINTF=1: the game's sprintf (FUN_002ed0b0) calls whose format has a
    // floating-point conversion, with the double passed (a2, all 64 bits) and the text
    // made. The first time, it also formats known values with %1.2f, %f, %e, %g and %d
    // in a scratch area below the stack (the Overdrive countdown draws "0:00").
    constexpr uint32_t kGameSprintf = 0x002ED0B0u;
    PS2Runtime::RecompiledFunction g_gameSprintf = nullptr;

    std::string guestString(uint8_t *rdram, uint32_t address, size_t limit = 96u)
    {
        std::string text;
        for (size_t i = 0; i < limit; ++i)
        {
            const uint8_t *p = getMemPtr(rdram, address + static_cast<uint32_t>(i));
            if (!p || *p == 0u)
                break;
            text += static_cast<char>(*p);
        }
        return text;
    }

    bool hasFloatConversion(const std::string &format)
    {
        for (size_t i = 0; i < format.size(); ++i)
        {
            if (format[i] != '%')
                continue;
            size_t j = i + 1;
            while (j < format.size() && std::strchr("-+ #0123456789.lh", format[j]))
                ++j;
            if (j < format.size() && std::strchr("feEgG", format[j]))
                return true;
            i = j;
        }
        return false;
    }

    void sprintfProbes(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const R5900Context saved = *ctx;
        const uint32_t sp = (GPR_U32(ctx, 29) - 0x800u) & ~15u;
        const uint32_t formatAt = sp + 0x100u, bufferAt = sp + 0x200u;
        struct Probe
        {
            const char *format;
            double value;
            bool integer;
        };
        const Probe probes[] = {{"%1.2f", 2.7, false}, {"%f", 2.7, false}, {"%e", 2.7, false}, {"%g", 2.7, false},
                                {"%1.2f", 0.5, false}, {"%1.2f", 123.456, false}, {"%d", 27.0, true}};
        for (const Probe &probe : probes)
        {
            uint8_t *format = getMemPtr(rdram, formatAt), *buffer = getMemPtr(rdram, bufferAt);
            if (!format || !buffer)
                break;
            std::memcpy(format, probe.format, std::strlen(probe.format) + 1u);
            std::memset(buffer, 0, 64u);
            uint64_t bits = 0;
            if (probe.integer)
                bits = static_cast<uint64_t>(static_cast<int64_t>(probe.value));
            else
                std::memcpy(&bits, &probe.value, sizeof(bits));
            SET_GPR_U32(ctx, 29, sp);
            SET_GPR_U32(ctx, 4, bufferAt);
            SET_GPR_U32(ctx, 5, formatAt);
            SET_GPR_U64(ctx, 6, bits);
            g_gameSprintf(rdram, ctx, runtime);
            std::fprintf(stderr, "[ffx-sprintf] probe \"%s\" %g (bits %016llx) -> \"%s\"\n", probe.format, probe.value,
                         static_cast<unsigned long long>(bits), guestString(rdram, bufferAt).c_str());
            *ctx = saved;
        }
    }

    void tracedSprintf(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t out = GPR_U32(ctx, 4);
        const std::string format = guestString(rdram, GPR_U32(ctx, 5));
        const bool floaty = hasFloatConversion(format);
        const uint64_t bits = GPR_U64(ctx, 6);
        static bool probed = false;
        if (floaty && !probed)
        {
            probed = true;
            sprintfProbes(rdram, ctx, runtime);
        }
        g_gameSprintf(rdram, ctx, runtime);
        if (floaty)
        {
            static uint32_t logged = 0;
            if (logged++ < 200u)
            {
                double value;
                std::memcpy(&value, &bits, sizeof(value));
                std::fprintf(stderr, "[ffx-sprintf] \"%s\" a2=%016llx (%g) ra=%08x -> \"%s\"\n", format.c_str(),
                             static_cast<unsigned long long>(bits), value, GPR_U32(ctx, 31),
                             guestString(rdram, out).c_str());
            }
        }
    }

    void installSprintfTrace(PS2Runtime &runtime)
    {
        if (!std::getenv("PS2X_FFX_TRACE_SPRINTF") || !runtime.hasFunction(kGameSprintf))
            return;
        g_gameSprintf = runtime.lookupFunction(kGameSprintf);
        runtime.replaceFunction(kGameSprintf, &tracedSprintf);
    }

    // PS2X_FFX_REPLAY_FRAME=<EE RAM dump>[:<chunk hex>]: at the first frame wait, replaces EE
    // RAM with a dump taken while a movie was playing and runs the movie frame decoder
    // FUN_0015df20 on the given chunk (default 0x927430, the Sin-movie frame 106 that hung),
    // returning to FUN_00100004 which reports and stops. Isolates IPU decode bugs.
    constexpr uint32_t kMovieStatePointer = 0x0030AE40u;
    constexpr uint32_t kMovieChunkOffset = 0x5059Cu;
    std::chrono::steady_clock::time_point g_replayStart;

    void replayFrameDone(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        uint32_t state = 0, chunk = 0;
        std::memcpy(&state, rdram + kMovieStatePointer, 4);
        std::memcpy(&chunk, rdram + ((state + kMovieChunkOffset) & PS2_RAM_MASK), 4);
        const double seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - g_replayStart).count();
        std::fprintf(stderr, "[replay] frame decoder returned v0=%08x after %.2f s, chunk pointer now %08x\n",
                     GPR_U32(ctx, 2), seconds, chunk);
        std::fflush(stderr);
        runtime->requestStop();
    }

    void replayFrameStart(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        static bool started = false;
        if (started)
        {
            VSyncWait_0x2d10c8(rdram, ctx, runtime);
            return;
        }
        started = true;
        const std::string spec = std::getenv("PS2X_FFX_REPLAY_FRAME");
        const size_t colon = spec.find(':', 2); // skip a drive letter
        const std::string path = spec.substr(0, colon);
        const uint32_t chunk = colon == std::string::npos ? 0x927430u : static_cast<uint32_t>(std::strtoul(spec.c_str() + colon + 1, nullptr, 16));
        std::FILE *dump = std::fopen(path.c_str(), "rb");
        if (!dump)
        {
            std::fprintf(stderr, "[replay] cannot open %s\n", path.c_str());
            runtime->requestStop();
            return;
        }
        const size_t got = std::fread(rdram, 1, PS2_RAM_SIZE, dump);
        std::fclose(dump);
        uint32_t state = 0;
        std::memcpy(&state, rdram + kMovieStatePointer, 4);
        std::memcpy(rdram + ((state + kMovieChunkOffset) & PS2_RAM_MASK), &chunk, 4);
        std::fprintf(stderr, "[replay] loaded %zu bytes from %s; decoding chunk %08x (movie state %08x)\n", got,
                     path.c_str(), chunk, state);
        g_replayStart = std::chrono::steady_clock::now();
        SET_GPR_U32(ctx, 31, 0x00100004u);
        SET_GPR_U32(ctx, 29, 0x01B10000u); // inside the movie thread's stack area in the dump
        ctx->pc = 0x0015DF20u;              // dispatchGuestBranch sees a new pc and unwinds to it
    }

    // PS2X_FFX_TRACE_SOUND: FUN_00291af0(position, scale, &volume) -> pan, the
    // positional sound volume: the position goes through the listener matrix at
    // 0x4d80d0, its distance d gives clamp(d * k + c, lo, hi) * scale >> 8.
    void tracedSoundVolume(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        static uint32_t calls = 0;
        const uint32_t pos = GPR_U32(ctx, 4), scale = GPR_U32(ctx, 5), out = GPR_U32(ctx, 6), ra = GPR_U32(ctx, 31);
        float p[4], m[16];
        for (int i = 0; i < 4; ++i)
            p[i] = readGuestF32(rdram, pos + i * 4u);
        for (int i = 0; i < 16; ++i)
            m[i] = readGuestF32(rdram, 0x4D80D0u + i * 4u);
        EffSndPan_0x291af0(rdram, ctx, runtime);
        const bool log = calls < 200u || (calls % 500u) == 0u;
        ++calls;
        if (!log)
            return;
        float t[3];
        for (int r = 0; r < 3; ++r)
            t[r] = m[0 + r] * p[0] + m[4 + r] * p[1] + m[8 + r] * p[2] + m[12 + r];
        const float d = std::sqrt(t[0] * t[0] + t[1] * t[1] + t[2] * t[2]);
        std::fprintf(stderr,
                     "[ffx-snd] #%u ra=%06x pos=(%g %g %g %g) scale=%d -> vol=%d pan=%d | d=%g k=%g c=%g lo=%g hi=%g "
                     "| m0=(%g %g %g) m1=(%g %g %g) m2=(%g %g %g) mt=(%g %g %g)\n",
                     calls, ra, p[0], p[1], p[2], p[3], static_cast<int32_t>(scale),
                     static_cast<int32_t>(readGuestU32(rdram, out)), static_cast<int32_t>(GPR_U32(ctx, 2)), d,
                     readGuestF32(rdram, 0x6CE434u), readGuestF32(rdram, 0x6CE430u), readGuestF32(rdram, 0x6CE41Cu),
                     readGuestF32(rdram, 0x6CE418u), m[0], m[1], m[2], m[4], m[5], m[6], m[8], m[9], m[10], m[12], m[13],
                     m[14]);
    }

    // PS2X_FFX_TRACE_SOUND: FUN_002d4b00(sound, volume) / FUN_002d4b50(sound, pan),
    // which queue the driver's 0x2b / 0x2d commands; logs who sets what.
    template <uint32_t Address, void (*Original)(uint8_t *, R5900Context *, PS2Runtime *)>
    void tracedSoundParam(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        static uint32_t calls = 0;
        static uint32_t lastKey = 0, lastValue = ~0u, lastRa = 0;
        const uint32_t key = GPR_U32(ctx, 4), value = GPR_U32(ctx, 5), ra = GPR_U32(ctx, 31);
        if (key != lastKey || value != lastValue || ra != lastRa || (++calls % 600u) == 0u)
        {
            std::fprintf(stderr, "[ffx-snd] %s sound=%08x value=%d ra=%06x\n", Address == 0x2d4b00u ? "volume" : "pan",
                         key, static_cast<int32_t>(value), ra);
            lastKey = key;
            lastValue = value;
            lastRa = ra;
        }
        Original(rdram, ctx, runtime);
    }

    // PS2X_FFX_TRACE_SOUND: FUN_00135ec8(sound, mode, frames), the event 3D sound
    // update: volume from the listener distance between the near/far ranges of its
    // descriptor, 0 while frames < 3. Logs the inputs of each distinct call.
    void tracedEvent3dSound(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        static uint32_t calls = 0;
        const uint32_t sound = GPR_U32(ctx, 4), mode = GPR_U32(ctx, 5), frames = GPR_U32(ctx, 6);
        const uint32_t id = readGuestU32(rdram, sound), desc = readGuestU32(rdram, sound + 4);
        const bool log = calls < 300u || (calls % 300u) == 0u;
        ++calls;
        if (log && desc)
        {
            const uint32_t flags = readGuestU32(rdram, desc) & 0xFFFFu;
            std::fprintf(stderr,
                         "[ffx-snd3d] #%u id=%08x mode=%u frames=%d flags=%04x vol=%u/%u near=(%g %g) far=(%g %g) "
                         "pos=(%g %g %g) pos2=(%g %g %g) cache=%u master=%g vf16=(%g %g %g %g) vf19=(%g %g %g %g) "
                         "m0row3=(%g %g %g) m1row3=(%g %g %g)\n",
                         calls, id, mode, static_cast<int32_t>(frames), flags, rdram[(desc + 3) & PS2_RAM_MASK],
                         rdram[(desc + 2) & PS2_RAM_MASK], readGuestF32(rdram, desc + 16), readGuestF32(rdram, desc + 20),
                         readGuestF32(rdram, desc + 8), readGuestF32(rdram, desc + 12), readGuestF32(rdram, sound + 8),
                         readGuestF32(rdram, sound + 12), readGuestF32(rdram, sound + 16), readGuestF32(rdram, sound + 20),
                         readGuestF32(rdram, sound + 24), readGuestF32(rdram, sound + 28),
                         readGuestU32(rdram, 0x570FE0u), readGuestF32(rdram, 0x570FE4u),
                         vfLane(ctx->vu0_vf[16], 0), vfLane(ctx->vu0_vf[16], 1), vfLane(ctx->vu0_vf[16], 2),
                         vfLane(ctx->vu0_vf[16], 3), vfLane(ctx->vu0_vf[19], 0), vfLane(ctx->vu0_vf[19], 1),
                         vfLane(ctx->vu0_vf[19], 2), vfLane(ctx->vu0_vf[19], 3), readGuestF32(rdram, 0x570FD0u),
                         readGuestF32(rdram, 0x570FD4u), readGuestF32(rdram, 0x570FD8u), readGuestF32(rdram, 0x570F90u),
                         readGuestF32(rdram, 0x570F94u), readGuestF32(rdram, 0x570F98u));
        }
        SoundSourceUpdate_0x135ec8(rdram, ctx, runtime);
        if (log && desc)
            std::fprintf(stderr, "[ffx-snd3d]    -> vol=%u pan=%u\n", rdram[(sound + 0x21) & PS2_RAM_MASK],
                         rdram[(sound + 0x20) & PS2_RAM_MASK]);
    }

    // PS2X_FFX_FRAME_VBLANKS=<n> (experiment): the game loop waits at most n VBlanks
    // per frame (FFX asks for 2 in gameplay: 30 fps; 1 = 60 fps).
    void cappedWaitVBlanks(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        static const int32_t cap = std::max(1, std::atoi(std::getenv("PS2X_FFX_FRAME_VBLANKS")));
        if (GPR_S32(ctx, 4) > cap)
            SET_GPR_U32(ctx, 4, static_cast<uint32_t>(cap));
        if (std::getenv("PS2X_FFX_FPS"))
            countedWaitVBlanks(rdram, ctx, runtime);
        else
            VSyncWait_0x2d10c8(rdram, ctx, runtime);
    }

    // Widescreen 16:9 after nemesis2000's PCSX2 patch (pcsx2_patches SLUS-20312_BB3D833A):
    // horizontal FOV 0.8 -> 0.6 in the camera setup, wider culling, world map and
    // sphere grid scales 1.0 -> 0.75 (constants hooked by apply-constant-hooks.py),
    // and the camera slot 0 vertical FOV held at 0.8708 every frame (HD Remaster framing).
    constexpr uint32_t kFfxCameraYFov = 0x00311344u;
    constexpr uint32_t kFfxWideYFov = 0x3F5EEEEFu;
    std::atomic<bool> g_ffxWide{false};
    uint32_t g_ffxGameYFov = 0u; // the game's value while ours is in place
    PS2Runtime::RecompiledFunction g_ffxInnerWait = nullptr;

    void ffxApplyWidescreen(bool on)
    {
        if (on)
        {
            ps2SetConstantOverride(0x1A51D0u, 0x3F19999Au); // camera horizontal FOV 0.6
            // PS2X_FFX_CULL_768 / PS2X_FFX_CULL_WIDTH (floats): other culling values (tests).
            auto cullValue = [](const char *name, uint32_t bits)
            {
                if (const char *e = std::getenv(name))
                {
                    const float v = static_cast<float>(std::atof(e));
                    std::memcpy(&bits, &v, 4);
                }
                return bits;
            };
            ps2SetConstantOverride(0x11973Cu, cullValue("PS2X_FFX_CULL_768", 0x44400000u)); // culling 768
            ps2SetConstantOverride(0x175A64u, cullValue("PS2X_FFX_CULL_WIDTH", 0x442B0000u)); // culling screen width 684
            ps2SetConstantOverride(0x260538u, 0x3F400000u); // world map 0.75
            ps2SetConstantOverride(0x261E94u, 0x3F400000u); // sphere grid 0.75
        }
        else
        {
            for (uint32_t address : {0x1A51D0u, 0x11973Cu, 0x175A64u, 0x260538u, 0x261E94u})
                ps2ClearConstantOverride(address);
        }
        g_ffxWide.store(on, std::memory_order_relaxed);
    }

    // PS2X_FFX_MODEL_SWAP=<folder>:<index>=<index>[,...] (hex): a file the game asks for
    // by (folder, index) is read from another index of the folder. The game's file read
    // (FS object +0, FUN_00163878) and size query (+0x14, FUN_00162680) take the index
    // within the folder last selected (FUN_00163808 sets 0x77217c); both are remapped, so
    // the size the loader allocates and the sectors and packing the read uses agree.
    //
    // Model files (type 0x0b) list the motions their chr plays in sections 5-8 (one per
    // motion slot, FUN_001051a0: u32 (owner chr << 16 | motion) per entry) and its
    // parameters in section 9 (0x48 bytes FUN_00100ff0 copies into the chr object: shadow
    // kind and size, colours...). A model read in another's place keeps those of the file
    // it replaces (PS2X_FFX_SWAP_PARAMS=0: not the parameters): the chr model loader
    // (FUN_001134a8) is given room for them after the file, and before the model is first
    // relocated (FUN_00100f10) they are copied there and the sections pointed at them.
    struct FfxFileSwap
    {
        uint32_t folder, from, to;
        std::vector<uint8_t> spliced; // sections 5-9 of the file replaced
        uint32_t splicedOffset[5] = {}, splicedCount[5] = {};
        bool tablesRead = false;
        uint32_t fileSize = 0;    // of the file read in its place
        bool roomGiven = false;   // the loader's size query was given room for the tables
        uint32_t destination = 0; // where that loader then read it
    };
    std::vector<FfxFileSwap> g_ffxFileSwaps;
    PS2Runtime::RecompiledFunction g_ffxFileRead = nullptr, g_ffxFileSize = nullptr, g_ffxModelRelocate = nullptr;
    constexpr uint32_t kFfxCurrentFolder = 0x77217Cu;
    constexpr uint32_t kFfxChrModelLoader = 0x001134A8u, kFfxChrModelLoaderEnd = 0x00113690u;

    bool ffxReadDiscSectors(uint32_t lsn, uint32_t count, uint8_t *dst)
    {
        if (ps2_disc::installed())
            return ps2_disc::read(lsn, count, dst);
        std::FILE *iso = std::fopen(PS2Runtime::getIoPaths().cdImage.string().c_str(), "rb");
        if (!iso)
            return false;
        const bool ok = ffxFseek64(iso, int64_t(lsn) * 2048, SEEK_SET) == 0 && std::fread(dst, 2048, count, iso) == count;
        std::fclose(iso);
        return ok;
    }

    // The game's LZ (FUN_00162fa0): byte 0 type 1 or 2, bytes 1-3 the decoded size.
    bool ffxDecompress(const std::vector<uint8_t> &in, std::vector<uint8_t> &out)
    {
        if (in.size() < 5 || (in[0] != 1 && in[0] != 2))
        {
            out = in;
            return true;
        }
        const bool wide = in[0] == 2;
        const size_t size = in[1] | in[2] << 8 | in[3] << 16;
        out.clear();
        out.reserve(size);
        size_t p = 5;
        while (p < in.size())
        {
            const uint8_t c = in[p++];
            if (c & 0x80u)
            {
                if (p >= in.size())
                    return false;
                const size_t length = wide ? ((c >> 4) & 7u) + 3u : ((c >> 3) & 15u) + 3u;
                const size_t offset = (wide ? ((c & 15u) << 8 | in[p]) : ((c & 7u) << 8 | in[p])) + 1u;
                ++p;
                for (size_t i = 0; i < length; ++i)
                    out.push_back(offset <= out.size() ? out[out.size() - offset] : 0);
            }
            else if (c == 0)
                break;
            else if (c < 0x7Eu)
            {
                if (p + c > in.size())
                    return false;
                out.insert(out.end(), in.begin() + long(p), in.begin() + long(p + c));
                p += c;
            }
            else if (c == 0x7Eu)
            {
                if (p + 2 > in.size())
                    return false;
                out.insert(out.end(), size_t(in[p]) + 4u, in[p + 1]);
                p += 2;
            }
            else
            {
                if (p + 3 > in.size())
                    return false;
                out.insert(out.end(), size_t(in[p] | in[p + 1] << 8), in[p + 2]);
                p += 3;
            }
        }
        return out.size() == size;
    }

    // Reads sections 5-9 of the file a swap replaces, from the disc.
    void ffxReadMotionTables(uint8_t *rdram, FfxFileSwap &swap)
    {
        swap.tablesRead = true;
        auto word = [rdram](uint32_t address)
        {
            uint32_t w;
            std::memcpy(&w, rdram + (address & PS2_RAM_MASK), 4);
            return w;
        };
        const uint32_t files = word(0x772180u), folders = word(0x772184u);
        int16_t start;
        std::memcpy(&start, rdram + ((folders + 2u * swap.folder) & PS2_RAM_MASK), 2);
        if (!files || start < 0)
            return;
        const uint32_t entry = word(files + 4u * (uint32_t(start) + swap.from));
        const uint32_t next = word(files + 4u * (uint32_t(start) + swap.from + 1u));
        const uint32_t lsn = entry & 0x3FFFFFu, sectors = (next & 0x3FFFFFu) - lsn;
        if ((entry & 0x800000u) || sectors == 0u || sectors > 4096u)
            return;
        std::vector<uint8_t> packed(size_t(sectors) * 2048u), model;
        if (!ffxReadDiscSectors(lsn, sectors, packed.data()) || !ffxDecompress(packed, model) || model.size() < 0x60u)
            return;
        uint32_t sections;
        std::memcpy(&sections, model.data() + 4, 4);
        if (sections < 10u)
            return;
        static const bool params = []
        {
            const char *env = std::getenv("PS2X_FFX_SWAP_PARAMS");
            return !env || std::strcmp(env, "0") != 0;
        }();
        for (uint32_t k = 0; k < (params ? 5u : 4u); ++k)
        {
            uint32_t offset, count;
            std::memcpy(&offset, model.data() + 0x10 + 8 * (5 + k), 4);
            std::memcpy(&count, model.data() + 0x14 + 8 * (5 + k), 4);
            const uint32_t bytes = k < 4u ? 4u * count : count; // section 9: a byte count
            if (!offset || offset + bytes > model.size())
                continue;
            swap.splicedOffset[k] = uint32_t(swap.spliced.size());
            swap.splicedCount[k] = count;
            swap.spliced.insert(swap.spliced.end(), model.begin() + offset, model.begin() + offset + bytes);
            swap.spliced.resize((swap.spliced.size() + 15u) & ~size_t(15));
        }
        std::fprintf(stderr, "[ffx-swap] folder %x file %x: %zu bytes to keep (motions %u %u %u %u, parameters %u)\n",
                     swap.folder, swap.from, swap.spliced.size(), swap.splicedCount[0], swap.splicedCount[1],
                     swap.splicedCount[2], swap.splicedCount[3], swap.splicedCount[4]);
    }

    FfxFileSwap *ffxSwapFileIndex(uint8_t *rdram, R5900Context *ctx)
    {
        uint32_t folder;
        std::memcpy(&folder, rdram + kFfxCurrentFolder, 4);
        const uint32_t index = GPR_U32(ctx, 4);
        for (FfxFileSwap &swap : g_ffxFileSwaps)
            if (swap.folder == folder && swap.from == index)
            {
                SET_GPR_U32(ctx, 4, swap.to);
                return &swap;
            }
        return nullptr;
    }

    void ffxSwappedFileRead(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        // PS2X_FFX_READ_LOG=1: every file read, not only the model folders.
        static const bool log = std::getenv("PS2X_FFX_MODEL_SWAP_LOG") != nullptr;
        static const bool readLog = std::getenv("PS2X_FFX_READ_LOG") != nullptr;
        if (log || readLog)
        {
            uint32_t folder;
            std::memcpy(&folder, rdram + kFfxCurrentFolder, 4);
            if (readLog || (folder >= 0x1Cu && folder <= 0x22u))
                std::fprintf(stderr, "[ffx-read] folder %x file %x to %08x ra %08x\n", folder, GPR_U32(ctx, 4), GPR_U32(ctx, 5),
                             GPR_U32(ctx, 31));
        }
        if (FfxFileSwap *swap = ffxSwapFileIndex(rdram, ctx))
        {
            swap->destination = swap->roomGiven ? GPR_U32(ctx, 5) : 0u;
            swap->roomGiven = false;
        }
        g_ffxFileRead(rdram, ctx, runtime);
    }

    void ffxSwappedFileSize(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t ra = GPR_U32(ctx, 31);
        FfxFileSwap *swap = ffxSwapFileIndex(rdram, ctx);
        g_ffxFileSize(rdram, ctx, runtime);
        if (!swap || ra < kFfxChrModelLoader || ra >= kFfxChrModelLoaderEnd)
            return;
        if (!swap->tablesRead)
            ffxReadMotionTables(rdram, *swap);
        swap->fileSize = (GPR_U32(ctx, 2) + 15u) & ~15u;
        if (!swap->spliced.empty())
        {
            SET_GPR_U32(ctx, 2, swap->fileSize + uint32_t(swap->spliced.size()));
            swap->roomGiven = true;
        }
    }

    // The heap compactor moves a loaded file (FUN_00109238(new, old) then sets its chr up
    // at the new place), possibly before its first set-up: a model waiting for its motion
    // tables is followed there.
    PS2Runtime::RecompiledFunction g_ffxModelMoved = nullptr;

    void ffxSwappedModelMoved(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t to = GPR_U32(ctx, 4), from = GPR_U32(ctx, 5);
        for (FfxFileSwap &swap : g_ffxFileSwaps)
            if (swap.destination && swap.destination == from)
                swap.destination = to;
        g_ffxModelMoved(rdram, ctx, runtime);
    }

    void ffxSwappedModelRelocate(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t model = GPR_U32(ctx, 4);
        uint32_t self;
        std::memcpy(&self, rdram + (model & PS2_RAM_MASK), 4);
        static const bool log = std::getenv("PS2X_FFX_MODEL_SWAP_LOG") != nullptr;
        if (log)
        {
            uint32_t block, sections;
            std::memcpy(&sections, rdram + ((model + 4u) & PS2_RAM_MASK), 4);
            std::memcpy(&block, rdram + ((model + 0x10u) & PS2_RAM_MASK), 4);
            if (self == 0u)
                block += model;
            uint16_t bones = 0;
            if (sections == 11u && block)
                std::memcpy(&bones, rdram + ((block + 10u) & PS2_RAM_MASK), 2);
            std::fprintf(stderr, "[ffx-model] set up %08x (was at %08x) sections %u bones %u\n", model, self, sections, bones);
        }
        for (FfxFileSwap &swap : g_ffxFileSwaps)
        {
            if (swap.destination != model || self != 0u || swap.spliced.empty() || !swap.fileSize)
                continue;
            uint8_t *base = rdram + (model & PS2_RAM_MASK);
            std::memcpy(base + swap.fileSize, swap.spliced.data(), swap.spliced.size());
            // Parameters: the model's own (its lighting colours at +0x38-0x45 suit its
            // materials), but the shadow of the file replaced (sizes at +0x08, +0x10 and
            // +0x18, kind and flags at +0x24-0x27; a cutscene model has none).
            uint32_t ownOffset, ownBytes;
            std::memcpy(&ownOffset, base + 0x10 + 8 * 9, 4);
            std::memcpy(&ownBytes, base + 0x14 + 8 * 9, 4);
            static const bool allParams = []
            {
                const char *env = std::getenv("PS2X_FFX_SWAP_PARAMS");
                return env && std::strcmp(env, "all") == 0; // experiments: every parameter of the file replaced
            }();
            if (!allParams && swap.splicedCount[4] && ownOffset && ownBytes == swap.splicedCount[4])
            {
                uint8_t *kept = base + swap.fileSize + swap.splicedOffset[4];
                std::vector<uint8_t> merged(base + ownOffset, base + ownOffset + ownBytes);
                for (const auto &[from, to] : {std::pair<uint32_t, uint32_t>{0x08u, 0x0Cu}, {0x10u, 0x14u}, {0x18u, 0x1Cu}, {0x24u, 0x28u}})
                    std::memcpy(merged.data() + from, kept + from, to - from);
                std::memcpy(kept, merged.data(), merged.size());
            }
            for (uint32_t k = 0; k < 5; ++k)
            {
                if (k == 4u && !swap.splicedCount[k])
                    continue; // parameters not kept: the model's own
                const uint32_t offset = swap.splicedCount[k] ? swap.fileSize + swap.splicedOffset[k] : 0u;
                std::memcpy(base + 0x10 + 8 * (5 + k), &offset, 4);
                std::memcpy(base + 0x14 + 8 * (5 + k), &swap.splicedCount[k], 4);
            }
            std::fprintf(stderr, "[ffx-swap] model at %08x takes the motions and parameters of folder %x file %x\n", model,
                         swap.folder, swap.from);
            swap.destination = 0;
        }
        g_ffxModelRelocate(rdram, ctx, runtime);
    }

    // A motion is applied to bones through a remap table (actor +0x764: s16 owner chr id,
    // u16 count, then u16 bone per channel, 0xffff = none) that FUN_00105e50 picks from
    // the model's section 4 (chr object +0x114, count +0x110) when the motion belongs to
    // another chr. A cutscene model carries one for its gameplay chr (hi Tidus 0x65 for
    // Tidus 1); loaded in the gameplay chr's place it plays the gameplay chr's own motions,
    // for which the game uses none (the player's motions even start without FUN_00105e50):
    // before each animation update (FUN_00112f78) an actor without a table gets the one
    // for its own chr id, if its model has one. Stock models never do.
    PS2Runtime::RecompiledFunction g_ffxAnimationUpdate = nullptr;

    // The table of an actor's model for its own chr (above), or 0.
    uint32_t ffxSelfRemapTable(const uint8_t *rdram, uint32_t actor)
    {
        auto word = [rdram](uint32_t address)
        {
            uint32_t w;
            std::memcpy(&w, rdram + (address & PS2_RAM_MASK), 4);
            return w;
        };
        const uint32_t chr = word(actor + 0x1D0u);
        if (!chr || !(word(chr + 0x70u) & 1u))
            return 0u;
        int16_t self, count;
        std::memcpy(&self, rdram + (actor & PS2_RAM_MASK), 2);
        std::memcpy(&count, rdram + ((chr + 0x110u) & PS2_RAM_MASK), 2);
        const uint32_t list = word(chr + 0x114u);
        for (int16_t i = 0; list && i < count; ++i)
        {
            const uint32_t table = word(list + 4u * uint32_t(i));
            int16_t owner;
            std::memcpy(&owner, rdram + (table & PS2_RAM_MASK), 2);
            if (table && owner == self)
                return table;
        }
        return 0u;
    }

    // The skeleton set-up (FUN_001008d8) puts each bone at its rest pose, the scale as the
    // record's 4.12 value divided by 4096 rounded toward zero: 0.9966 becomes 0. Cutscene
    // models store some face bones just under 1 and their own motions set every scale; the
    // gameplay motions they play here leave the face alone, which would stay collapsed (a
    // dark smear over the mouth). Around each animation update of a swapped model, the
    // bones its remap table leaves out get their exact rest scale (the pose can be set up
    // again by paths that are not hooked, so it is done every frame).
    void ffxRestoreRestScales(uint8_t *rdram, uint32_t actor, uint32_t table)
    {
        uint32_t block, nodes, records;
        std::memcpy(&block, rdram + ((actor + 0x1CCu) & PS2_RAM_MASK), 4);
        std::memcpy(&nodes, rdram + ((actor + 0x320u) & PS2_RAM_MASK), 4);
        if (!block || !nodes)
            return;
        uint16_t bones, count;
        std::memcpy(&bones, rdram + ((block + 10u) & PS2_RAM_MASK), 2);
        std::memcpy(&records, rdram + ((block + 0x1Cu) & PS2_RAM_MASK), 4);
        std::memcpy(&count, rdram + ((table + 2u) & PS2_RAM_MASK), 2);
        if (!records || bones > 512u || count > 512u)
            return;
        bool driven[512] = {};
        for (uint32_t c = 0; c < count; ++c)
        {
            uint16_t bone;
            std::memcpy(&bone, rdram + ((table + 8u + 2u * c) & PS2_RAM_MASK), 2);
            if (bone < bones)
                driven[bone] = true;
        }
        for (uint32_t b = 0; b < bones; ++b)
        {
            if (driven[b])
                continue;
            int16_t scale[3];
            std::memcpy(scale, rdram + ((records + b * 20u + 14u) & PS2_RAM_MASK), sizeof(scale));
            const float exact[3] = {scale[0] / 4096.0f, scale[1] / 4096.0f, scale[2] / 4096.0f};
            std::memcpy(rdram + ((nodes + b * 0x140u + 0x110u) & PS2_RAM_MASK), exact, sizeof(exact));
        }
    }

    // PS2X_FFX_BONE_POKE=<chr hex>,<first bone>,<last bone>,<degrees>,<trigger file>: for
    // finding what each face bone does. After each animation update of an actor of that chr,
    // one bone is turned by <degrees> about one local axis (bones first..last, axes x, y, z in
    // turn); every time the trigger file appears it is deleted and the next bone/axis is
    // taken ("[ffx-poke] bone B axis A" in the log). Only bones the animation leaves alone
    // keep the turn (the face of a swapped model in the field). PS2X_FFX_BONE_POKE_MOVE=<units>:
    // after the three turns each bone is also moved by <units> along x, y, z (local
    // translation, node +0x100) in turn (axes X, Y, Z).
    void ffxPokeBone(uint8_t *rdram, uint32_t actor)
    {
        struct Poke
        {
            uint32_t chr = 0, first = 0, last = 0;
            float radians = 0.0f;
            std::string trigger;
        };
        static const Poke spec = []
        {
            Poke p;
            const char *s = std::getenv("PS2X_FFX_BONE_POKE");
            if (!s)
                return p;
            char *end = nullptr;
            p.chr = std::strtoul(s, &end, 16);
            p.first = std::strtoul(end + 1, &end, 10);
            p.last = std::strtoul(end + 1, &end, 10);
            p.radians = std::strtof(end + 1, &end) * 3.14159265f / 180.0f;
            p.trigger = end + 1;
            return p;
        }();
        static const float move = std::getenv("PS2X_FFX_BONE_POKE_MOVE") ? std::strtof(std::getenv("PS2X_FFX_BONE_POKE_MOVE"), nullptr) : 0.0f;
        const uint32_t steps = move != 0.0f ? 6u : 3u;
        static uint32_t step = 0;
        static float rest[3] = {}, restMove[3] = {};
        static uint32_t restBone = ~0u;
        uint16_t id;
        std::memcpy(&id, rdram + (actor & PS2_RAM_MASK), 2);
        uint32_t nodes;
        std::memcpy(&nodes, rdram + ((actor + 0x320u) & PS2_RAM_MASK), 4);
        if (spec.trigger.empty() || id != spec.chr || !nodes)
            return;
        if (std::filesystem::exists(spec.trigger))
        {
            std::error_code ec;
            std::filesystem::remove(spec.trigger, ec);
            if (restBone != ~0u)
            {
                std::memcpy(rdram + ((nodes + restBone * 0x140u + 0xF0u) & PS2_RAM_MASK), rest, sizeof(rest));
                std::memcpy(rdram + ((nodes + restBone * 0x140u + 0x100u) & PS2_RAM_MASK), restMove, sizeof(restMove));
            }
            restBone = ~0u;
            ++step;
        }
        const uint32_t bone = spec.first + step / steps;
        const uint32_t axis = step % steps;
        if (bone > spec.last)
            return;
        float *rot = reinterpret_cast<float *>(rdram + ((nodes + bone * 0x140u + 0xF0u) & PS2_RAM_MASK));
        float *pos = reinterpret_cast<float *>(rdram + ((nodes + bone * 0x140u + 0x100u) & PS2_RAM_MASK));
        if (restBone != bone)
        {
            std::memcpy(rest, rot, sizeof(rest));
            std::memcpy(restMove, pos, sizeof(restMove));
            restBone = bone;
        }
        static uint32_t logged = ~0u;
        if (logged != step)
        {
            logged = step;
            std::fprintf(stderr, "[ffx-poke] bone %u axis %c\n", bone, "xyzXYZ"[axis]);
        }
        for (int k = 0; k < 3; ++k)
            rot[k] = rest[k], pos[k] = restMove[k];
        if (axis < 3u)
            rot[axis] += spec.radians;
        else
            pos[axis - 3u] += move;
    }

    // Lip sync (PS2X_FFX_LIPSYNC=<file made by scripts/ffx-voice.py cues + pack>): while a
    // voice line plays, the speaker's cutscene model swapped in for gameplay opens and closes
    // its jaw and lower lip to the line's mouth shapes (Rhubarb Lip Sync cues of each clip on
    // the disc). The gameplay motions it plays leave its face alone (its remap table drives no
    // face bone), so it would never move its mouth. The line and its start time come from the
    // voice tap (the sound driver's start command, clip = disc sector); the speaker from the
    // clip's entry, else from the voice id the game played last (FUN_002d4738: two letters,
    // see ffx-voice.py). PS2X_FFX_LIPSYNC_DELAY=<ms> shifts the mouth later than the start
    // command; PS2X_FFX_LIPSYNC_LOG=1 logs each line a model speaks.
    struct FfxMouth
    {
        char speaker[3];
        uint16_t chr;
        uint16_t jaw, lip; // bones of the cutscene model: jaw (+x opens), lower lip (+x drops)
        float open;        // how far the mouth opens (1 = the shapes as given): small jaws less
        // Tidus's and Yuna's models also have an upper lip (-x lifts it off the teeth, +x
        // presses it down) and mouth corners (+x up and out); the others none (0). Found by
        // turning each face bone in close-ups (2026-12-07; Lulu's and Wakka's rigs have only a
        // lower lip roll besides, like Rikku's, Auron's and Seymour's).
        uint16_t upper, cornerL, cornerR;
    };
    constexpr FfxMouth kFfxMouths[] = {
        {"td", 1u, 104u, 105u, 1.0f, 113u, 111u, 112u}, {"yn", 2u, 103u, 104u, 0.8f, 112u, 110u, 111u},
        {"an", 3u, 49u, 50u, 1.0f, 0u, 0u, 0u},        {"km", 4u, 25u, 29u, 1.0f, 0u, 0u, 0u},
        {"wk", 5u, 45u, 46u, 1.0f, 0u, 0u, 0u},        {"rr", 6u, 212u, 213u, 0.6f, 0u, 0u, 0u},
        {"rk", 7u, 160u, 161u, 0.8f, 0u, 0u, 0u},      {"sm", 8u, 99u, 103u, 1.0f, 0u, 0u, 0u},
    };

    struct FfxLipClip
    {
        uint16_t speaker = 0;                     // letters a << 8 | b, 0 = unknown
        std::vector<std::pair<float, char>> cues; // start (s), Rhubarb shape A-H or X
        std::vector<uint8_t> loud;                // per 10 ms: 200 = the clip's loud parts, 0 = 30 dB below
    };
    std::unordered_map<uint32_t, FfxLipClip> g_ffxLipClips; // by disc sector
    bool g_ffxLipSync = false;
    std::atomic<uint32_t> g_ffxLastVoiceSpeaker{0};

    // The file: "FLS1", clip count, per clip lsn, voice number, speaker letters (2 bytes),
    // cue count (u16), first cue (u32); then the cues: time in 10 ms (u16), shape, 0. "FLS2":
    // per clip also loudness count and first (u32 each), the loudness bytes after the cues.
    bool ffxLoadLipSync()
    {
        const char *path = std::getenv("PS2X_FFX_LIPSYNC");
        if (!path || !*path)
            return false;
        std::vector<uint8_t> data;
        if (std::FILE *f = std::fopen(path, "rb"))
        {
            uint8_t buffer[65536];
            for (size_t n; (n = std::fread(buffer, 1, sizeof(buffer), f)) > 0;)
                data.insert(data.end(), buffer, buffer + n);
            std::fclose(f);
        }
        uint32_t count = 0;
        const bool v2 = data.size() >= 8u && std::memcmp(data.data(), "FLS2", 4) == 0;
        if (data.size() >= 8u && (v2 || std::memcmp(data.data(), "FLS1", 4) == 0))
            std::memcpy(&count, data.data() + 4, 4);
        const size_t entrySize = v2 ? 24u : 16u;
        const size_t cues = 8u + size_t(count) * entrySize;
        if (!count || cues > data.size())
        {
            std::fprintf(stderr, "[ffx-lipsync] no clips in %s\n", path);
            return false;
        }
        size_t allCues = 0;
        for (uint32_t i = 0; i < count; ++i)
        {
            uint32_t first;
            uint16_t n;
            std::memcpy(&n, data.data() + 8u + size_t(i) * entrySize + 10u, 2);
            std::memcpy(&first, data.data() + 8u + size_t(i) * entrySize + 12u, 4);
            allCues = std::max(allCues, size_t(first) + n);
        }
        const size_t louds = cues + allCues * 4u;
        size_t withLoud = 0;
        for (uint32_t i = 0; i < count; ++i)
        {
            const uint8_t *e = data.data() + 8u + size_t(i) * entrySize;
            uint32_t lsn, first;
            uint16_t n;
            std::memcpy(&lsn, e, 4);
            std::memcpy(&n, e + 10, 2);
            std::memcpy(&first, e + 12, 4);
            if (cues + (size_t(first) + n) * 4u > data.size())
                break;
            FfxLipClip &clip = g_ffxLipClips[lsn];
            clip.speaker = e[8] ? uint16_t(e[8] << 8 | e[9]) : 0u;
            for (uint32_t k = 0; k < n; ++k)
            {
                const uint8_t *c = data.data() + cues + (size_t(first) + k) * 4u;
                clip.cues.emplace_back(float(c[0] | c[1] << 8) / 100.0f, char(c[2]));
            }
            if (v2)
            {
                uint32_t loudCount, loudFirst;
                std::memcpy(&loudCount, e + 16, 4);
                std::memcpy(&loudFirst, e + 20, 4);
                if (loudCount && louds + size_t(loudFirst) + loudCount <= data.size())
                {
                    clip.loud.assign(data.begin() + ptrdiff_t(louds + loudFirst), data.begin() + ptrdiff_t(louds + loudFirst + loudCount));
                    ++withLoud;
                }
            }
        }
        std::fprintf(stderr, "[ffx-lipsync] %zu voice clips (%zu with loudness) from %s\n", g_ffxLipClips.size(), withLoud, path);
        return !g_ffxLipClips.empty();
    }

    // A mouth pose, degrees about each bone's x: jaw (+ opens), lower lip (+ drops, - tucks up
    // under the teeth), upper lip (- lifts off the teeth, + presses down) and mouth corners
    // (+ up and out, - down and in); the last two on Tidus and Yuna only.
    struct FfxViseme
    {
        float jaw = 0.0f, lip = 0.0f, upper = 0.0f, corner = 0.0f;
    };

    // The pose of a Rhubarb mouth shape.
    FfxViseme ffxMouthShape(char shape)
    {
        switch (shape)
        {
        case 'A': return {0.0f, -1.5f, 5.0f, 0.0f};  // closed: M, B, P (lips pressed together)
        case 'B': return {4.0f, 1.5f, -5.0f, 3.0f};  // teeth almost together: most consonants, EE
        case 'C': return {9.0f, 3.0f, -5.0f, 2.0f};  // open: EH, AE
        case 'D': return {15.0f, 5.0f, -4.0f, 0.0f}; // wide open: AA
        case 'E': return {7.5f, 2.0f, -2.0f, -1.5f}; // rounded: AO, ER
        case 'F': return {3.0f, 0.5f, 1.0f, -3.0f};  // puckered: UW, OW, W
        case 'G': return {2.5f, -3.5f, -7.0f, 0.0f}; // F, V: lower lip under the upper teeth
        case 'H': return {7.5f, 2.5f, -4.0f, 1.0f};  // L
        default: return {};                          // X: at rest
        }
    }

    FfxViseme ffxMix(const FfxViseme &a, const FfxViseme &b, float k)
    {
        return {a.jaw + (b.jaw - a.jaw) * k, a.lip + (b.lip - a.lip) * k, a.upper + (b.upper - a.upper) * k,
                a.corner + (b.corner - a.corner) * k};
    }

    // The mouth <seconds> into a line. Each cue's shape is reached over 0.09 s from 0.05 s
    // before the cue (the mouth moves ahead of the sound), and the jaw and lips open as far as
    // the line is loud there (per 10 ms, from the clip's sound): with the shapes alone the mouth
    // held one opening for up to half a second, then jumped ("a cartoon with two states,
    // open and close", user 2026-12-07); now it moves with every syllable.
    // PS2X_FFX_LIPSYNC_LOUD=0: the shapes alone.
    FfxViseme ffxMouthAt(const FfxLipClip &clip, float seconds)
    {
        constexpr float lead = 0.05f, blend = 0.09f;
        const float t = seconds + lead;
        const auto next = std::upper_bound(clip.cues.begin(), clip.cues.end(), t,
                                           [](float x, const std::pair<float, char> &cue) { return x < cue.first; });
        if (next == clip.cues.begin())
            return {};
        const auto cue = std::prev(next);
        FfxViseme v = ffxMouthShape(cue->second);
        const float into = t - cue->first;
        if (into < blend)
        {
            const FfxViseme from = cue != clip.cues.begin() ? ffxMouthShape(std::prev(cue)->second) : FfxViseme{};
            float k = into / blend;
            k = k * k * (3.0f - 2.0f * k);
            v = ffxMix(from, v, k);
        }
        static const bool useLoud = !(std::getenv("PS2X_FFX_LIPSYNC_LOUD") && std::atoi(std::getenv("PS2X_FFX_LIPSYNC_LOUD")) == 0);
        if (useLoud && !clip.loud.empty())
        {
            const float f = std::max(0.0f, (seconds + 0.03f) * 100.0f);
            const size_t i = size_t(f);
            const float level = i + 1u < clip.loud.size() ? (clip.loud[i] + (clip.loud[i + 1u] - clip.loud[i]) * (f - float(i))) / 200.0f
                                : i < clip.loud.size()    ? clip.loud[i] / 200.0f
                                                          : 0.0f;
            const float open = 0.3f + 0.75f * level; // quiet: 30% of the shape; loud: about all of it
            v.jaw *= open;
            if (v.lip > 0.0f)
                v.lip *= open;
            if (v.upper < 0.0f)
                v.upper *= 0.5f + 0.5f * std::min(level, 1.0f);
        }
        return v;
    }

    // The bone of kind <kind> of an actor's model (FUN_00108798: chr +0x6c, table +0x20 of
    // 16-byte records, u16 kind in the low 14 bits and s16 bone, count +0x24), or -1.
    int32_t ffxBoneOfKind(const uint8_t *rdram, uint32_t actor, uint32_t kind)
    {
        auto word = [rdram](uint32_t address)
        {
            uint32_t w;
            std::memcpy(&w, rdram + (address & PS2_RAM_MASK), 4);
            return w;
        };
        const uint32_t chr = word(actor + 0x1D0u);
        const uint32_t kinds = chr ? word(chr + 0x6Cu) : 0u;
        if (!kinds)
            return -1;
        const uint32_t records = word(kinds + 0x20u), count = word(kinds + 0x24u);
        for (uint32_t i = 0; records && i < count && i < 256u; ++i)
        {
            uint16_t k;
            int16_t bone;
            std::memcpy(&k, rdram + ((records + i * 16u) & PS2_RAM_MASK), 2);
            std::memcpy(&bone, rdram + ((records + i * 16u + 2u) & PS2_RAM_MASK), 2);
            if ((k & 0x3FFFu) == kind)
                return bone;
        }
        return -1;
    }

    // The mouth of a swapped model (remap table <table>), after its animation update and
    // after the game's talking mouth (FUN_00109c08): jaw and lower lip at rest, turned by the
    // line it is speaking (lip sync) or else by the game's talking mouth. That one turns the
    // bone of kind 0xd (the jaw) by actor +0x4e8 tenths of a degree about the axis the chr
    // gives (chr +0x42: 0 x, 1 y, 2 z; +0x43 flips it), the gameplay chr's here: z for the
    // party, which twists the cutscene jaw sideways; it opens about x. Bones the motion
    // drives are left alone.
    void ffxPoseMouth(uint8_t *rdram, uint32_t actor, uint32_t table)
    {
        uint16_t chr;
        std::memcpy(&chr, rdram + (actor & PS2_RAM_MASK), 2);
        const FfxMouth *mouth = nullptr;
        for (const FfxMouth &m : kFfxMouths)
            if (m.chr == chr)
                mouth = &m;
        uint32_t block, nodes, records;
        std::memcpy(&block, rdram + ((actor + 0x1CCu) & PS2_RAM_MASK), 4);
        std::memcpy(&nodes, rdram + ((actor + 0x320u) & PS2_RAM_MASK), 4);
        if (!mouth || !block || !nodes)
            return;
        uint16_t bones, count;
        std::memcpy(&bones, rdram + ((block + 10u) & PS2_RAM_MASK), 2);
        std::memcpy(&records, rdram + ((block + 0x1Cu) & PS2_RAM_MASK), 4);
        std::memcpy(&count, rdram + ((table + 2u) & PS2_RAM_MASK), 2);
        const int32_t kindBone = ffxBoneOfKind(rdram, actor, 0xDu);
        const uint32_t jawBone = kindBone >= 0 ? uint32_t(kindBone) : mouth->jaw;
        const bool withLip = jawBone == mouth->jaw;
        if (!withLip)
        {
            static uint32_t warned = 0;
            if (!(warned & (1u << chr)))
            {
                warned |= 1u << chr;
                std::fprintf(stderr, "[ffx-lipsync] chr %u: the model's mouth bone is %d, not %u: lower lip left alone\n", chr,
                             kindBone, mouth->jaw);
            }
        }
        if (!records || jawBone >= bones || mouth->lip >= bones || count > 512u)
            return;
        bool upperFree = withLip && mouth->upper != 0u && mouth->upper < bones;
        bool cornersFree = withLip && mouth->cornerL != 0u && mouth->cornerL < bones && mouth->cornerR < bones;
        for (uint32_t c = 0; c < count; ++c)
        {
            uint16_t bone;
            std::memcpy(&bone, rdram + ((table + 8u + 2u * c) & PS2_RAM_MASK), 2);
            if (bone == jawBone || (withLip && bone == mouth->lip))
                return;
            if (bone == mouth->upper)
                upperFree = false;
            if (bone == mouth->cornerL || bone == mouth->cornerR)
                cornersFree = false;
        }
        static const float delay = []
        {
            const char *env = std::getenv("PS2X_FFX_LIPSYNC_DELAY");
            return env ? std::strtof(env, nullptr) / 1000.0f : 0.0f;
        }();
        static const bool log = std::getenv("PS2X_FFX_LIPSYNC_LOG") != nullptr;
        // PS2X_FFX_LIPSYNC_FORCE=<shapes> (tests): a shape held on every model; several letters
        // take turns, a second each, or with PS2X_FFX_LIPSYNC_FORCE_NEXT=<file> one more each
        // time that file appears (it is deleted).
        static const char *force = std::getenv("PS2X_FFX_LIPSYNC_FORCE");
        static const char *forceNext = std::getenv("PS2X_FFX_LIPSYNC_FORCE_NEXT");
        int16_t talk;
        std::memcpy(&talk, rdram + ((actor + 0x4E8u) & PS2_RAM_MASK), 2);
        FfxViseme mouthPose;
        mouthPose.jaw = std::fabs(float(talk)) / 10.0f;
        mouthPose.lip = mouthPose.jaw * 0.3f;
        if (force && *force)
        {
            static const auto forceStart = std::chrono::steady_clock::now();
            const size_t n = std::strlen(force);
            static size_t stepped = 0;
            if (forceNext && std::filesystem::exists(forceNext))
            {
                std::error_code ec;
                std::filesystem::remove(forceNext, ec);
                ++stepped;
            }
            const size_t k = (forceNext ? stepped
                                        : size_t(std::chrono::duration<double>(std::chrono::steady_clock::now() - forceStart).count())) %
                             n;
            mouthPose = ffxMouthShape(force[k]);
        }
        const ps2_voice_tap::Playing voice = g_ffxLipSync ? ps2_voice_tap::current() : ps2_voice_tap::Playing{};
        const auto clip = voice.clip ? g_ffxLipClips.find(voice.clip) : g_ffxLipClips.end();
        const uint32_t clipSpeaker = clip == g_ffxLipClips.end() ? 0u
                                     : clip->second.speaker  ? clip->second.speaker
                                                             : g_ffxLastVoiceSpeaker.load();
        // Who the game says is talking (FUN_00109c08): flap mode 0x3006b6 = 1 or 3 every actor,
        // 2 nobody, else the actors whose talk flag (+0x4e0) the event script set. The scripts
        // set it about 0.07 s into the actor's voice line and clear it as the line ends, but not
        // always: in the Kilika temple scene where Yuna prays, hers stayed set after her lines,
        // through Tidus's narration, and her mouth flapped on (user, 2026-12-07); and gating
        // lines on the flag left her mouth shut through her own lines there (user, same evening:
        // they play without her flag, or with mode 2).
        // So a line moves the mouth of the model of its speaker unless the game says another
        // model is the one talking while it plays and this one is not (narration over a scene
        // where someone else talks); a talk during which a line plays, or that starts within 3 s
        // of one (a pause in a voiced scene), is voiced (no flap: the lines say when the mouth
        // moves); the game's flap is left only to talks without a voice (text-only lines).
        // PS2X_FFX_LIPSYNC_ANY_TALK=1: the lines alone, as before (the game's flap whenever the
        // actor speaks no line).
        static const bool anyTalk = std::getenv("PS2X_FFX_LIPSYNC_ANY_TALK") != nullptr;
        const int mode = rdram[0x3006B6u];
        const bool flagged = rdram[(actor + 0x4E0u) & PS2_RAM_MASK] != 0;
        const bool talking = mode == 1 || mode == 3 || (mode != 2 && flagged);
        const bool live = clip != g_ffxLipClips.end() && !clip->second.cues.empty() &&
                          float(voice.seconds) - delay <= clip->second.cues.back().first + 0.1f;
        const double now = std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
        struct Talk
        {
            bool on = false;       // talking now
            bool voiced = false;   // a line played during the last talk (or this one)
            uint32_t line = 0;     // the voice line last looked at ...
            bool lineTalk = false; // ... and whether the actor talked while it played
        };
        static std::unordered_map<uint32_t, Talk> talks; // by actor; EE thread only
        static double lastLive = -1e9;                    // when a line last played
        if (live)
            lastLive = now;
        // The models the game flagged as talking (by their own flag, not a mode that makes every
        // actor talk) while the line <lineOf> played.
        static uint32_t lineOf = ~0u;
        static std::vector<uint32_t> lineTalkers;
        if (lineOf != voice.sequence)
        {
            lineOf = voice.sequence;
            lineTalkers.clear();
        }
        if (live && mode != 1 && mode != 3 && mode != 2 && flagged &&
            std::find(lineTalkers.begin(), lineTalkers.end(), actor) == lineTalkers.end())
            lineTalkers.push_back(actor);
        const bool othersTalk = std::any_of(lineTalkers.begin(), lineTalkers.end(), [actor](uint32_t a) { return a != actor; });
        Talk &tk = talks[actor];
        if (talking && !tk.on)
            tk.voiced = now - lastLive < 3.0;
        tk.on = talking;
        if (talking && live)
            tk.voiced = true;
        if (tk.line != voice.sequence)
        {
            tk.line = voice.sequence;
            tk.lineTalk = false;
        }
        if (talking)
            tk.lineTalk = true;
        const bool mine = clipSpeaker == uint32_t(uint8_t(mouth->speaker[0]) << 8 | uint8_t(mouth->speaker[1]));
        const bool says = live && mine && (tk.lineTalk || !othersTalk);
        bool speaking = false, hushed = false;
        if (!force && g_ffxLipSync && !anyTalk && tk.voiced && !says)
        {
            hushed = mouthPose.jaw != 0.0f; // the game's flap, during or right after a voiced talk
            mouthPose = {};
        }
        if (clip != g_ffxLipClips.end() && (anyTalk ? true : says))
        {
            if (mine)
            {
                speaking = true;
                mouthPose = ffxMouthAt(clip->second, float(voice.seconds) - delay);
                static uint32_t logged = 0;
                if (log && logged != voice.sequence)
                {
                    logged = voice.sequence;
                    std::fprintf(stderr, "[ffx-lipsync] clip %u: %s speaks (chr %u, actor %08x, jaw node %08x)\n",
                                 voice.clip, mouth->speaker, chr, actor, nodes + jawBone * 0x140u);
                }
            }
        }
        // PS2X_FFX_LIPSYNC_LOG=2: every change of what moves a model's mouth (R = its voice line,
        // F = the game's talking flap, h = that flap held still (voiced talk), - = nothing), of the
        // game's talk flag (actor +0x4e0) and flap mode (0x3006b6), of whether another model was
        // flagged during the line (others), and of the voice line playing.
        static const int logLevel = []
        {
            const char *env = std::getenv("PS2X_FFX_LIPSYNC_LOG");
            return env ? std::atoi(env) : 0;
        }();
        if (logLevel >= 2)
        {
            struct Seen
            {
                int flag = -1, mode = -1, others = -1;
                char source = 0;
                uint32_t sequence = ~0u, clip = ~0u;
            };
            static std::unordered_map<uint32_t, Seen> seen; // EE thread only
            static const auto t0 = std::chrono::steady_clock::now();
            const int flag = rdram[(actor + 0x4E0u) & PS2_RAM_MASK];
            const char source = speaking ? 'R' : hushed ? 'h' : talk != 0 ? 'F' : '-';
            Seen &s = seen[actor];
            if (s.flag != flag || s.mode != mode || s.others != int(othersTalk) || s.source != source ||
                s.sequence != voice.sequence || s.clip != voice.clip)
            {
                s = Seen{flag, mode, int(othersTalk), source, voice.sequence, voice.clip};
                std::fprintf(stderr,
                             "[ffx-mouth] %8.3f %s actor %08x flag %d mode %d others %d mouth %c talk %4d | voice clip %u "
                             "line %u %.2f s by %c%c\n",
                             std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count(), mouth->speaker,
                             actor, flag, mode, int(othersTalk), source, int(talk), voice.clip, voice.sequence, voice.seconds,
                             clipSpeaker ? char(clipSpeaker >> 8) : '-', clipSpeaker ? char(clipSpeaker & 0xFF) : '-');
            }
        }
        // PS2X_FFX_LIPSYNC_LOG=3 (tests): also the pose of every speaking mouth, every frame.
        if (logLevel >= 3 && speaking)
            std::fprintf(stderr, "[ffx-mouth-pose] %s line %u %.3f s jaw %.2f lip %.2f upper %.2f corner %.2f\n", mouth->speaker,
                         voice.sequence, voice.seconds, mouthPose.jaw * mouth->open, mouthPose.lip * mouth->open, mouthPose.upper,
                         mouthPose.corner);
        constexpr float radians = 3.14159265f / 180.0f;
        std::pair<uint32_t, float> turns[5] = {{jawBone, mouthPose.jaw * mouth->open}, {mouth->lip, mouthPose.lip * mouth->open}};
        uint32_t turnCount = withLip ? 2u : 1u;
        if (upperFree)
            turns[turnCount++] = {mouth->upper, mouthPose.upper};
        if (cornersFree)
        {
            turns[turnCount++] = {mouth->cornerL, mouthPose.corner};
            turns[turnCount++] = {mouth->cornerR, mouthPose.corner};
        }
        for (uint32_t i = 0; i < turnCount; ++i)
        {
            const uint32_t bone = turns[i].first;
            int16_t rest[3];
            std::memcpy(rest, rdram + ((records + bone * 20u + 2u) & PS2_RAM_MASK), sizeof(rest));
            const float rot[3] = {(rest[0] / 100.0f + turns[i].second) * radians, rest[1] / 100.0f * radians,
                                  rest[2] / 100.0f * radians};
            std::memcpy(rdram + ((nodes + bone * 0x140u + 0xF0u) & PS2_RAM_MASK), rot, sizeof(rot));
        }
    }

    PS2Runtime::RecompiledFunction g_ffxTalkingMouth = nullptr;

    void ffxSwappedTalkingMouth(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t actor = GPR_U32(ctx, 4);
        g_ffxTalkingMouth(rdram, ctx, runtime);
        if (const uint32_t table = ffxSelfRemapTable(rdram, actor))
            ffxPoseMouth(rdram, actor, table);
    }

    // Blinking: the gameplay motions a swapped cutscene model plays leave its eyelids open for
    // good. Its upper eyelids (bones found by turning each face bone in turn: +x lowers the lid;
    // Auron has one, his right eye is scarred shut) close now and then: every 2-6 s at random,
    // sometimes twice in a row; 0.07 s down, 0.05 s shut, 0.13 s up. Lids the motion drives are
    // left alone. PS2X_FFX_BLINK=0 turns it off; PS2X_FFX_BLINK_FORCE=1 holds every lid shut, =2
    // also the ones the motion drives (tests: cutscene close-ups show whether the bones are right).
    struct FfxEyes
    {
        uint16_t chr;
        uint16_t lids[2]; // 0xFFFF = none
        float shut;       // degrees about x that close the lid
    };
    constexpr FfxEyes kFfxEyes[] = {
        {1u, {131u, 132u}, 30.0f}, {2u, {128u, 130u}, 30.0f}, {3u, {69u, 0xFFFFu}, 30.0f}, {4u, {31u, 32u}, 30.0f},
        {5u, {67u, 68u}, 30.0f},   {6u, {231u, 232u}, 30.0f}, {7u, {145u, 146u}, 30.0f}, {8u, {116u, 117u}, 30.0f},
    };

    // How far the lids are shut (0-1) <t> seconds after a blink started.
    float ffxBlinkAt(double t)
    {
        constexpr double down = 0.07, hold = 0.05, up = 0.13;
        auto ease = [](double k) { return float(k * k * (3.0 - 2.0 * k)); };
        if (t < 0.0 || t >= down + hold + up)
            return 0.0f;
        if (t < down)
            return ease(t / down);
        if (t < down + hold)
            return 1.0f;
        return 1.0f - ease((t - down - hold) / up);
    }

    void ffxPoseEyes(uint8_t *rdram, uint32_t actor, uint32_t table)
    {
        static const bool off = []
        {
            const char *env = std::getenv("PS2X_FFX_BLINK");
            return env && env[0] == '0';
        }();
        static const char *forceEnv = std::getenv("PS2X_FFX_BLINK_FORCE");
        static const bool force = forceEnv != nullptr, forceDriven = forceEnv && forceEnv[0] == '2';
        if (off)
            return;
        uint16_t chr;
        std::memcpy(&chr, rdram + (actor & PS2_RAM_MASK), 2);
        const FfxEyes *eyes = nullptr;
        for (const FfxEyes &e : kFfxEyes)
            if (e.chr == chr)
                eyes = &e;
        uint32_t block, nodes, records;
        std::memcpy(&block, rdram + ((actor + 0x1CCu) & PS2_RAM_MASK), 4);
        std::memcpy(&nodes, rdram + ((actor + 0x320u) & PS2_RAM_MASK), 4);
        if (!eyes || !block || !nodes)
            return;
        uint16_t bones, count;
        std::memcpy(&bones, rdram + ((block + 10u) & PS2_RAM_MASK), 2);
        std::memcpy(&records, rdram + ((block + 0x1Cu) & PS2_RAM_MASK), 4);
        std::memcpy(&count, rdram + ((table + 2u) & PS2_RAM_MASK), 2);
        if (!records || count > 512u)
            return;

        // Each actor's next blink, from its own random sequence.
        struct Blink
        {
            double start = -1.0, next = 0.0;
            uint32_t seed = 0;
        };
        static std::unordered_map<uint32_t, Blink> blinks;
        const double now = std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
        Blink &b = blinks[actor];
        auto random = [&b]
        {
            b.seed = b.seed * 1664525u + 1013904223u;
            return double(b.seed >> 8) / double(1u << 24);
        };
        if (b.next == 0.0)
        {
            b.seed = actor * 2654435761u;
            b.next = now + 0.5 + 3.0 * random();
        }
        if (now >= b.next)
        {
            b.start = now;
            b.next = now + (random() < 0.15 ? 0.35 : 2.0 + 4.0 * random());
        }
        const float shut = force ? 1.0f : ffxBlinkAt(now - b.start);

        constexpr float radians = 3.14159265f / 180.0f;
        for (const uint16_t lid : eyes->lids)
        {
            if (lid >= bones)
                continue;
            bool driven = false;
            for (uint32_t c = 0; c < count && !driven; ++c)
            {
                uint16_t bone;
                std::memcpy(&bone, rdram + ((table + 8u + 2u * c) & PS2_RAM_MASK), 2);
                driven = bone == lid;
            }
            if (driven && !forceDriven)
                continue;
            int16_t rest[3];
            std::memcpy(rest, rdram + ((records + lid * 20u + 2u) & PS2_RAM_MASK), sizeof(rest));
            const float rot[3] = {(rest[0] / 100.0f + shut * eyes->shut) * radians, rest[1] / 100.0f * radians,
                                  rest[2] / 100.0f * radians};
            std::memcpy(rdram + ((nodes + lid * 0x140u + 0xF0u) & PS2_RAM_MASK), rot, sizeof(rot));
        }
    }

    // Fingers: a cutscene model's hands have four fingers and a thumb of five bones each (a
    // base, the knuckle, then three joints). The remap table for its gameplay chr has no
    // place for that chr's own finger bones (per hand, two "mitten" fingers of two joints and
    // a thumb), so the gameplay motions it plays here never move them and every hand stays
    // wide open (Tidus around his sword hilt). Around each animation update those gameplay
    // channels are routed to spare cutscene finger bones (table entries patched, then put
    // back; the bones first get the values those channels had, so the motion blends from
    // them). Each cutscene finger then turns in hand space as its gameplay finger turned
    // from rest: the knuckle by the first gameplay joint, the next joint by the second, the
    // last by half of it. Gameplay finger bones rest unturned and the hands match, so the
    // turns carry over through the cutscene bones' rest frames. Auron's gameplay hands have
    // no finger bones: his are held in a fixed curl about the knuckles' z (the sign closes
    // the hand toward the thumb), a grip on the sword hand and a loose one on the hand that
    // hangs out of his robe. A rotation is Rz * Ry * Rx: the bone matrix turns about x,
    // then y, then z (FUN_002da318, FUN_002da3c0, FUN_002da270). PS2X_FFX_FINGERS=0 turns it
    // off; PS2X_FFX_FINGERS_LOG=1 logs the routed gameplay rotations now and then.
    struct FfxFinger
    {
        uint16_t chr;
        uint16_t from[2];  // gameplay bones: first and second joint (0xFFFF = none)
        uint16_t bones[5]; // base, knuckle, three joints
        float grip;        // no gameplay finger: the knuckle's turn about z, in degrees (0 = left alone)
    };
    constexpr FfxFinger kFfxFingers[] = {
        // Tidus
        {1u, {18u, 19u}, {23u, 24u, 25u, 26u, 27u}, 0.0f},
        {1u, {20u, 21u}, {28u, 29u, 30u, 31u, 32u}, 0.0f},
        {1u, {18u, 19u}, {33u, 34u, 35u, 36u, 37u}, 0.0f},
        {1u, {20u, 21u}, {38u, 39u, 40u, 41u, 42u}, 0.0f},
        {1u, {22u, 0xFFFFu}, {43u, 44u, 45u, 46u, 47u}, 0.0f},
        {1u, {44u, 45u}, {69u, 70u, 71u, 72u, 73u}, 0.0f},
        {1u, {46u, 47u}, {74u, 75u, 76u, 77u, 78u}, 0.0f},
        {1u, {44u, 45u}, {79u, 80u, 81u, 82u, 83u}, 0.0f},
        {1u, {46u, 47u}, {84u, 85u, 86u, 87u, 88u}, 0.0f},
        {1u, {48u, 0xFFFFu}, {89u, 90u, 91u, 92u, 93u}, 0.0f},
        // Yuna
        {2u, {20u, 21u}, {23u, 24u, 25u, 26u, 27u}, 0.0f},
        {2u, {18u, 19u}, {28u, 29u, 30u, 31u, 32u}, 0.0f},
        {2u, {18u, 19u}, {33u, 34u, 35u, 36u, 37u}, 0.0f},
        {2u, {20u, 21u}, {38u, 39u, 40u, 41u, 42u}, 0.0f},
        {2u, {22u, 0xFFFFu}, {43u, 44u, 45u, 46u, 47u}, 0.0f},
        {2u, {45u, 46u}, {68u, 69u, 70u, 71u, 72u}, 0.0f},
        {2u, {43u, 44u}, {73u, 74u, 75u, 76u, 77u}, 0.0f},
        {2u, {43u, 44u}, {78u, 79u, 80u, 81u, 82u}, 0.0f},
        {2u, {45u, 46u}, {83u, 84u, 85u, 86u, 87u}, 0.0f},
        {2u, {47u, 0xFFFFu}, {88u, 89u, 90u, 91u, 92u}, 0.0f},
        // Auron: no gameplay finger bones; sword hand (95) gripping, the one in his robe (168) hanging loose
        {3u, {0xFFFFu, 0xFFFFu}, {107u, 108u, 109u, 110u, 111u}, -50.0f},
        {3u, {0xFFFFu, 0xFFFFu}, {112u, 113u, 114u, 115u, 116u}, -50.0f},
        {3u, {0xFFFFu, 0xFFFFu}, {117u, 118u, 119u, 120u, 121u}, -50.0f},
        {3u, {0xFFFFu, 0xFFFFu}, {122u, 123u, 124u, 125u, 126u}, -50.0f},
        {3u, {0xFFFFu, 0xFFFFu}, {127u, 128u, 129u, 130u, 131u}, 0.0f},
        {3u, {0xFFFFu, 0xFFFFu}, {175u, 176u, 177u, 178u, 179u}, 0.0f},
        {3u, {0xFFFFu, 0xFFFFu}, {180u, 181u, 182u, 183u, 184u}, -25.0f},
        {3u, {0xFFFFu, 0xFFFFu}, {185u, 186u, 187u, 188u, 189u}, -25.0f},
        {3u, {0xFFFFu, 0xFFFFu}, {190u, 191u, 192u, 193u, 194u}, -25.0f},
        {3u, {0xFFFFu, 0xFFFFu}, {195u, 196u, 197u, 198u, 199u}, -25.0f},
        // Kimahri (his gameplay thumbs have two joints)
        {4u, {33u, 34u}, {70u, 71u, 72u, 73u, 74u}, 0.0f},
        {4u, {33u, 34u}, {75u, 76u, 77u, 78u, 79u}, 0.0f},
        {4u, {31u, 32u}, {80u, 81u, 82u, 83u, 84u}, 0.0f},
        {4u, {31u, 32u}, {85u, 86u, 87u, 88u, 89u}, 0.0f},
        {4u, {29u, 30u}, {90u, 91u, 92u, 93u, 94u}, 0.0f},
        {4u, {58u, 59u}, {116u, 117u, 118u, 119u, 120u}, 0.0f},
        {4u, {56u, 57u}, {121u, 122u, 123u, 124u, 125u}, 0.0f},
        {4u, {58u, 59u}, {126u, 127u, 128u, 129u, 130u}, 0.0f},
        {4u, {56u, 57u}, {131u, 132u, 133u, 134u, 135u}, 0.0f},
        {4u, {60u, 61u}, {136u, 137u, 138u, 139u, 140u}, 0.0f},
        // Wakka
        {5u, {51u, 52u}, {100u, 101u, 102u, 103u, 104u}, 0.0f},
        {5u, {51u, 52u}, {105u, 106u, 107u, 108u, 109u}, 0.0f},
        {5u, {54u, 55u}, {110u, 111u, 112u, 113u, 114u}, 0.0f},
        {5u, {54u, 55u}, {115u, 116u, 117u, 118u, 119u}, 0.0f},
        {5u, {53u, 0xFFFFu}, {120u, 121u, 122u, 123u, 124u}, 0.0f},
        {5u, {79u, 80u}, {147u, 148u, 149u, 150u, 151u}, 0.0f},
        {5u, {79u, 80u}, {152u, 153u, 154u, 155u, 156u}, 0.0f},
        {5u, {81u, 82u}, {157u, 158u, 159u, 160u, 161u}, 0.0f},
        {5u, {81u, 82u}, {162u, 163u, 164u, 165u, 166u}, 0.0f},
        {5u, {78u, 0xFFFFu}, {167u, 168u, 169u, 170u, 171u}, 0.0f},
        // Lulu
        {6u, {94u, 0xFFFFu}, {96u, 97u, 98u, 99u, 100u}, 0.0f},
        {6u, {90u, 91u}, {101u, 102u, 103u, 104u, 105u}, 0.0f},
        {6u, {92u, 93u}, {106u, 107u, 108u, 109u, 110u}, 0.0f},
        {6u, {92u, 93u}, {111u, 112u, 113u, 114u, 115u}, 0.0f},
        {6u, {90u, 91u}, {116u, 117u, 118u, 119u, 120u}, 0.0f},
        {6u, {119u, 0xFFFFu}, {141u, 142u, 143u, 144u, 145u}, 0.0f},
        {6u, {115u, 116u}, {146u, 147u, 148u, 149u, 150u}, 0.0f},
        {6u, {117u, 118u}, {151u, 152u, 153u, 154u, 155u}, 0.0f},
        {6u, {117u, 118u}, {156u, 157u, 158u, 159u, 160u}, 0.0f},
        {6u, {115u, 116u}, {161u, 162u, 163u, 164u, 165u}, 0.0f},
        // Rikku (hand 15's gameplay fingers are mapped to zero-length bones 16-20: read there)
        {7u, {17u, 18u}, {26u, 27u, 28u, 29u, 30u}, 0.0f},
        {7u, {17u, 18u}, {31u, 32u, 33u, 34u, 35u}, 0.0f},
        {7u, {19u, 20u}, {36u, 37u, 38u, 39u, 40u}, 0.0f},
        {7u, {19u, 20u}, {41u, 42u, 43u, 44u, 45u}, 0.0f},
        {7u, {16u, 0xFFFFu}, {46u, 47u, 48u, 49u, 50u}, 0.0f},
        {7u, {49u, 50u}, {78u, 79u, 80u, 81u, 82u}, 0.0f},
        {7u, {49u, 50u}, {83u, 84u, 85u, 86u, 87u}, 0.0f},
        {7u, {51u, 52u}, {88u, 89u, 90u, 91u, 92u}, 0.0f},
        {7u, {51u, 52u}, {93u, 94u, 95u, 96u, 97u}, 0.0f},
        {7u, {48u, 0xFFFFu}, {98u, 99u, 100u, 101u, 102u}, 0.0f},
        // Seymour
        {8u, {107u, 0xFFFFu}, {154u, 155u, 156u, 157u, 158u}, 0.0f},
        {8u, {110u, 111u}, {159u, 160u, 161u, 162u, 163u}, 0.0f},
        {8u, {108u, 109u}, {164u, 165u, 166u, 167u, 168u}, 0.0f},
        {8u, {108u, 109u}, {169u, 170u, 171u, 172u, 173u}, 0.0f},
        {8u, {110u, 111u}, {174u, 175u, 176u, 177u, 178u}, 0.0f},
        {8u, {133u, 134u}, {200u, 201u, 202u, 203u, 204u}, 0.0f},
        {8u, {135u, 136u}, {205u, 206u, 207u, 208u, 209u}, 0.0f},
        {8u, {135u, 136u}, {210u, 211u, 212u, 213u, 214u}, 0.0f},
        {8u, {133u, 134u}, {215u, 216u, 217u, 218u, 219u}, 0.0f},
        {8u, {137u, 0xFFFFu}, {220u, 221u, 222u, 223u, 224u}, 0.0f},
    };

    struct FfxMat3
    {
        float m[9]; // row-major
    };

    FfxMat3 ffxEulerMatrix(const float r[3])
    {
        const float cx = std::cos(r[0]), sx = std::sin(r[0]), cy = std::cos(r[1]), sy = std::sin(r[1]), cz = std::cos(r[2]),
                    sz = std::sin(r[2]);
        return {{cz * cy, cz * sy * sx - sz * cx, cz * sy * cx + sz * sx, sz * cy, sz * sy * sx + cz * cx, sz * sy * cx - cz * sx, -sy,
                 cy * sx, cy * cx}};
    }

    FfxMat3 ffxMul(const FfxMat3 &a, const FfxMat3 &b)
    {
        FfxMat3 c{};
        for (int i = 0; i < 3; ++i)
            for (int j = 0; j < 3; ++j)
                c.m[i * 3 + j] = a.m[i * 3] * b.m[j] + a.m[i * 3 + 1] * b.m[3 + j] + a.m[i * 3 + 2] * b.m[6 + j];
        return c;
    }

    FfxMat3 ffxTranspose(const FfxMat3 &a)
    {
        return {{a.m[0], a.m[3], a.m[6], a.m[1], a.m[4], a.m[7], a.m[2], a.m[5], a.m[8]}};
    }

    void ffxMatrixEuler(const FfxMat3 &a, float r[3])
    {
        const float sy = std::clamp(-a.m[6], -1.0f, 1.0f);
        r[1] = std::asin(sy);
        if (std::fabs(sy) < 0.9999f)
        {
            r[0] = std::atan2(a.m[7], a.m[8]);
            r[2] = std::atan2(a.m[3], a.m[0]);
        }
        else
        {
            r[0] = 0.0f;
            r[2] = std::atan2(-a.m[1], a.m[4]);
        }
    }

    // The gameplay finger channels of one actor: the cutscene bone each is routed to (or that
    // the table already gives it), the one read after the update and the rotation it last had.
    struct FfxFingerChannels
    {
        static constexpr uint32_t kMax = 24u;
        uint16_t chr = 0;
        uint32_t count = 0;
        uint16_t gameplay[kMax], slot[kMax], source[kMax];
        bool routed[kMax], patched[kMax];
        float rot[kMax][3];
    };

    bool ffxFingersOn()
    {
        static const bool on = []
        {
            const char *env = std::getenv("PS2X_FFX_FINGERS");
            return !env || env[0] != '0';
        }();
        return on;
    }

    FfxFingerChannels &ffxFingerChannels(uint32_t actor, uint16_t chr)
    {
        static std::unordered_map<uint32_t, FfxFingerChannels> channels;
        FfxFingerChannels &c = channels[actor];
        if (c.chr == chr)
            return c;
        c = {};
        c.chr = chr;
        for (const FfxFinger &f : kFfxFingers)
            for (uint32_t k = 0; f.chr == chr && k < 2u; ++k)
            {
                if (f.from[k] == 0xFFFFu || c.count == FfxFingerChannels::kMax ||
                    std::find(c.gameplay, c.gameplay + c.count, f.from[k]) != c.gameplay + c.count)
                    continue;
                c.gameplay[c.count] = f.from[k];
                c.slot[c.count] = f.bones[k];
                c.routed[c.count] = c.patched[c.count] = false;
                c.rot[c.count][0] = c.rot[c.count][1] = c.rot[c.count][2] = 0.0f;
                ++c.count;
            }
        return c;
    }

    // Before the animation update (<before>): routes each channel the table leaves out to its
    // cutscene bone, which gets the channel's last rotation (a channel the table maps already
    // is read where it goes). After it: keeps what the motion wrote and puts the table back.
    void ffxRouteFingerChannels(uint8_t *rdram, uint32_t actor, uint32_t table, FfxFingerChannels &c, bool before)
    {
        uint32_t block, nodes;
        std::memcpy(&block, rdram + ((actor + 0x1CCu) & PS2_RAM_MASK), 4);
        std::memcpy(&nodes, rdram + ((actor + 0x320u) & PS2_RAM_MASK), 4);
        if (!block || !nodes)
            return;
        uint16_t bones, count;
        std::memcpy(&bones, rdram + ((block + 10u) & PS2_RAM_MASK), 2);
        std::memcpy(&count, rdram + ((table + 2u) & PS2_RAM_MASK), 2);
        for (uint32_t i = 0; i < c.count; ++i)
        {
            const uint32_t entry = table + 8u + 2u * c.gameplay[i];
            const uint32_t rot = nodes + c.slot[i] * 0x140u + 0xF0u;
            if (before)
            {
                uint16_t bone = 0xFFFFu;
                if (c.gameplay[i] < count)
                    std::memcpy(&bone, rdram + (entry & PS2_RAM_MASK), 2);
                c.patched[i] = bone == 0xFFFFu && c.gameplay[i] < count && c.slot[i] < bones;
                c.source[i] = c.patched[i] ? c.slot[i] : bone;
                c.routed[i] = c.source[i] < bones;
                if (!c.patched[i])
                    continue;
                std::memcpy(rdram + (entry & PS2_RAM_MASK), &c.slot[i], 2);
                std::memcpy(rdram + (rot & PS2_RAM_MASK), c.rot[i], sizeof(c.rot[i]));
            }
            else if (c.routed[i])
            {
                const uint16_t none = 0xFFFFu;
                std::memcpy(c.rot[i], rdram + ((nodes + c.source[i] * 0x140u + 0xF0u) & PS2_RAM_MASK), sizeof(c.rot[i]));
                if (c.patched[i])
                    std::memcpy(rdram + (entry & PS2_RAM_MASK), &none, 2);
            }
        }
        static const bool log = std::getenv("PS2X_FFX_FINGERS_LOG") != nullptr;
        static uint32_t calls = 0;
        if (log && !before && c.count && (calls++ % 90u) == 0u)
        {
            constexpr float degrees = 180.0f / 3.14159265f;
            std::fprintf(stderr, "[ffx-fingers] actor %08x chr %u:", actor, c.chr);
            for (uint32_t i = 0; i < c.count; ++i)
                std::fprintf(stderr, " %u%s(%.0f %.0f %.0f)", c.gameplay[i], c.routed[i] ? "" : "!", c.rot[i][0] * degrees,
                             c.rot[i][1] * degrees, c.rot[i][2] * degrees);
            std::fprintf(stderr, "\n");
        }
    }

    // After the animation update: the cutscene fingers of a swapped model, from the routed
    // channels (above) or the fixed grip.
    void ffxPoseFingers(uint8_t *rdram, uint32_t actor, const FfxFingerChannels &c)
    {
        uint32_t block, nodes, records;
        std::memcpy(&block, rdram + ((actor + 0x1CCu) & PS2_RAM_MASK), 4);
        std::memcpy(&nodes, rdram + ((actor + 0x320u) & PS2_RAM_MASK), 4);
        if (!block || !nodes)
            return;
        uint16_t bones;
        std::memcpy(&bones, rdram + ((block + 10u) & PS2_RAM_MASK), 2);
        std::memcpy(&records, rdram + ((block + 0x1Cu) & PS2_RAM_MASK), 4);
        if (!records)
            return;
        constexpr float radians = 3.14159265f / 180.0f;
        auto channel = [&c](uint16_t gameplay) -> const float *
        {
            for (uint32_t i = 0; gameplay != 0xFFFFu && i < c.count; ++i)
                if (c.gameplay[i] == gameplay)
                    return c.routed[i] ? c.rot[i] : nullptr;
            return nullptr;
        };
        for (const FfxFinger &f : kFfxFingers)
        {
            if (f.chr != c.chr || *std::max_element(f.bones, f.bones + 5) >= bones)
                continue;
            const float *first = channel(f.from[0]), *second = channel(f.from[1]);
            if (f.from[0] != 0xFFFFu && !first)
                continue;
            float rest[5][3];
            FfxMat3 frame[5];
            for (uint32_t k = 0; k < 5u; ++k)
            {
                int16_t r[3], t[3];
                std::memcpy(r, rdram + ((records + f.bones[k] * 20u + 2u) & PS2_RAM_MASK), sizeof(r));
                std::memcpy(t, rdram + ((records + f.bones[k] * 20u + 8u) & PS2_RAM_MASK), sizeof(t));
                for (uint32_t a = 0; a < 3u; ++a)
                    rest[k][a] = r[a] / 100.0f * radians;
                frame[k] = ffxEulerMatrix(rest[k]);
                const float translation[3] = {float(t[0]), float(t[1]), float(t[2])};
                std::memcpy(rdram + ((nodes + f.bones[k] * 0x140u + 0x100u) & PS2_RAM_MASK), translation, sizeof(translation));
            }
            float pose[5][3];
            std::memcpy(pose, rest, sizeof(pose));
            if (first)
            {
                const float none[3] = {}, half[3] = {second ? second[0] * 0.5f : 0.0f, second ? second[1] * 0.5f : 0.0f,
                                                    second ? second[2] * 0.5f : 0.0f};
                const FfxMat3 turns[3] = {ffxEulerMatrix(first), ffxEulerMatrix(second ? second : none), ffxEulerMatrix(half)};
                FfxMat3 parent = frame[0]; // rest frame, in hand space, of the parent of the bone turned next
                for (uint32_t k = 1; k < 4u; ++k)
                {
                    ffxMatrixEuler(ffxMul(ffxMul(ffxTranspose(parent), ffxMul(turns[k - 1], parent)), frame[k]), pose[k]);
                    parent = ffxMul(parent, frame[k]);
                }
            }
            else if (f.grip != 0.0f)
            {
                const float scale[3] = {1.0f, 1.4f, 0.8f};
                for (uint32_t k = 1; k < 4u; ++k)
                {
                    const float turn[3] = {0.0f, 0.0f, f.grip * scale[k - 1] * radians};
                    ffxMatrixEuler(ffxMul(frame[k], ffxEulerMatrix(turn)), pose[k]);
                }
            }
            for (uint32_t k = 0; k < 5u; ++k)
                std::memcpy(rdram + ((nodes + f.bones[k] * 0x140u + 0xF0u) & PS2_RAM_MASK), pose[k], sizeof(pose[k]));
        }
    }

    // FUN_002d4738 (start a voice line, a0 = voice id): the speaker letters for lip sync.
    void ffxPlayVoice(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t id = GPR_U32(ctx, 4);
        g_ffxLastVoiceSpeaker.store((0x60u + ((id >> 6) & 31u)) << 8 | (0x60u + (id & 31u)));
        static const bool who = std::getenv("PS2X_FFX_VOICE_WHO") != nullptr;
        if (who)
            logVoiceWho(rdram, ctx);
        g_ffxPlayVoice(rdram, ctx, runtime);
    }

    void ffxRemappedAnimationUpdate(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t actor = GPR_U32(ctx, 4);
        uint32_t current;
        std::memcpy(&current, rdram + ((actor + 0x764u) & PS2_RAM_MASK), 4);
        const uint32_t selfTable = ffxSelfRemapTable(rdram, actor);
        if (current == 0u && selfTable)
            std::memcpy(rdram + ((actor + 0x764u) & PS2_RAM_MASK), &selfTable, 4);
        if (selfTable)
            ffxRestoreRestScales(rdram, actor, selfTable);
        // Fingers only under the actor's own table (another chr's motion maps its own way).
        FfxFingerChannels *fingers = nullptr;
        if (selfTable && (current == 0u || current == selfTable) && ffxFingersOn())
        {
            uint16_t chr;
            std::memcpy(&chr, rdram + (actor & PS2_RAM_MASK), 2);
            fingers = &ffxFingerChannels(actor, chr);
            ffxRouteFingerChannels(rdram, actor, selfTable, *fingers, true);
        }
        g_ffxAnimationUpdate(rdram, ctx, runtime);
        if (fingers)
            ffxRouteFingerChannels(rdram, actor, selfTable, *fingers, false);
        if (selfTable)
            ffxRestoreRestScales(rdram, actor, selfTable);
        if (selfTable)
        {
            ffxPoseMouth(rdram, actor, selfTable);
            ffxPoseEyes(rdram, actor, selfTable);
        }
        if (fingers)
            ffxPoseFingers(rdram, actor, *fingers);
        static const bool poke = std::getenv("PS2X_FFX_BONE_POKE") != nullptr;
        if (poke)
            ffxPokeBone(rdram, actor);
        static const bool heapLog = std::getenv("PS2X_FFX_HEAP_LOG") != nullptr;
        if (heapLog)
        {
            static std::vector<uint32_t> shown;
            uint16_t chrId;
            std::memcpy(&chrId, rdram + (actor & PS2_RAM_MASK), 2);
            if (chrId < 0x10u && std::find(shown.begin(), shown.end(), actor) == shown.end())
            {
                shown.push_back(actor);
                uint32_t images, cluts;
                uint16_t imageCount, clutCount;
                std::memcpy(&cluts, rdram + ((actor + 0x6F0u) & PS2_RAM_MASK), 4);
                std::memcpy(&clutCount, rdram + ((actor + 0x6F4u) & PS2_RAM_MASK), 2);
                std::memcpy(&images, rdram + ((actor + 0x6F8u) & PS2_RAM_MASK), 4);
                std::memcpy(&imageCount, rdram + ((actor + 0x6FCu) & PS2_RAM_MASK), 2);
                std::fprintf(stderr, "[ffx-vram] actor %08x chr %04x: %u images", actor, chrId, imageCount);
                for (uint32_t k = 0; images && k < imageCount; ++k)
                {
                    uint16_t blocks;
                    int16_t place;
                    std::memcpy(&blocks, rdram + ((images + k * 0x70u + 0x66u) & PS2_RAM_MASK), 2);
                    std::memcpy(&place, rdram + ((images + k * 0x70u + 0x68u) & PS2_RAM_MASK), 2);
                    std::fprintf(stderr, " %u blocks (at %d)", blocks, place);
                }
                std::fprintf(stderr, ", %u CLUTs\n", clutCount);
            }
        }
        // PS2X_FFX_POSE_DUMP=<chr hex>[,...]: every 150 updates of such an actor, the local
        // pose of each bone (node +0xf0 rotation, +0x100 translation, +0x110 scale).
        static const std::vector<uint32_t> dumpChrs = []
        {
            std::vector<uint32_t> chrs;
            for (const char *p = std::getenv("PS2X_FFX_POSE_DUMP"); p && *p;)
            {
                char *end = nullptr;
                chrs.push_back(uint32_t(std::strtoul(p, &end, 16)));
                if (end == p)
                    break;
                p = (*end == ',') ? end + 1 : end;
            }
            return chrs;
        }();
        if (dumpChrs.empty())
            return;
        uint16_t id;
        std::memcpy(&id, rdram + (actor & PS2_RAM_MASK), 2);
        if (std::find(dumpChrs.begin(), dumpChrs.end(), uint32_t(id)) == dumpChrs.end())
            return;
        static std::vector<std::pair<uint32_t, uint32_t>> calls;
        auto it = std::find_if(calls.begin(), calls.end(), [actor](const auto &c) { return c.first == actor; });
        if (it == calls.end())
            it = calls.insert(calls.end(), {actor, 0u});
        if ((it->second++ % 150u) != 0u)
            return;
        uint32_t block, nodes;
        std::memcpy(&block, rdram + ((actor + 0x1CCu) & PS2_RAM_MASK), 4);
        std::memcpy(&nodes, rdram + ((actor + 0x320u) & PS2_RAM_MASK), 4);
        uint16_t bones;
        std::memcpy(&bones, rdram + ((block + 10u) & PS2_RAM_MASK), 2);
        std::fprintf(stderr, "[ffx-pose] actor %08x chr %04x update %u bones %u\n", actor, id, it->second - 1u, bones);
        // PS2X_FFX_ACTOR_DUMP=1: the actor's first 0x900 bytes and its chr object's first
        // 0x200, as words (to diff a swapped model's actor against the stock one).
        static const bool actorDump = std::getenv("PS2X_FFX_ACTOR_DUMP") != nullptr;
        if (actorDump)
        {
            uint32_t chr;
            std::memcpy(&chr, rdram + ((actor + 0x1D0u) & PS2_RAM_MASK), 4);
            for (const auto &[base, bytes, name] : {std::tuple<uint32_t, uint32_t, const char *>{actor, 0x900u, "actor"}, {chr, 0x200u, "chr"}})
                for (uint32_t off = 0; base && off < bytes; off += 16u)
                {
                    uint32_t w[4];
                    std::memcpy(w, rdram + ((base + off) & PS2_RAM_MASK), 16);
                    std::fprintf(stderr, "[ffx-actor] %s +%03x: %08x %08x %08x %08x\n", name, off, w[0], w[1], w[2], w[3]);
                }
        }
        for (uint32_t b = 0; b < bones; ++b)
        {
            float f[9];
            std::memcpy(f, rdram + ((nodes + b * 0x140u + 0xF0u) & PS2_RAM_MASK), 12);
            std::memcpy(f + 3, rdram + ((nodes + b * 0x140u + 0x100u) & PS2_RAM_MASK), 12);
            std::memcpy(f + 6, rdram + ((nodes + b * 0x140u + 0x110u) & PS2_RAM_MASK), 12);
            std::fprintf(stderr, "[ffx-pose]   %3u %8.4f %8.4f %8.4f | %8.1f %8.1f %8.1f | %6.3f %6.3f %6.3f\n", b, f[0], f[1], f[2],
                         f[3], f[4], f[5], f[6], f[7], f[8]);
        }
    }

    // PS2X_FFX_CULL_LOG=<chr hex>: the actor visibility test FUN_0010b558 (1 = not drawn)
    // for actors of that chr, whenever its result or the actor's draw flags change.
    PS2Runtime::RecompiledFunction g_ffxVisibilityTest = nullptr;

    void ffxLoggedVisibilityTest(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t actor = GPR_U32(ctx, 4);
        g_ffxVisibilityTest(rdram, ctx, runtime);
        static const uint32_t chrWanted = uint32_t(std::strtoul(std::getenv("PS2X_FFX_CULL_LOG"), nullptr, 16));
        uint16_t chr;
        std::memcpy(&chr, rdram + (actor & PS2_RAM_MASK), 2);
        if (chr != chrWanted)
            return;
        uint64_t flags;
        std::memcpy(&flags, rdram + ((actor + 0x1A0u) & PS2_RAM_MASK), 8);
        float alpha;
        std::memcpy(&alpha, rdram + ((actor + 0x34Cu) & PS2_RAM_MASK), 4);
        const uint32_t result = GPR_U32(ctx, 2), cull = rdram[(actor + 0x18Cu) & PS2_RAM_MASK],
                       layer = rdram[(actor + 0x193u) & PS2_RAM_MASK];
        // Mesh parts (actor +0x1c8, 0x30 bytes each, count at block +6): +0x18 hidden,
        // +0x14 opacity.
        uint32_t parts = 0, hidden = 0, clear = 0, block, records;
        std::memcpy(&block, rdram + ((actor + 0x1CCu) & PS2_RAM_MASK), 4);
        std::memcpy(&records, rdram + ((actor + 0x1C8u) & PS2_RAM_MASK), 4);
        std::string hiddenList;
        if (block && records)
        {
            uint16_t count;
            std::memcpy(&count, rdram + ((block + 6u) & PS2_RAM_MASK), 2);
            parts = count;
            for (uint32_t i = 0; i < count; ++i)
            {
                float opacity;
                std::memcpy(&opacity, rdram + ((records + i * 0x30u + 0x14u) & PS2_RAM_MASK), 4);
                if (rdram[(records + i * 0x30u + 0x18u) & PS2_RAM_MASK])
                {
                    ++hidden;
                    hiddenList += " " + std::to_string(i);
                }
                clear += opacity == 0.0f;
            }
        }
        static uint64_t last = ~0ull;
        const uint64_t key = (uint64_t(result) << 56) ^ (uint64_t(cull) << 48) ^ (flags & 0xFFFFFFFFFFFFull) ^ (uint64_t(layer) << 40) ^
                             (uint64_t(hidden) << 20) ^ (uint64_t(clear) << 30);
        if (key == last)
            return;
        last = key;
        std::fprintf(stderr, "[ffx-cull] actor %08x chr %x result %u cull %02x flags %016llx alpha %g layer %u parts %u hidden %u clear %u [%s] points",
                     actor, chr, result, cull, (unsigned long long)flags, alpha, layer, parts, hidden, clear, hiddenList.c_str());
        for (const uint32_t i : {1u, 4u, 5u, 6u, 7u, 8u})
        {
            float p[4];
            std::memcpy(p, rdram + ((actor + 0x530u + 16u * i) & PS2_RAM_MASK), 16);
            std::fprintf(stderr, " %u:(%.0f,%.0f,%.0f,%g)", i, p[0], p[1], p[2], p[3]);
        }
        std::fprintf(stderr, "\n");
    }

    // PS2X_FFX_HEAP_LOG=1: every 300 frames, the free space of the game's main heap (the
    // block list FUN_0011c358 allocates from: +0 next, +0xc tag in the low 4 bits, 0 =
    // free; first block at *0x5646dc): total and largest free block.
    void ffxLogHeap(const uint8_t *rdram)
    {
        static const bool enabled = std::getenv("PS2X_FFX_HEAP_LOG") != nullptr;
        static uint32_t frames = 0;
        if (!enabled || (frames++ % 300u) != 0u)
            return;
        uint32_t block;
        std::memcpy(&block, rdram + 0x5646DCu, 4);
        uint64_t freeTotal = 0;
        uint32_t largest = 0, blocks = 0;
        while (block && blocks < 200000u)
        {
            uint32_t next, tag;
            std::memcpy(&next, rdram + (block & PS2_RAM_MASK), 4);
            std::memcpy(&tag, rdram + ((block + 0xCu) & PS2_RAM_MASK), 4);
            if (next <= block)
                break;
            if ((tag & 0xFu) == 0u)
            {
                const uint32_t size = next - block - 0x10u;
                freeTotal += size;
                largest = std::max(largest, size);
            }
            block = next;
            ++blocks;
        }
        std::fprintf(stderr, "[ffx-heap] %u blocks, free %llu KB, largest free %u KB\n", blocks,
                     (unsigned long long)(freeTotal / 1024u), largest / 1024u);
        // The VRAM rings FUN_0010ba90 streams actor textures into (blocks of 256 bytes):
        // images at 0x5628c0 (next) / c4 (end) / c8 (start), CLUTs at 0x5628d4 / d8 / dc.
        int32_t ring[8];
        std::memcpy(ring, rdram + 0x5628C0u, sizeof(ring));
        std::fprintf(stderr, "[ffx-vram] image ring %x-%x next %x, clut ring %x-%x next %x\n", ring[2], ring[1], ring[0],
                     *(const int32_t *)(rdram + 0x5628DCu), *(const int32_t *)(rdram + 0x5628D8u), ring[5]);
    }

    // PS2X_FFX_HI_MODELS=tidus,yuna,... or all: the party members' cutscene models (chr
    // 0x65-0x6c, folder 0x1c) in place of their gameplay models (chr 1-8) everywhere. Each
    // cutscene model has the bone remap table for its gameplay chr's motions (one table,
    // covering every gameplay bone: checked for all eight).
    struct FfxHiModel
    {
        const char *name;
        uint32_t gameplayFile, cutsceneFile;
        uint32_t gameplayGroups; // mesh groups of the gameplay model (see ffxSetGroupHidden)
    };
    // In chr id order (gameplay chr 1-8 = folder 0x1c file (id-1)*5).
    constexpr FfxHiModel kFfxHiModels[] = {
        {"tidus", 0x00u, 0x46u, 2u}, {"yuna", 0x05u, 0x4Bu, 3u}, {"auron", 0x0Au, 0x50u, 5u}, {"kimahri", 0x0Fu, 0x55u, 1u},
        {"wakka", 0x14u, 0x5Au, 1u}, {"lulu", 0x19u, 0x5Fu, 4u}, {"rikku", 0x1Eu, 0x64u, 3u}, {"seymour", 0x23u, 0x69u, 4u},
    };

    // Mesh groups (actor +0x1c8: 0x30-byte records, count at model block +6; +0x14 opacity,
    // +0x18 hidden): scripts show and hide them by index (FUN_00110bc8), e.g. gameplay
    // Auron's group 1 or 2 by the pose of his arm (5 groups). A cutscene model is one body
    // group plus two small ones, different indices altogether: the gameplay model's state
    // is kept here and the cutscene model drawn whole, unless every gameplay group is hidden;
    // its opacity is the highest of theirs. Without this, hiding gameplay group 1 hid hi
    // Auron's whole body (Zanarkand bridge cutscene), and indices past the cutscene model's
    // groups wrote past its records.
    struct FfxGroupShadow
    {
        uint32_t records = 0; // the actor's records when this was set up (new model: reset)
        uint8_t hidden[8] = {};
        float opacity[8] = {1, 1, 1, 1, 1, 1, 1, 1};
    };
    std::unordered_map<uint32_t, FfxGroupShadow> g_ffxGroupShadows;
    uint32_t ffxSelfRemapTable(const uint8_t *rdram, uint32_t actor);

    // The shadow of a swapped model's actor, or nullptr for any other actor.
    FfxGroupShadow *ffxGroupShadow(uint8_t *rdram, uint32_t actor, uint32_t &gameplayGroups)
    {
        if (!ffxSelfRemapTable(rdram, actor))
            return nullptr;
        uint16_t chr;
        std::memcpy(&chr, rdram + (actor & PS2_RAM_MASK), 2);
        if (chr < 1u || chr > std::size(kFfxHiModels))
            return nullptr;
        gameplayGroups = kFfxHiModels[chr - 1u].gameplayGroups;
        uint32_t records;
        std::memcpy(&records, rdram + ((actor + 0x1C8u) & PS2_RAM_MASK), 4);
        FfxGroupShadow &shadow = g_ffxGroupShadows[actor];
        if (shadow.records != records)
        {
            shadow = FfxGroupShadow{};
            shadow.records = records;
        }
        return &shadow;
    }

    void ffxApplyGroupShadow(uint8_t *rdram, uint32_t actor, const FfxGroupShadow &shadow, uint32_t gameplayGroups)
    {
        bool hidden = true;
        float opacity = 0.0f;
        for (uint32_t g = 0; g < gameplayGroups && g < 8u; ++g)
        {
            hidden = hidden && shadow.hidden[g];
            opacity = std::max(opacity, shadow.opacity[g]);
        }
        uint32_t block;
        std::memcpy(&block, rdram + ((actor + 0x1CCu) & PS2_RAM_MASK), 4);
        uint16_t count;
        std::memcpy(&count, rdram + ((block + 6u) & PS2_RAM_MASK), 2);
        for (uint32_t g = 0; g < count; ++g)
        {
            rdram[(shadow.records + g * 0x30u + 0x18u) & PS2_RAM_MASK] = hidden ? 1u : 0u;
            std::memcpy(rdram + ((shadow.records + g * 0x30u + 0x14u) & PS2_RAM_MASK), &opacity, 4);
        }
    }

    PS2Runtime::RecompiledFunction g_ffxSetGroupHidden = nullptr, g_ffxGroupHidden = nullptr, g_ffxSetGroupOpacity = nullptr,
                                   g_ffxGroupOpacity = nullptr, g_ffxGroupWord4 = nullptr, g_ffxGroupWord8 = nullptr,
                                   g_ffxDrawGroup = nullptr;

    // FUN_00110bc8(actor, group, hidden) -> previous
    void ffxSetGroupHidden(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        uint32_t groups;
        FfxGroupShadow *shadow = ffxGroupShadow(rdram, GPR_U32(ctx, 4), groups);
        if (!shadow)
            return g_ffxSetGroupHidden(rdram, ctx, runtime);
        const uint32_t g = GPR_U32(ctx, 5);
        const uint32_t previous = g < 8u ? shadow->hidden[g] : 0u;
        if (g < 8u)
            shadow->hidden[g] = uint8_t(GPR_U32(ctx, 6) & 1u);
        ffxApplyGroupShadow(rdram, GPR_U32(ctx, 4), *shadow, groups);
        SET_GPR_U32(ctx, 2, previous);
        ctx->pc = GPR_U32(ctx, 31);
    }

    // FUN_00110be8(actor, group) -> hidden
    void ffxGroupHidden(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        uint32_t groups;
        FfxGroupShadow *shadow = ffxGroupShadow(rdram, GPR_U32(ctx, 4), groups);
        if (!shadow)
            return g_ffxGroupHidden(rdram, ctx, runtime);
        const uint32_t g = GPR_U32(ctx, 5);
        SET_GPR_U32(ctx, 2, g < 8u ? shadow->hidden[g] : 0u);
        ctx->pc = GPR_U32(ctx, 31);
    }

    // FUN_00110c30(opacity $f12, actor, group)
    void ffxSetGroupOpacity(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        uint32_t groups;
        FfxGroupShadow *shadow = ffxGroupShadow(rdram, GPR_U32(ctx, 4), groups);
        if (!shadow)
            return g_ffxSetGroupOpacity(rdram, ctx, runtime);
        const uint32_t g = GPR_U32(ctx, 5);
        if (g < 8u)
            shadow->opacity[g] = ctx->f[12];
        ffxApplyGroupShadow(rdram, GPR_U32(ctx, 4), *shadow, groups);
        ctx->pc = GPR_U32(ctx, 31);
    }

    // FUN_0010c248(actor, group or -1) -> group opacity x actor opacity
    void ffxGroupOpacity(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        uint32_t groups;
        FfxGroupShadow *shadow = ffxGroupShadow(rdram, GPR_U32(ctx, 4), groups);
        const uint32_t g = GPR_U32(ctx, 5);
        if (!shadow || g == 0xFFFFFFFFu)
            return g_ffxGroupOpacity(rdram, ctx, runtime);
        float actorOpacity;
        std::memcpy(&actorOpacity, rdram + ((GPR_U32(ctx, 4) + 0x34Cu) & PS2_RAM_MASK), 4);
        ctx->f[0] = (g < 8u ? shadow->opacity[g] : 1.0f) * actorOpacity;
        ctx->pc = GPR_U32(ctx, 31);
    }

    // Other calls with a group index (a1): the cutscene model's body group, within its records.
    template <PS2Runtime::RecompiledFunction *Original>
    void ffxGroupIndexToBody(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        uint32_t groups;
        if (ffxGroupShadow(rdram, GPR_U32(ctx, 4), groups))
        {
            uint32_t block;
            std::memcpy(&block, rdram + ((GPR_U32(ctx, 4) + 0x1CCu) & PS2_RAM_MASK), 4);
            uint16_t count;
            std::memcpy(&count, rdram + ((block + 6u) & PS2_RAM_MASK), 2);
            if (count)
                SET_GPR_U32(ctx, 5, count - 1u); // the body is the last group (largest: checked for all eight)
        }
        (*Original)(rdram, ctx, runtime);
    }

    void addHiModelSwaps()
    {
        const char *spec = std::getenv("PS2X_FFX_HI_MODELS");
        if (!spec || !*spec || std::string(spec) == "0")
            return;
        std::string list = spec;
        for (char &c : list)
            c = char(std::tolower(static_cast<unsigned char>(c)));
        const bool all = list == "1" || list == "all";
        for (const FfxHiModel &model : kFfxHiModels)
        {
            if (!all && ("," + list + ",").find("," + std::string(model.name) + ",") == std::string::npos)
                continue;
            FfxFileSwap swap{};
            swap.folder = 0x1Cu;
            swap.from = model.gameplayFile;
            swap.to = model.cutsceneFile;
            g_ffxFileSwaps.push_back(swap);
            std::fprintf(stderr, "[ffx-swap] %s: cutscene model (folder 1c file %x for file %x)\n", model.name, swap.to, swap.from);
        }
    }

    bool ffxHiModelsOn()
    {
        const char *spec = std::getenv("PS2X_FFX_HI_MODELS");
        return spec && *spec && std::string(spec) != "0";
    }

    // The game's main heap (FUN_0011bd90(0, 0xa00000, 0x1b00000)): a list of blocks with
    // 16-byte headers (+0 next, +4 previous, +0xc type in the low 4 bits: 0 free, 0xf the
    // end), descriptor at 0x5646c8 (+8 size, +0xc first block, +0x10 end block). The
    // cutscene models need more than retail memory leaves (Yuna's summon on the S.S. Liki
    // with the party's cutscene models: 18 KB free). PS2X_FFX_EXTRA_HEAP=<MB> (default 31
    // with PS2X_FFX_HI_MODELS, else 0) continues the heap above 32MB: its end block becomes
    // a block in use over the scene code area (0x1b00000) and the stack, followed by a
    // free block up to the new end. The allocator takes character models and motions from
    // the top of the heap (FUN_0011d4b8) and everything else from the bottom, so those
    // land up there and the rest stays where it was.
    PS2Runtime::RecompiledFunction g_ffxHeapSetup = nullptr;

    uint32_t ffxExtraHeapMegabytes()
    {
        if (const char *env = std::getenv("PS2X_FFX_EXTRA_HEAP"))
            return uint32_t(std::strtoul(env, nullptr, 10));
        return ffxHiModelsOn() ? 31u : 0u;
    }

    void ffxExtendedHeapSetup(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        g_ffxHeapSetup(rdram, ctx, runtime);
        const uint32_t megabytes = ffxExtraHeapMegabytes();
        if (!megabytes)
            return;
        auto word = [rdram](uint32_t address)
        {
            uint32_t w;
            std::memcpy(&w, rdram + address, 4);
            return w;
        };
        auto put = [rdram](uint32_t address, uint32_t value) { std::memcpy(rdram + address, &value, 4); };
        constexpr uint32_t kHeap = 0x5646C8u, kOldEnd = 0x1AFFFF0u, kBase = 0x2010000u;
        constexpr uint32_t kReservedType = 0x1u; // a type the game does not use
        const uint32_t end = std::min<uint32_t>(kBase + megabytes * 0x100000u, PS2_RAM_SIZE) - 0x10u;
        if (word(kHeap + 0x10u) != kOldEnd || word(kOldEnd) != 0u || (word(kOldEnd + 0xCu) & 0xFu) != 0xFu || end <= kBase)
        {
            std::fprintf(stderr, "[ffx-heap] not extended: unexpected heap layout\n");
            return;
        }
        const uint32_t heap = word(kOldEnd + 0xCu) & 0x18000000u; // heap index bits
        put(kOldEnd + 0x0u, kBase);
        put(kOldEnd + 0x8u, 0u);
        put(kOldEnd + 0xCu, heap | kReservedType);
        put(kBase + 0x0u, end);
        put(kBase + 0x4u, kOldEnd);
        put(kBase + 0x8u, 0u);
        put(kBase + 0xCu, heap);
        put(end + 0x0u, 0u);
        put(end + 0x4u, kBase);
        put(end + 0x8u, 0u);
        put(end + 0xCu, heap | 0xFu);
        put(kHeap + 0x10u, end);
        put(kHeap + 0x08u, end + 0x10u - word(kHeap + 0x0Cu));
        // The per-frame pass over character model data (FUN_00160e80) skips pointers past
        // 32MB (scripts/apply-constant-hooks.py).
        for (const uint32_t address : {0x160EF8u, 0x161018u, 0x161070u})
            ps2SetConstantOverride(address, PS2_RAM_MASK);
        std::fprintf(stderr, "[ffx-heap] main heap extended by %u KB (%08x-%08x)\n", (end - kBase) / 1024u, kBase, end + 0x10u);
    }

    void installFileSwaps(PS2Runtime &runtime)
    {
        if (std::getenv("PS2X_FFX_CULL_LOG"))
        {
            g_ffxVisibilityTest = runtime.lookupFunction(0x0010B558u);
            runtime.replaceFunction(0x0010B558u, &ffxLoggedVisibilityTest);
        }
        if (ffxExtraHeapMegabytes())
        {
            g_ffxHeapSetup = runtime.lookupFunction(0x0011BE48u);
            runtime.replaceFunction(0x0011BE48u, &ffxExtendedHeapSetup);
        }
        addHiModelSwaps();
        const char *spec = std::getenv("PS2X_FFX_MODEL_SWAP");
        for (const char *p = spec; p && *p;)
        {
            char *end = nullptr;
            FfxFileSwap swap{};
            swap.folder = static_cast<uint32_t>(std::strtoul(p, &end, 16));
            if (*end != ':')
                break;
            swap.from = static_cast<uint32_t>(std::strtoul(end + 1, &end, 16));
            if (*end != '=')
                break;
            swap.to = static_cast<uint32_t>(std::strtoul(end + 1, &end, 16));
            g_ffxFileSwaps.push_back(swap);
            std::fprintf(stderr, "[ffx-swap] folder %x file %x reads file %x\n", swap.folder, swap.from, swap.to);
            p = (*end == ',') ? end + 1 : end;
        }
        if (g_ffxFileSwaps.empty())
            return;
        g_ffxSetGroupHidden = runtime.lookupFunction(0x00110BC8u);
        g_ffxGroupHidden = runtime.lookupFunction(0x00110BE8u);
        g_ffxSetGroupOpacity = runtime.lookupFunction(0x00110C30u);
        g_ffxGroupOpacity = runtime.lookupFunction(0x0010C248u);
        g_ffxGroupWord4 = runtime.lookupFunction(0x00110C00u);
        g_ffxGroupWord8 = runtime.lookupFunction(0x00110C18u);
        g_ffxDrawGroup = runtime.lookupFunction(0x0010B8A0u);
        runtime.replaceFunction(0x00110BC8u, &ffxSetGroupHidden);
        runtime.replaceFunction(0x00110BE8u, &ffxGroupHidden);
        runtime.replaceFunction(0x00110C30u, &ffxSetGroupOpacity);
        runtime.replaceFunction(0x0010C248u, &ffxGroupOpacity);
        runtime.replaceFunction(0x00110C00u, &ffxGroupIndexToBody<&g_ffxGroupWord4>);
        runtime.replaceFunction(0x00110C18u, &ffxGroupIndexToBody<&g_ffxGroupWord8>);
        runtime.replaceFunction(0x0010B8A0u, &ffxGroupIndexToBody<&g_ffxDrawGroup>);
        g_ffxFileRead = runtime.lookupFunction(0x00163878u);
        g_ffxFileSize = runtime.lookupFunction(0x00162680u);
        runtime.replaceFunction(0x00163878u, &ffxSwappedFileRead);
        runtime.replaceFunction(0x00162680u, &ffxSwappedFileSize);
        g_ffxModelRelocate = runtime.lookupFunction(0x00100F10u);
        runtime.replaceFunction(0x00100F10u, &ffxSwappedModelRelocate);
        g_ffxModelMoved = runtime.lookupFunction(0x00109238u);
        runtime.replaceFunction(0x00109238u, &ffxSwappedModelMoved);
        g_ffxAnimationUpdate = runtime.lookupFunction(0x00112F78u);
        runtime.replaceFunction(0x00112F78u, &ffxRemappedAnimationUpdate);
        g_ffxTalkingMouth = runtime.lookupFunction(0x00109C08u);
        runtime.replaceFunction(0x00109C08u, &ffxSwappedTalkingMouth);
    }

    // Runs once per game frame (FFX's VBlank wait): keeps the vertical FOV patched
    // while widescreen is on and gives the game its own value back when it goes off.
    // PS2X_FFX_STRUCT_PROBE=<frames>: every <frames> game frames, prints the save RAM place, the
    // party's character records, the first field actors and (in battle) the battle records, all
    // read through the generated layouts in ffx_structs.h (a live check of map/structs).
    void ffxStructProbe(uint8_t *rdram)
    {
        static const int every = [] { const char *v = std::getenv("PS2X_FFX_STRUCT_PROBE"); return v ? std::max(1, std::atoi(v)) : 0; }();
        static uint32_t frame = 0;
        if (!every || (frame++ % static_cast<uint32_t>(every)) != 0u)
            return;
        const ffx::SaveRam *save = ffx::saveRam(rdram);
        std::fprintf(stderr, "[ffx-struct] frame %u event %u map %u entrance %u primers %d\n", frame - 1u, save->event, save->map,
                     save->entrance, static_cast<int>(std::bitset<32>(save->albhed_primers).count()));
        for (int c = 0; c < 7; ++c)
        {
            const ffx::PlyData &p = save->ply[c];
            std::fprintf(stderr, "[ffx-struct]   ply %d hp %u/%u mp %u/%u str %u def %u mag %u mdef %u agi %u luck %u eva %u acc %u od %u/%u\n", c, p.hp,
                         p.max_hp, p.mp, p.max_mp, p.str, p.def, p.mag, p.mdef, p.agi, p.luck, p.eva, p.acc, p.overdrive_charge, p.overdrive_max);
        }
        const uint32_t count = ffx::actorCount(rdram);
        for (uint32_t i = 0, shown = 0; i < count && i < 256u && shown < 4u; ++i)
        {
            const ffx::Actor *a = ffx::actor(rdram, i);
            if (!a || (a->pos[0] == 0.0f && a->pos[1] == 0.0f && a->pos[2] == 0.0f))
                continue;
            ++shown;
            std::fprintf(stderr, "[ffx-struct]   actor %u chr %04x pos (%.1f %.1f %.1f) yaw %.2f speed %.2f motion %u frame %.1f\n", i, static_cast<unsigned>(a->chr_id), a->pos[0],
                         a->pos[1], a->pos[2], a->yaw, a->speed, a->motion_state, a->motion_frame);
        }
        for (uint32_t id = 0; id < 0x1fu; ++id)
        {
            const ffx::BtlChr *b = ffx::btlChr(rdram, id);
            if (!b || b->max_hp == 0u || (id >= 8u && id < 0x14u))
                continue;
            std::fprintf(stderr,
                         "[ffx-struct]   btl %02x hp %u/%u mp %u/%u str %u def %u mag %u mdef %u agi %u luck %u eva %u acc %u ctb %u od %u/%u status %04x/%04x overkill %u\n",
                         id, b->hp, b->max_hp, b->mp, b->max_mp, b->str, b->def, b->mag, b->mdef, b->agi, b->luck, b->eva, b->acc, b->ctb, b->limit_gauge,
                         b->limit_gauge_max, static_cast<unsigned>(b->status_flags), static_cast<unsigned>(b->status_flags2), b->overkill_hp);
        }
    }

    void ffxFrameWait(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        ffxLogHeap(rdram);
        ffxStructProbe(rdram);
        ffxBoostersFrame(rdram);
        // Horizontal FOV of camera slot 0: the camera setups store 0.8 (0.6 with the
        // hooked constant); swapping the stored value makes F8 take effect at once
        // instead of at the next scene.
        {
            constexpr uint32_t kGameXFov = 0x3F4CCCCDu, kWideXFov = 0x3F19999Au;
            uint8_t *xFov = rdram + (kFfxCameraYFov - 4u);
            uint32_t x;
            std::memcpy(&x, xFov, 4);
            const bool wide = g_ffxWide.load(std::memory_order_relaxed);
            if (wide && x == kGameXFov)
                std::memcpy(xFov, &kWideXFov, 4);
            else if (!wide && x == kWideXFov)
                std::memcpy(xFov, &kGameXFov, 4);
        }
        static bool patched = false;
        uint8_t *yFov = rdram + kFfxCameraYFov;
        uint32_t current;
        std::memcpy(&current, yFov, 4);
        if (g_ffxWide.load(std::memory_order_relaxed))
        {
            if (!patched || current != kFfxWideYFov)
                g_ffxGameYFov = current; // the game (re)set it
            std::memcpy(yFov, &kFfxWideYFov, 4);
            patched = true;
        }
        else if (patched)
        {
            if (current == kFfxWideYFov)
                std::memcpy(yFov, &g_ffxGameYFov, 4);
            patched = false;
        }
        g_ffxInnerWait(rdram, ctx, runtime);
    }

    // PS2X_FFX_TRACE_FOV: camera slot setup FUN_001aa508(..., x FOV, y FOV, ..., slot):
    // logs each distinct call (caller, slot, FOV values in $f12-$f15).
    void tracedCameraSetup(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        static uint32_t lastRa = 0;
        static float last[4] = {};
        const float f[4] = {ctx->f[12], ctx->f[13], ctx->f[14], ctx->f[15]};
        const uint32_t ra = GPR_U32(ctx, 31);
        if (ra != lastRa || std::memcmp(f, last, sizeof(f)) != 0)
        {
            std::fprintf(stderr, "[ffx-fov] ra=%06x slot=%d a0=%08x a1=%08x f12=%g f13=%g f14=%g f15=%g\n", ra,
                         static_cast<int32_t>(GPR_U32(ctx, 8)), GPR_U32(ctx, 4), GPR_U32(ctx, 5), f[0], f[1], f[2], f[3]);
            lastRa = ra;
            std::memcpy(last, f, sizeof(f));
        }
        CameraSlotSet_0x1aa508(rdram, ctx, runtime);
    }

    void applyFfxUsa(PS2Runtime &runtime)
    {
        if (std::getenv("PS2X_FFX_TRACE_FOV"))
            runtime.replaceFunction(0x001AA508u, &tracedCameraSetup);
        if (std::getenv("PS2X_FFX_TRACE_SOUND"))
        {
            runtime.replaceFunction(0x00135EC8u, &tracedEvent3dSound);
            runtime.replaceFunction(0x00291AF0u, &tracedSoundVolume);
            runtime.replaceFunction(0x002D4B00u, &tracedSoundParam<0x2d4b00u, Snd_2B_2d4b00_0x2d4b00>);
            runtime.replaceFunction(0x002D4B50u, &tracedSoundParam<0x2d4b50u, Snd_2D_2d4b50_0x2d4b50>);
        }
        installFileSwaps(runtime);
        installCallTraces(runtime);
        installMods(runtime);
        installGameOptions(runtime);
        installSkipNoDraw(runtime);
        installNativeRewrites(runtime);
        installDecomp(runtime);
        installWaitProfile(runtime);
        installFastSkip(runtime);
        installSprintfTrace(runtime);
        if (std::getenv("PS2X_FFX_REPLAY_FRAME"))
        {
            runtime.replaceFunction(0x002D10C8u, &replayFrameStart);
            runtime.replaceFunction(0x00100004u, &replayFrameDone);
        }
        if (std::getenv("PS2X_FFX_FPS"))
        {
            runtime.replaceFunction(0x002D10C8u, &countedWaitVBlanks);
        }
        // Voice lines: IOPSOUND RPC (sid 0x1000, function 0) takes lists of 32-byte
        // commands; 0x34 starts a voice line (word 1 = the clip's disc sector, see
        // scripts/ffx-voice.py), 0x32 stops it.
        {
            ps2_voice_tap::Commands voice;
            voice.sid = 0x1000u;
            voice.function = 0u;
            voice.commandSize = 32u;
            voice.start = 0x34u;
            voice.stop = 0x32u;
            ps2_voice_tap::registerCommands(voice);
        }
        g_ffxLipSync = ffxLoadLipSync();
        if (g_ffxLipSync || std::getenv("PS2X_FFX_VOICE_WHO"))
        {
            g_ffxPlayVoice = runtime.lookupFunction(0x002D4738u);
            runtime.replaceFunction(0x002D4738u, &ffxPlayVoice);
        }
        if (std::getenv("PS2X_FFX_FRAME_VBLANKS"))
        {
            runtime.replaceFunction(0x002D10C8u, &cappedWaitVBlanks);
        }
        if (std::getenv("PS2X_FFX_TRACE_CAMERA"))
        {
            runtime.replaceFunction(0x001AC0D8u, &tracedLookAt);
        }
        if (std::getenv("PS2X_FFX_FACE_CAM"))
        {
            runtime.replaceFunction(0x001AC0D8u, &faceCamLookAt);
        }
        if (std::getenv("PS2X_FFX_TRACE_UPLOADS"))
        {
            runtime.replaceFunction(0x002CC600u, &tracedUploadCall<0x2cc600, op_oef2_texture_load_0x2cc600>);
            runtime.replaceFunction(0x0029FE78u, &tracedUploadCall<0x29fe78, EffOp039_TexFind_0x29fe78>);
            runtime.replaceFunction(0x002CDA18u, &tracedUploadCall<0x2cda18, EffTexturesReloadA_0x2cda18>);
            runtime.replaceFunction(0x002CD6C8u, &tracedUploadCall<0x2cd6c8, EffTexLoadAll_0x2cd6c8>);
            runtime.replaceFunction(0x00265B50u, &tracedUploadCall<0x265b50, MapEffectsInit_0x265b50>);
            runtime.replaceFunction(0x002CD770u, &tracedUploadCall<0x2cd770, EffTexRestore_0x2cd770>);
            runtime.replaceFunction(0x002CDAB8u, &tracedUploadCall<0x2cdab8, EffTexturesReloadB_0x2cdab8>);
            runtime.replaceFunction(0x002CD4E0u, &tracedUploadCall<0x2cd4e0, EffTexReloadAll_0x2cd4e0>);
            runtime.replaceFunction(0x002A0570u, &tracedUploadCall<0x2a0570, EffOp041_ObjGet_0x2a0570>);
        }
        if (std::getenv("PS2X_FFX_TRACE_TRIG"))
        {
            runtime.replaceFunction(0x002E56F0u, &tracedCosf);
            runtime.replaceFunction(0x002E5A68u, &tracedSinf);
        }
        if (std::getenv("PS2X_FFX_TRACE"))
        {
            runtime.replaceFunction(0x0024EF20u, &tracedSoundAck);
            runtime.replaceFunction(0x00175528u, &tracedMatrixUpload);
            runtime.replaceFunction(0x00172CA8u, &tracedCameraUpdate);
        }
        for (const FunctionBinding &binding : kUnsupportedFileCalls)
        {
            runtime.replaceFunction(binding.address, binding.function);
        }

        // libcdvd's sceCdDiskReady (binds CD_SERVER_DISKREADY, 0x8000059A) is not
        // matched by the SDK signature database; route it to the runtime handler.
        ps2_game_overrides::bindAddressHandler(runtime, 0x002DE7A8u, "sceCdDiskReady");
        runtime.replaceFunction(0x002DEDC8u, &ffxCdPause);

        if (std::getenv("PS2X_FFX_TRACE"))
        {
            runtime.replaceFunction(0x002D10C8u, &tracedWaitVBlanks);
        }
        // Widescreen (F8 / PS2X_WIDESCREEN=1) wraps whichever frame wait is installed.
        g_ffxInnerWait = runtime.lookupFunction(0x002D10C8u);
        runtime.replaceFunction(0x002D10C8u, &ffxFrameWait);
        ps2_widescreen::registerGame(&ffxApplyWidescreen);
        ps2_skip::registerGame({&ffxInScene, &ffxPaused, &ffxWaitsForConfirm, &ffxSkipBegin, &ffxSkipDuring, &ffxSkipEnd, 0x4000u,
                                ffxSkipTicksPerFrame(), &ffxSceneProgress},
                               runtime.memory().getRDRAM());
        if (ps2_disc::installed())
            return; // installed game data (disc.map) instead of a disc image
        PS2Runtime::IoPaths paths = PS2Runtime::getIoPaths();
        paths.cdImage = locateDiscImage(paths.elfDirectory);
        if (paths.cdImage.empty())
        {
            std::cerr << "[ffx] no disc image found; set PS2X_CD_IMAGE to the FFX ISO" << std::endl;
            return;
        }
        PS2Runtime::setIoPaths(paths);
        std::cout << "[ffx] using disc image " << paths.cdImage.string() << std::endl;
    }
}

PS2_REGISTER_GAME_OVERRIDE("Final Fantasy X (USA)", "SLUS_203.12", kFfxUsaEntry, kFfxUsaCrc32, applyFfxUsa);
