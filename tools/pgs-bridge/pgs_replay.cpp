// pgs_replay <stream> [vsyncs]: plays a GS stream recorded with PGS_STREAM_RECORD through
// ps2x_pgs.dll (loaded from this program's folder) without the game, VSync by VSync as the
// bridge takes them. Settings come from the environment as in the game: PS2X_GS_SSAA,
// PS2X_GS_HIRES, and the bridge's own (PGS_DUMP_SCANOUTS=<dir>,0,<count> saves the frames).
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include "pgs_bridge_api.h"

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

int main(int argc, char **argv)
{
    if (argc < 2)
    {
        std::fprintf(stderr, "usage: pgs_replay <stream> [vsyncs]\n");
        return 2;
    }
    char exe[MAX_PATH];
    GetModuleFileNameA(nullptr, exe, MAX_PATH);
    std::string dir(exe);
    dir.resize(dir.find_last_of("\\/") + 1);
    HMODULE dll = LoadLibraryA((dir + "ps2x_pgs.dll").c_str());
    if (!dll)
    {
        std::fprintf(stderr, "cannot load %sps2x_pgs.dll\n", dir.c_str());
        return 1;
    }
    auto create = reinterpret_cast<PgsCreateFn>(GetProcAddress(dll, "pgsCreate"));
    auto destroy = reinterpret_cast<PgsDestroyFn>(GetProcAddress(dll, "pgsDestroy"));
    auto submit = reinterpret_cast<PgsSubmitFn>(GetProcAddress(dll, "pgsSubmit"));
    auto readVram = reinterpret_cast<PgsReadVramFn>(GetProcAddress(dll, "pgsReadVram"));
    if (!create || !destroy || !submit || !readVram)
        return 1;

    PgsBridgeConfig config = {};
    config.apiVersion = PGS_BRIDGE_API_VERSION;
    const char *ss = std::getenv("PS2X_GS_SSAA");
    config.superSampling = ss ? uint32_t(std::atoi(ss)) : 1u;
    const char *hires = std::getenv("PS2X_GS_HIRES");
    config.highResScanout = hires && hires[0] == '1';
    config.maxQueuedFrames = 2;
    PgsBridge *bridge = create(&config);
    if (!bridge)
    {
        std::fprintf(stderr, "pgsCreate failed\n");
        return 1;
    }

    std::FILE *f = std::fopen(argv[1], "rb");
    if (!f)
    {
        std::fprintf(stderr, "cannot open %s\n", argv[1]);
        destroy(bridge);
        return 1;
    }
    const uint32_t limit = argc > 2 ? uint32_t(std::strtoul(argv[2], nullptr, 10)) : ~0u;
    // PGS_REPLAY_INTERP=1: frame interpolation on from the first VSync (a stream recorded mid-game
    // lacks the record that turned it on, though it carries the in-between frames).
    bool interpOn = std::getenv("PGS_REPLAY_INTERP") == nullptr;
    const auto start = std::chrono::steady_clock::now();
    std::vector<uint8_t> block;
    uint32_t vsyncs = 0;
    for (;;)
    {
        PgsRecordHeader header;
        if (std::fread(&header, sizeof(header), 1, f) != 1)
            break;
        if (!interpOn && header.type == PGS_RECORD_VSYNC)
        {
            const PgsRecordHeader on = {PGS_RECORD_INTERP, 1u, 0u, 0u};
            const size_t at = block.size();
            block.resize(at + sizeof(on));
            std::memcpy(block.data() + at, &on, sizeof(on));
            interpOn = true;
        }
        const size_t padded = (size_t(header.bytes) + 15u) & ~size_t(15u);
        const size_t at = block.size();
        block.resize(at + sizeof(header) + padded);
        std::memcpy(block.data() + at, &header, sizeof(header));
        if (padded && std::fread(block.data() + at + sizeof(header), 1, padded, f) != padded)
            break;
        if (header.type == PGS_RECORD_VSYNC)
        {
            submit(bridge, block.data(), block.size());
            block.clear();
            if (++vsyncs >= limit)
                break;
        }
    }
    if (!block.empty())
        submit(bridge, block.data(), block.size());
    std::fclose(f);
    uint8_t probe[16];
    readVram(bridge, probe, 0, sizeof(probe)); // waits for the last record
    // PGS_REPLAY_VRAM_OUT=<file>: GS memory (4 MiB) as the replay left it.
    if (const char *out = std::getenv("PGS_REPLAY_VRAM_OUT"))
    {
        std::vector<uint8_t> vram(4u << 20);
        readVram(bridge, vram.data(), 0, uint32_t(vram.size()));
        if (std::FILE *v = std::fopen(out, "wb"))
        {
            std::fwrite(vram.data(), 1, vram.size(), v);
            std::fclose(v);
        }
    }
    const double secs = std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
    std::fprintf(stderr, "[replay] %u VSyncs in %.2f s (%.1f per second)\n", vsyncs, secs, vsyncs / secs);
    destroy(bridge);
    return 0;
}
