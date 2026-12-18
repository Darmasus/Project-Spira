// pgsfeed: drives ps2x_pgs.dll with a recorded GS stream (PS2X_GS_RECORD) the
// way the runtime does (records per VSync), optionally with frame interpolation,
// and reads back every published frame in order: counts them, times the run and
// writes the frames of a VSync range as PNGs. Tests the bridge without the game.
//
// Usage: pgsfeed <stream> <output dir> <interp 0|1> [first vsync] [vsync count] [max vsyncs]
#include "pgs_bridge_api.h"

#define STB_IMAGE_WRITE_IMPLEMENTATION
#include "stb_image_write.h"

#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

namespace
{
std::vector<uint8_t> g_records;

void append(uint32_t type, uint32_t value, const void *payload, uint32_t bytes)
{
    PgsRecordHeader header{type, value, bytes, 0u};
    const size_t padded = (size_t(bytes) + 15u) & ~size_t(15u);
    const size_t at = g_records.size();
    g_records.resize(at + sizeof(header) + padded, 0u);
    std::memcpy(g_records.data() + at, &header, sizeof(header));
    if (bytes)
        std::memcpy(g_records.data() + at + sizeof(header), payload, bytes);
}
}

int main(int argc, char **argv)
{
    if (argc < 4)
    {
        std::fprintf(stderr, "usage: pgsfeed <stream> <output dir> <interp 0|1> [first vsync] [vsync count] [max vsyncs]\n");
        return 1;
    }
    const std::string outDir = argv[2];
    const bool interp = std::atoi(argv[3]) != 0;
    const uint32_t first = argc > 4 ? uint32_t(std::atoi(argv[4])) : 0u;
    const uint32_t count = argc > 5 ? uint32_t(std::atoi(argv[5])) : 0u;
    const uint32_t maxVsyncs = argc > 6 ? uint32_t(std::atoi(argv[6])) : 0u;
    const uint32_t ssaa = argc > 7 ? uint32_t(std::atoi(argv[7])) : 1u; // 4 = HD (with high-res scanout)

    HMODULE dll = LoadLibraryA("ps2x_pgs.dll");
    if (!dll)
        return 2;
    auto create = reinterpret_cast<PgsCreateFn>(GetProcAddress(dll, "pgsCreate"));
    auto destroy = reinterpret_cast<PgsDestroyFn>(GetProcAddress(dll, "pgsDestroy"));
    auto submit = reinterpret_cast<PgsSubmitFn>(GetProcAddress(dll, "pgsSubmit"));
    auto lockAfter = reinterpret_cast<PgsLockFrameAfterFn>(GetProcAddress(dll, "pgsLockFrameAfter"));
    auto unlock = reinterpret_cast<PgsUnlockFrameFn>(GetProcAddress(dll, "pgsUnlockFrame"));
    if (!create || !submit || !lockAfter || !unlock)
        return 3;
    PgsBridgeConfig config{};
    config.apiVersion = PGS_BRIDGE_API_VERSION;
    config.superSampling = ssaa;
    config.highResScanout = ssaa >= 4 ? 1u : 0u;
    config.maxQueuedFrames = 2;
    PgsBridge *bridge = create(&config);
    if (!bridge)
        return 4;
    if (interp)
        append(PGS_RECORD_INTERP, 1u, nullptr, 0u);

    std::FILE *file = std::fopen(argv[1], "rb");
    if (!file)
        return 5;
    std::vector<uint8_t> data, priv(8192);
    uint32_t vsyncs = 0;
    uint64_t shown = 0, frames = 0;
    std::vector<uint32_t> framesPerVsync;
    const auto start = std::chrono::steady_clock::now();

    auto drain = [&](uint32_t vsync)
    {
        for (;;)
        {
            uint32_t w = 0, h = 0;
            uint64_t serial = 0, newest = 0;
            const uint8_t *pixels = lockAfter(bridge, shown, 1u, &w, &h, &serial, &newest);
            if (serial <= shown)
            {
                unlock(bridge);
                return;
            }
            if (serial > shown + 1)
                std::printf("vsync %u: skipped %llu frame(s)\n", vsync, (unsigned long long)(serial - shown - 1));
            shown = serial;
            ++frames;
            if (pixels && count && vsync >= first && vsync < first + count + 4)
            {
                char name[512];
                std::snprintf(name, sizeof(name), "%s/out_%06llu_v%05u.png", outDir.c_str(),
                              (unsigned long long)serial, vsync);
                stbi_write_png(name, int(w), int(h), 4, pixels, int(w) * 4);
            }
            unlock(bridge);
        }
    };

    for (;;)
    {
        const int type = std::fgetc(file);
        if (type == EOF)
            break;
        if (type == 0)
        {
            const int path = std::fgetc(file);
            uint32_t size = 0;
            if (std::fread(&size, 4, 1, file) != 1)
                break;
            data.resize(size);
            if (std::fread(data.data(), 1, size, file) != size)
                break;
            append(PGS_RECORD_TRANSFER, uint32_t(path), data.data(), size);
        }
        else if (type == 3)
        {
            if (std::fread(priv.data(), 1, priv.size(), file) != priv.size())
                break;
            append(PGS_RECORD_PRIV_REGS, 0u, priv.data(), uint32_t(priv.size()));
        }
        else if (type == 1)
        {
            const uint32_t field = uint32_t(std::fgetc(file));
            append(PGS_RECORD_VSYNC, field & 1u, nullptr, 0u);
            submit(bridge, g_records.data(), g_records.size());
            g_records.clear();
            const uint64_t before = frames;
            drain(vsyncs);
            framesPerVsync.push_back(uint32_t(frames - before));
            ++vsyncs;
            if (maxVsyncs && vsyncs >= maxVsyncs)
                break;
        }
        else
            break;
    }
    // Flush the last frames out with a few empty VSyncs.
    for (int i = 0; i < 4; ++i)
    {
        append(PGS_RECORD_VSYNC, 0u, nullptr, 0u);
        submit(bridge, g_records.data(), g_records.size());
        g_records.clear();
        Sleep(50);
        drain(vsyncs);
    }
    const double seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
    std::printf("%u vsyncs, %llu frames published (%.2f per vsync), %.1f s (%.0f vsyncs/s)\n", vsyncs,
                (unsigned long long)frames, double(frames) / vsyncs, seconds, vsyncs / seconds);
    destroy(bridge);
    return 0;
}
