// ps2x_pgs.dll: runs paraLLEl-GS for the PS2Recomp runtime (see
// ps2xRuntime/include/runtime/gs/pgs_bridge_api.h). One worker thread owns the
// Vulkan device and the GS; the runtime queues GS records and picks up the
// scanned-out frames.
#include "pgs_bridge_api.h"

#include "gs_interface.hpp"
#include "gs_frame_interp.hpp"
#include "postfx.hpp"
#include "critters.hpp"
#include "fire.hpp"
#include "context.hpp"
#include "device.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <string>
#include <atomic>
#include <condition_variable>
#include <cstdio>
#include <cstring>
#include <unordered_set>
#include <deque>
#include <map>
#include <memory>
#include <mutex>
#include <thread>
#include <vector>

using namespace ParallelGS;
using namespace Vulkan;

namespace
{
// PGS_INTERP_NO_CLUT_COPY=1 (tests): in-between frames reload every palette from the VRAM
// snapshot instead of starting with the real renderer's CLUT buffer.
bool clutCopyDisabled()
{
    static const bool disabled = std::getenv("PGS_INTERP_NO_CLUT_COPY") != nullptr;
    return disabled;
}

// PGS_INTERP_NO_REPLAY=1 (tests): in-between frames without the real packets that followed
// the frame's flip (see drawMid).
bool replayDisabled()
{
    static const bool disabled = std::getenv("PGS_INTERP_NO_REPLAY") != nullptr;
    return disabled;
}

// The 8 KB pages a displayed framebuffer can cover: DISPFB (FBP, FBW, DBY) with DISPLAY's DH,
// taken as 32-bit pixels (the most a format needs).
struct PageRange
{
    uint32_t begin = 0, end = 0;
};

PageRange shownPages(uint64_t dispfb, uint64_t display)
{
    const uint32_t fbp = uint32_t(dispfb & 0x1FFu);
    const uint32_t fbw = std::max(uint32_t((dispfb >> 9) & 0x3Fu), 1u);
    const uint32_t dby = uint32_t((dispfb >> 43) & 0x7FFu);
    const uint32_t dh = uint32_t((display >> 44) & 0x7FFu);
    const uint64_t bytes = uint64_t(fbw) * 64u * (dby + dh + 1u) * 4u;
    return {fbp, fbp + uint32_t((bytes + 8191u) / 8192u)};
}

// How many of the transfers replayed after an in-between frame (see drawMid) matter for the
// frame shown: up to and including the last one that draws, or moves image data, into the
// displayed framebuffers (<shown>), from the GS state at the flip (<regs>, <paths>), parsed the
// way GSInterface::gif_transfer does. The rest only begin the next frame in the other buffer.
size_t replayNeeded(const std::vector<gs_interp::Transfer> &transfers, const RegisterState &regs,
                    const GIFPath (&paths)[4], const PageRange (&shown)[2])
{
    auto overlaps = [&](uint32_t begin, uint32_t end)
    {
        for (const PageRange &r : shown)
            if (begin < r.end && r.begin < end)
                return true;
        return false;
    };
    auto pagesFor = [](uint32_t width64, uint32_t rows)
    {
        const uint64_t bytes = uint64_t(std::max(width64, 1u)) * 64u * rows * 4u;
        return uint32_t((bytes + 8191u) / 8192u);
    };
    uint32_t fbp[2], fbw[2], scay1[2];
    for (uint32_t c = 0; c < 2u; ++c)
    {
        fbp[c] = regs.ctx[c].frame.desc.FBP;
        fbw[c] = regs.ctx[c].frame.desc.FBW;
        scay1[c] = regs.ctx[c].scissor.desc.SCAY1;
    }
    uint32_t ctxt = regs.prim.desc.CTXT, ac = regs.prmodecont.desc.AC;
    uint32_t dbp = regs.bitbltbuf.desc.DBP, dbw = regs.bitbltbuf.desc.DBW;
    uint32_t dsay = regs.trxpos.desc.DSAY, rrh = regs.trxreg.desc.RRH;
    bool uploadShown = false; // a host-to-GS image transfer into a shown framebuffer is open
    // A vertex kick draws with the context PRIM (AC=1) or PRMODE (AC=0) names.
    auto draws = [&]
    {
        const uint32_t c = ctxt & 1u;
        return overlaps(fbp[c], fbp[c] + pagesFor(fbw[c], scay1[c] + 1u));
    };
    auto write = [&](uint32_t addr, uint64_t v) -> bool
    {
        switch (addr)
        {
        case 0x00: // PRIM
            if (ac)
                ctxt = uint32_t(v >> 9) & 1u;
            return false;
        case 0x04: // XYZF2
        case 0x05: // XYZ2
            return draws();
        case 0x1A: // PRMODECONT
            ac = uint32_t(v) & 1u;
            return false;
        case 0x1B: // PRMODE
            if (!ac)
                ctxt = uint32_t(v >> 9) & 1u;
            return false;
        case 0x40: // SCISSOR_1/2
        case 0x41:
            scay1[addr - 0x40u] = uint32_t(v >> 48) & 0x7FFu;
            return false;
        case 0x4C: // FRAME_1/2
        case 0x4D:
            fbp[addr - 0x4Cu] = uint32_t(v) & 0x1FFu;
            fbw[addr - 0x4Cu] = uint32_t(v >> 16) & 0x3Fu;
            return false;
        case 0x50: // BITBLTBUF
            dbp = uint32_t(v >> 32) & 0x3FFFu;
            dbw = uint32_t(v >> 48) & 0x3Fu;
            return false;
        case 0x51: // TRXPOS
            dsay = uint32_t(v >> 48) & 0x7FFu;
            return false;
        case 0x52: // TRXREG
            rrh = uint32_t(v >> 32) & 0xFFFu;
            return false;
        case 0x53: // TRXDIR: a transfer starts (0 host to GS, 2 within the GS, 3 none)
        {
            const uint32_t dir = uint32_t(v) & 3u;
            const uint32_t page = dbp / 32u;
            const bool into = dir != 3u && dir != 1u && overlaps(page, page + pagesFor(dbw, dsay + rrh + 1u) + 1u);
            uploadShown = dir == 0u && into;
            return into;
        }
        default:
            return false;
        }
    };

    struct Scan
    {
        uint64_t lo = 0, hi = 0; // the GIF tag
        uint32_t loop = 0, reg = 0;
    } scan[4];
    static_assert(sizeof(GIFTagBits) == 16, "GIF tag layout");
    for (uint32_t p = 0; p < 4u; ++p)
    {
        std::memcpy(&scan[p].lo, &paths[p].tag, 8);
        std::memcpy(&scan[p].hi, reinterpret_cast<const uint8_t *>(&paths[p].tag) + 8, 8);
        scan[p].loop = paths[p].loop;
        scan[p].reg = paths[p].reg;
    }

    size_t needed = 0;
    for (size_t t = 0; t < transfers.size(); ++t)
    {
        const gs_interp::Transfer &transfer = transfers[t];
        if (transfer.path >= 4u)
            continue;
        Scan &ps = scan[transfer.path];
        const uint8_t *data = transfer.data.data();
        const size_t qwords = transfer.data.size() / 16u;
        bool touched = false;
        for (size_t i = 0; i < qwords;)
        {
            const uint32_t nloop = uint32_t(ps.lo & 0x7FFFu);
            if (ps.loop == nloop)
            {
                std::memcpy(&ps.lo, data + i * 16u, 8);
                std::memcpy(&ps.hi, data + i * 16u + 8u, 8);
                ps.loop = 0;
                ps.reg = 0;
                ++i;
                const uint32_t flg = uint32_t(ps.lo >> 58) & 3u;
                if (flg == 0u && ((ps.lo >> 46) & 1u) && (ps.lo & 0x7FFFu))
                    touched |= write(0x00, (ps.lo >> 47) & 0x7FFu);
                continue;
            }
            const uint32_t flg = uint32_t(ps.lo >> 58) & 3u;
            const uint32_t nreg = uint32_t(ps.lo >> 60) ? uint32_t(ps.lo >> 60) : 16u;
            if (flg == 0u) // PACKED
            {
                const uint32_t desc = uint32_t(ps.hi >> (4u * ps.reg)) & 15u;
                uint64_t lo, hi;
                std::memcpy(&lo, data + i * 16u, 8);
                std::memcpy(&hi, data + i * 16u + 8u, 8);
                if (desc == 0x0u)
                    touched |= write(0x00, lo & 0x7FFu);
                else if (desc == 0x4u || desc == 0x5u)
                    touched |= !((hi >> 47) & 1u) && draws(); // ADC set: no kick
                else if (desc == 0xEu)
                    touched |= write(uint32_t(hi & 0xFFu), lo);
                ++i;
                if (++ps.reg == nreg)
                {
                    ++ps.loop;
                    ps.reg = 0;
                }
            }
            else if (flg == 1u) // REGLIST: two registers per 128 bits
            {
                for (uint32_t j = 0; j < 2u; ++j)
                {
                    const uint32_t desc = uint32_t(ps.hi >> (4u * ps.reg)) & 15u;
                    uint64_t v;
                    std::memcpy(&v, data + i * 16u + j * 8u, 8);
                    if (desc <= 0xDu)
                        touched |= write(desc, v);
                    if (++ps.reg == nreg)
                    {
                        ++ps.loop;
                        ps.reg = 0;
                        if (ps.loop == nloop)
                            break;
                    }
                }
                ++i;
            }
            else // IMAGE
            {
                const size_t n = std::min<size_t>(qwords - i, nloop - ps.loop);
                touched |= uploadShown && n > 0;
                i += n;
                ps.loop += uint32_t(n);
            }
        }
        if (touched)
            needed = t + 1u;
    }
    return needed;
}

struct VramRead
{
    void *dst = nullptr;
    size_t offset = 0;
    size_t bytes = 0;
    bool done = false;
    bool ok = false;
};

struct Block
{
    std::vector<uint8_t> records;
    uint32_t vsyncs = 0;
    VramRead *read = nullptr;
};

// The scanout of frame N is copied to a host buffer and published at frame
// N + 1, so the GPU work of a frame overlaps the parsing of the next.
struct Readback
{
    BufferHandle buffer;
    Fence fence;
    uint32_t width = 0;
    uint32_t height = 0;
    bool pending = false;
    bool blank = false;
    bool interpolated = false; // an in-between frame
    double stamp = 0.0;        // when it is due on screen: VSyncs (fields) since the bridge started
};

bool isWhole(size_t offset, size_t bytes, size_t total)
{
    return offset <= total && bytes <= total - offset;
}
}

struct PgsBridge
{
    PgsBridgeConfig config{};

    std::thread worker;
    std::mutex mutex;
    std::condition_variable workCv;
    std::condition_variable doneCv;
    std::deque<Block> queue;
    // Record buffers of executed blocks, reused by pgsSubmit: a frame's records are
    // several MB, and a fresh allocation for each would page-fault on every copy.
    std::vector<std::vector<uint8_t>> spareRecords;
    uint32_t queuedVsyncs = 0;
    bool quit = false;
    int initState = 0; // 0 pending, 1 ok, -1 failed

    std::mutex frameMutex;
    // The last kFrameRing scanouts, slot = serial % kFrameRing, so the window can show
    // them in order at an even pace even when VSyncs arrive in bursts (120 fps: three
    // in-between frames and a real one arrive together).
    static constexpr uint64_t kFrameRing = 8;
    struct Frame
    {
        std::vector<uint8_t> pixels; // empty: display off
        uint32_t width = 0;
        uint32_t height = 0;
        bool interpolated = false;
        double stamp = 0.0; // when it is due (Readback::stamp)
    };
    std::array<Frame, kFrameRing> frames;
    std::vector<uint8_t> nextFrame; // worker side: filled outside the lock, then swapped in
    uint64_t frameSerial = 0;       // serial of the newest scanout (0: none yet)

    const Frame &frameAt(uint64_t serial) const
    {
        return frames[serial % kFrameRing];
    }

    // Worker-thread state.
    Context *context = nullptr;
    Device *device = nullptr;
    GSInterface *gs = nullptr;
    // Replacement textures (PS2X_TEX_REPLACE / PS2X_TEX_DUMP), shared by both interfaces.
    std::unique_ptr<TextureReplacer> textures;
    // Lighting pass (PGS_RECORD_POSTFX): depth captured at display swaps (by framebuffer, the
    // game double-buffers) and after each in-between frame.
    PostFx post;
    PostFx::Frame postFrames[2], postMid;
    uint64_t lastFlipDispfb = ~0ull;
    uint64_t lastSceneDispfb = ~0ull;
    std::vector<uint8_t> flipExtra; // EE RAM words sent with the last display swap
    uint32_t postNextSlot = 0;
    // Critters (PS2X_CRITTERS): on while a map's trigger texture was drawn lately; the camera and
    // time of each captured frame (postFrames), so in-between frames get the halfway ones.
    Critters critters;
    bool critterOn = false;
    Critters::Camera postCamera[2];
    double postTime[2] = {};
    // How much of each captured frame a fade over it let through (1 = no fade): the fire dims with it.
    float postTint[2] = {1.0f, 1.0f};
    std::vector<Critters::Sprite> sprites;
    // Fire (PS2X_FIRE): the game's flame sprites, hidden in both renderers, become flames drawn
    // by the lighting pass.
    Fire fire;
    PostFx::Flames flames;
    const std::chrono::steady_clock::time_point started = std::chrono::steady_clock::now();
    std::chrono::steady_clock::time_point texturesStatsAt = std::chrono::steady_clock::now();
    std::chrono::steady_clock::time_point reloadCheckedAt{};
    std::filesystem::file_time_type reloadStamp{};
    // Scanouts being copied to the host, published at the next VSync in order.
    std::array<Readback, 10> readbacks;
    // VSyncs handled so far: the clock scanouts are stamped with (Readback::stamp).
    uint64_t vsyncCount = 0;
    uint32_t readbackNext = 0;
    std::deque<uint32_t> readbacksPending;
    // Publishing (waiting for a scanout's copy, then handing its pixels to the window: some 8 MB
    // each at 3x, four per game frame with three in-between frames) runs on its own thread, in
    // the order the scanouts were made. PGS_PUBLISH_INLINE=1: on the worker, as before.
    std::thread publisher;
    std::mutex publishMutex;
    std::condition_variable publishCv;   // work queued, or quit
    std::condition_variable publishedCv; // a readback published (Readback::pending cleared)
    std::deque<uint32_t> publishQueue;
    bool publishQuit = false;
    static bool publishInline()
    {
        static const bool on = std::getenv("PGS_PUBLISH_INLINE") != nullptr;
        return on;
    }

    // Frame interpolation (PGS_RECORD_INTERP): the packets drawn between display flips
    // are kept, and at each flip the frame halfway between the last two shown frames is
    // drawn on a second GS and shown in place of the previous frame's repeat.
    // A game draws its next frame into the back buffer right after flipping, so the
    // packets gathered up to the flip that shows frame k are frame k+1's. Frame k's are
    // the interval before ("previous"), k-1's the one before that ("older"), and the GS
    // memory frame k was drawn onto is the snapshot from two flips ago.
    struct Interp
    {
        bool enabled = false;
        GSInterface *gs = nullptr;
        gs_interp::Frame older, previous, current;
        uint32_t frames = 0; // complete intervals kept: older and previous are valid at 2
        uint64_t flips = 0;  // display flips so far (the in-between renderer's animation frames)
        uint64_t lastDisplay = ~0ull;
        uint32_t vsyncsSinceFlip = 0;
        uint32_t previousShownFor = 0; // VSyncs the frame before the current one stayed up
        std::vector<uint8_t> vramAtFlip, vramAtPreviousFlip;
        RegisterState regsAtFlip{}, regsAtPreviousFlip{};
        // GIF path states at the flips (a GIF packet may straddle one: the in-between
        // frame's packets start where the real stream was then).
        GIFPath pathsAtFlip[4] = {}, pathsAtPreviousFlip[4] = {};
        bool transferOpenAtFlip = false, transferOpenAtPreviousFlip = false;
        // The CLUT buffer (palettes loaded by earlier frames) at the flips.
        std::vector<uint8_t> clutAtFlip, clutAtPreviousFlip;
        // The texture shadow (replacement textures are identified from it) at the flips.
        GSInterface::TextureShadow shadowAtFlip, shadowAtPreviousFlip;
        uint32_t pathResyncs = 0;
        uint32_t snapshots = 0; // valid snapshots (vramAtFlip, then both)
        size_t currentBytes = 0;
        std::vector<uint8_t> priv; // last privileged register image
        // In-between frames made by the runtime from the game's own geometry
        // (PGS_RECORD_MID_*), which replace the packet matching once one arrives. One
        // committed just before a flip is the in-between frame of "older" and
        // "previous", drawn at that flip.
        // 120 fps: three, a quarter, half and three quarters of the way, committed in that order
        // (fraction: how far from the older frame to the newer one).
        bool runtimeMids = false;
        std::vector<gs_interp::Transfer> midIncoming; // being received
        struct Mid
        {
            std::vector<gs_interp::Transfer> transfers;
            float fraction = 0.5f;
            bool valid = false;
        };
        std::vector<Mid> midsCommitted;
        uint64_t flipVsync = 0; // vsyncCount at the last flip (the frame shown since is stamped with it)
    } interp;
    static constexpr size_t kVramBytes = 4u * 1024u * 1024u;

    // Compiled pipelines persist across runs in %LOCALAPPDATA%\PS2Recomp, so effects
    // do not stall on their first appearance. Saved whenever it grew, at most every
    // two minutes (the runtime exits without shutting the renderer down), on a thread of
    // its own: the cache is over a gigabyte, and writing it stalled the picture for seconds.
    std::string pipelineCachePath;
    std::atomic<size_t> pipelineCacheSaved{0};
    std::chrono::steady_clock::time_point pipelineCacheCheck = std::chrono::steady_clock::now();
    std::thread pipelineCacheSaver;
    std::atomic<bool> pipelineCacheSaving{false};

    void loadPipelineCache()
    {
        const char *base = std::getenv("LOCALAPPDATA");
        if (!base || !*base)
            return;
        std::error_code ec;
        const std::filesystem::path dir = std::filesystem::path(base) / "PS2Recomp";
        std::filesystem::create_directories(dir, ec);
        pipelineCachePath = (dir / "pgs_pipeline_cache.bin").string();
        std::vector<uint8_t> data;
        if (std::FILE *f = std::fopen(pipelineCachePath.c_str(), "rb"))
        {
            std::fseek(f, 0, SEEK_END);
            const long size = std::ftell(f);
            std::fseek(f, 0, SEEK_SET);
            if (size > 0)
            {
                data.resize(static_cast<size_t>(size));
                if (std::fread(data.data(), 1, data.size(), f) != data.size())
                    data.clear();
            }
            std::fclose(f);
        }
        device->init_pipeline_cache(data.empty() ? nullptr : data.data(), data.size());
        pipelineCacheSaved = data.size();
        std::fprintf(stderr, "[pgs] pipeline cache %s (%zu bytes)\n", pipelineCachePath.c_str(), data.size());
    }

    void savePipelineCache(bool force)
    {
        if (pipelineCachePath.empty() || !device)
            return;
        const auto now = std::chrono::steady_clock::now();
        if (!force && (now - pipelineCacheCheck < std::chrono::minutes(2) || pipelineCacheSaving))
            return;
        pipelineCacheCheck = now;
        if (pipelineCacheSaver.joinable())
            pipelineCacheSaver.join();
        const size_t size = device->get_pipeline_cache_size();
        if (size == 0 || size <= pipelineCacheSaved)
            return;
        // vkGetPipelineCacheData may run while pipelines are compiled into the cache.
        auto save = [this, size] {
            std::vector<uint8_t> data(size);
            if (device->get_pipeline_cache_data(data.data(), data.size()))
            {
                const std::string temp = pipelineCachePath + ".tmp";
                if (std::FILE *f = std::fopen(temp.c_str(), "wb"))
                {
                    const bool ok = std::fwrite(data.data(), 1, data.size(), f) == data.size();
                    std::fclose(f);
                    std::error_code ec;
                    if (ok)
                        std::filesystem::rename(temp, pipelineCachePath, ec);
                    if (ok && !ec)
                        pipelineCacheSaved = size;
                }
            }
            pipelineCacheSaving = false;
        };
        pipelineCacheSaving = true;
        if (force)
            save();
        else
            pipelineCacheSaver = std::thread(save);
    }

    bool init()
    {
        if (!Context::init_loader(nullptr))
            return false;
        context = new Context;
        context->set_num_thread_indices(1);
        if (!context->init_instance_and_device(nullptr, 0, nullptr, 0,
                                               CONTEXT_CREATION_ENABLE_PUSH_DESCRIPTOR_BIT |
                                                   CONTEXT_CREATION_ENABLE_DESCRIPTOR_HEAP_BIT |
                                                   CONTEXT_CREATION_ENABLE_DESCRIPTOR_BUFFER_BIT))
            return false;
        device = new Device;
        device->set_context(*context);
        device->init_frame_contexts(4);
        loadPipelineCache();
        std::fprintf(stderr, "[pgs] device: %s, super-sampling x%u%s\n", device->get_gpu_properties().deviceName,
                     config.superSampling, config.highResScanout ? ", high-resolution scanout" : "");

        GSOptions opts = {};
        opts.dynamic_super_sampling = true; // PGS_RECORD_QUALITY switches it while running
        switch (config.superSampling)
        {
        case 2: opts.super_sampling = SuperSampling::X2; break;
        case 4: opts.super_sampling = SuperSampling::X4; break;
        case 8: opts.super_sampling = SuperSampling::X8; break;
        case 16: opts.super_sampling = SuperSampling::X16; break;
        default: opts.super_sampling = SuperSampling::X1; break;
        }
        if (nativeMode())
            opts.super_sampling = SuperSampling::X1;
        gs = new GSInterface;
        if (!gs->init(device, opts))
            return false;
        if (nativeMode())
        {
            applySuperSampling(*gs);
            std::fprintf(stderr, "[pgs] native rasterizer, %ux the PS2 resolution\n", nativeScaleFor(config.superSampling));
        }
        initTextures();
        if (!post.init(device))
            std::fprintf(stderr, "[pgs] lighting pass unavailable\n");
        return true;
    }

    void initTextures()
    {
        const char *replaceDir = std::getenv("PS2X_TEX_REPLACE");
        const char *dumpDir = std::getenv("PS2X_TEX_DUMP");
        const bool replace = replaceDir && *replaceDir;
        const bool dump = dumpDir && *dumpDir;
        if (!replace && !dump)
            return;
        textures = std::make_unique<TextureReplacer>();
        // PS2X_TEX_HEIGHTS: height maps for replacements (real depth on opaque surfaces).
        const char *heightsDir = std::getenv("PS2X_TEX_HEIGHTS");
        textures->init(device, replace ? replaceDir : "", dump ? dumpDir : "",
                       heightsDir && replace ? heightsDir : "");
        // Replacement images are mipmapped and filtered anisotropically.
        device->configure_default_geometry_samplers(16.0f, 0.0f);
        gs->set_texture_replacer(textures.get());
        std::fprintf(stderr, "[tex] replacement textures from %s%s%s\n", replace ? replaceDir : "(none)",
                     dump ? ", dumping new ones to " : "", dump ? dumpDir : "");
        if (const char *job = std::getenv("PGS_BANK_JOB"))
            runBankJob(job);
        if (const char *list = std::getenv("PS2X_CRITTERS"))
            if (critters.load(list))
            {
                std::vector<uint64_t> triggers;
                critters.triggers(triggers);
                for (uint64_t t : triggers)
                    textures->watch(t);
            }
        if (const char *list = std::getenv("PS2X_FIRE"))
            if (fire.load(list))
            {
                gs->set_fire_textures(fire.textures());
                post.set_fire(true);
            }
    }

    // PGS_BANK_JOB=<file> (tools): replays map texture banks (scripts/ffx-mapbank.py job) and
    // identifies every texture the maps draw with, dumping each under the name the game looks
    // replacements up by (needs PS2X_TEX_DUMP), then exits. Records: u32 type, u32 bytes, payload;
    // 1 = GIF data (uploads, register writes), 2 = identify the current context's texture,
    // 3 = map number (log).
    void runBankJob(const char *path)
    {
        FILE *f = std::fopen(path, "rb");
        if (!f)
        {
            std::fprintf(stderr, "[bank] cannot open %s\n", path);
            return;
        }
        std::vector<uint8_t> payload;
        uint32_t hdr[2];
        uint64_t identified = 0, maps = 0;
        std::unordered_set<uint64_t> keys;
        while (std::fread(hdr, 4, 2, f) == 2)
        {
            payload.resize(hdr[1]);
            if (hdr[1] && std::fread(payload.data(), 1, hdr[1], f) != hdr[1])
                break;
            if (hdr[0] == 1)
                gs->gif_transfer(3, payload.data(), payload.size());
            else if (hdr[0] == 2)
            {
                TextureKey k = gs->identify_current_texture();
                identified++;
                if (k.width)
                    keys.insert(k.texels ^ (k.palette * 0x9e3779b97f4a7c15ull));
            }
            else if (hdr[0] == 3 && hdr[1] >= 4)
            {
                uint32_t map;
                std::memcpy(&map, payload.data(), 4);
                maps++;
                if (maps % 20 == 0)
                    std::fprintf(stderr, "[bank] map %u (%llu maps, %zu textures)\n", map,
                                 (unsigned long long)maps, keys.size());
            }
        }
        std::fclose(f);
        gs->flush();
        std::fprintf(stderr, "[bank] %llu maps, %llu identifications, %zu distinct textures; writing dumps...\n",
                     (unsigned long long)maps, (unsigned long long)identified, keys.size());
        gs->set_texture_replacer(nullptr);
        if (interp.gs)
            interp.gs->set_texture_replacer(nullptr);
        textures.reset();   // waits for the dump writer
        std::fprintf(stderr, "[bank] done\n");
        std::fflush(stderr);
        std::_Exit(0);
    }

    // PGS_DUMP_FLIPS=<dir>,<from second>,<count>[,<every n flips>] (tests): GS memory at
    // display flips (the frame just finished: colour and depth) plus the frame/depth buffer
    // registers, for post-processing prototypes.
    std::string dumpFlip()
    {
        static const char *spec = std::getenv("PGS_DUMP_FLIPS");
        if (!spec || interp.vramAtFlip.empty())
            return {};
        static std::string dir;
        static double from = 0.0;
        static uint32_t count = 0, every = 1, seen = 0, dumped = 0;
        static const auto start = std::chrono::steady_clock::now();
        static bool parsed = false;
        if (!parsed)
        {
            parsed = true;
            std::string s = spec;
            size_t c1 = s.find(','), c2 = c1 == std::string::npos ? c1 : s.find(',', c1 + 1);
            size_t c3 = c2 == std::string::npos ? c2 : s.find(',', c2 + 1);
            dir = s.substr(0, c1);
            if (c1 != std::string::npos)
                from = std::atof(s.c_str() + c1 + 1);
            if (c2 != std::string::npos)
                count = uint32_t(std::atoi(s.c_str() + c2 + 1));
            if (c3 != std::string::npos)
                every = std::max(1, std::atoi(s.c_str() + c3 + 1));
            std::filesystem::create_directories(dir);
        }
        const double t = std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
        if (t < from || dumped >= count || (seen++ % every) != 0)
            return {};
        char name[64];
        std::snprintf(name, sizeof(name), "/flip_%03u", dumped++);
        if (FILE *f = std::fopen((dir + name + ".bin").c_str(), "wb"))
        {
            std::fwrite(interp.vramAtFlip.data(), 1, interp.vramAtFlip.size(), f);
            std::fclose(f);
        }
        if (FILE *f = std::fopen((dir + name + ".txt").c_str(), "w"))
        {
            uint64_t dispfb1 = 0, dispfb2 = 0, display1 = 0, display2 = 0;
            if (interp.priv.size() >= 10 * 16)
            {
                std::memcpy(&dispfb1, interp.priv.data() + 7 * 16, 8);
                std::memcpy(&display1, interp.priv.data() + 8 * 16, 8);
                std::memcpy(&dispfb2, interp.priv.data() + 9 * 16, 8);
                std::memcpy(&display2, interp.priv.data() + 10 * 16, 8);
            }
            const RegisterState &r = interp.regsAtFlip;
            std::fprintf(f, "t=%.2f\ndispfb1=%016llx\ndisplay1=%016llx\ndispfb2=%016llx\ndisplay2=%016llx\n", t,
                         (unsigned long long)dispfb1, (unsigned long long)display1, (unsigned long long)dispfb2,
                         (unsigned long long)display2);
            for (int c = 0; c < 2; c++)
                std::fprintf(f, "frame%d=%016llx\nzbuf%d=%016llx\n", c, (unsigned long long)r.ctx[c].frame.bits, c,
                             (unsigned long long)r.ctx[c].zbuf.bits);
            std::fclose(f);
        }
        return dir + name;
    }

    // PGS_DUMP_SCENE=<dir>,<from second>,<count>[,<every n flips>] (3D capture work): at display
    // swaps, the primitives that drew the frame just finished (scene_N.prims), GS memory
    // (scene_N.vram) and the swap's DISPFB/DISPLAY (scene_N.txt).
    void dumpScene(uint64_t dispfb, uint64_t display)
    {
        static const char *spec = std::getenv("PGS_DUMP_SCENE");
        if (!spec)
            return;
        static std::string dir;
        static double from = 0.0;
        static uint32_t count = 0, every = 1, seen = 0, dumped = 0;
        static const auto start = std::chrono::steady_clock::now();
        static bool parsed = false;
        if (!parsed)
        {
            parsed = true;
            std::string s = spec;
            size_t c1 = s.find(','), c2 = c1 == std::string::npos ? c1 : s.find(',', c1 + 1);
            size_t c3 = c2 == std::string::npos ? c2 : s.find(',', c2 + 1);
            dir = s.substr(0, c1);
            if (c1 != std::string::npos)
                from = std::atof(s.c_str() + c1 + 1);
            if (c2 != std::string::npos)
                count = uint32_t(std::atoi(s.c_str() + c2 + 1));
            if (c3 != std::string::npos)
                every = std::max(1, std::atoi(s.c_str() + c3 + 1));
            std::filesystem::create_directories(dir);
            gs->set_primitive_capture(true);
            if (std::getenv("PGS_DUMP_SCENE_TRIGGER"))
                from = 1e30;
        }
        auto &prims = gs->get_captured_primitives();
        const double t = std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
        // PGS_DUMP_SCENE_TRIGGER=<path> (tests): the dumps start when that file appears (deleted then).
        static const char *trigger = std::getenv("PGS_DUMP_SCENE_TRIGGER");
        if (trigger && dumped == 0 && from > 1e29)
        {
            std::error_code ec;
            if (std::filesystem::exists(trigger, ec))
            {
                std::filesystem::remove(trigger, ec);
                from = t;
                seen = 0;
            }
        }
        // PGS_DUMP_SCENE_FLIP=<n> (replays): the dumps start at the n-th display swap instead.
        static const char *flipStart = std::getenv("PGS_DUMP_SCENE_FLIP");
        static uint32_t flips = 0;
        if (flipStart && flips++ < uint32_t(std::atoi(flipStart)))
        {
            gs->clear_captured_primitives();
            return;
        }
        if (t >= from && dumped < count && (seen++ % every) == 0)
        {
            char name[64];
            std::snprintf(name, sizeof(name), "/scene_%03u", dumped++);
            const std::string base = dir + name;
            if (FILE *f = std::fopen((base + ".prims").c_str(), "wb"))
            {
                const uint32_t header[4] = { 0x53584646u, 1u, uint32_t(sizeof(GSInterface::CapturedPrimitive)),
                                             uint32_t(prims.size()) };
                std::fwrite(header, sizeof(header), 1, f);
                std::fwrite(prims.data(), sizeof(GSInterface::CapturedPrimitive), prims.size(), f);
                std::fclose(f);
            }
            gs->flush();
            if (FILE *f = std::fopen((base + ".vram").c_str(), "wb"))
            {
                std::fwrite(gs->map_vram_read(0, kVramBytes), 1, kVramBytes, f);
                std::fclose(f);
            }
            if (FILE *f = std::fopen((base + ".txt").c_str(), "w"))
            {
                // ms: the steady clock as F9 captures' frames.txt has it (which shown frame this is).
                const long long ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                                         std::chrono::steady_clock::now().time_since_epoch())
                                         .count();
                std::fprintf(f, "t=%.2f\nms=%lld\ndispfb=%016llx\ndisplay=%016llx\nprimitives=%zu\n", t, ms,
                             (unsigned long long)dispfb, (unsigned long long)display, prims.size());
                const auto &priv = gs->get_priv_register_state();
                const auto &regs = gs->get_register_state();
                std::fprintf(f, "pmode=%016llx\nbgcolor=%016llx\n", (unsigned long long)priv.qwords_lo[0],
                             (unsigned long long)priv.qwords_lo[28]);
                for (int c = 0; c < 2; c++)
                    std::fprintf(f, "frame%d=%016llx\nzbuf%d=%016llx\n", c, (unsigned long long)regs.ctx[c].frame.bits, c,
                                 (unsigned long long)regs.ctx[c].zbuf.bits);
                std::fprintf(f, "ee=");
                for (size_t w = 0; w + 4 <= flipExtra.size(); w += 4)
                {
                    float v;
                    std::memcpy(&v, flipExtra.data() + w, 4);
                    std::fprintf(f, "%s%.9g", w ? "," : "", v);
                }
                std::fprintf(f, "\n");
                std::fclose(f);
            }
            std::fprintf(stderr, "[pgs] scene dump %s: %zu primitives\n", base.c_str(), prims.size());
        }
        gs->clear_captured_primitives();
    }

    // FFX's projection from the EE words sent with each display swap (PS2X_FLIP_EE=3112e0,32:
    // 0x311340/44 x/y scale, 0x31134c focal length, 0x311350/54 screen centre) for parallax
    // occlusion mapping of replacement textures with height maps. PS2X_POM=0 turns it off,
    // PGS_POM_DEPTH sets the relief depth (fraction of a texture tile).
    void updateCameraProjection()
    {
        static const float depth = [] {
            const char *off = std::getenv("PS2X_POM");
            if (off && off[0] == '0')
                return 0.0f;
            const char *d = std::getenv("PGS_POM_DEPTH");
            return d ? float(std::atof(d)) : 0.012f;
        }();
        if (flipExtra.size() < 30 * 4)
            return;
        float f[30];
        std::memcpy(f, flipExtra.data(), sizeof(f));
        const float sx = f[24], sy = f[25], focal = f[27], cx = f[28], cy = f[29];
        if (!(focal > 50.0f && focal < 20000.0f && sx > 0.05f && sx < 8.0f && sy > 0.05f && sy < 8.0f &&
              cx > 0.0f && cx < 4096.0f && cy > 0.0f && cy < 4096.0f))
            return;
        gs->set_camera_projection(focal * sx, focal * sy, cx, cy, depth);
        // The in-between (60 fps) frames are drawn by their own renderer: same projection, or
        // every other frame would be flat.
        if (interp.gs)
            interp.gs->set_camera_projection(focal * sx, focal * sy, cx, cy, depth);
    }

    // A display swap in stream order: the frame now shown is complete, so its depth is read now
    // (the game starts drawing the next one right after).
    void flipRecorded(uint64_t dispfb, uint64_t display)
    {
        updateCameraProjection();
        if (dispfb != lastSceneDispfb)
        {
            lastSceneDispfb = dispfb;
            dumpScene(dispfb, display);
        }
        updateCritters();
        updateFire();
        const uint32_t fbp = uint32_t(dispfb & 0x1ffu);
        // The fades over the frame now complete, then a clean slate for the next one.
        gs->set_tint_tracking(post.active());
        const float tint = gs->get_frame_tint(fbp);
        struct ResetTint
        {
            GSInterface *g;
            ~ResetTint() { g->reset_frame_tint(); }
        } reset_tint{gs};
        if (!post.active() || dispfb == lastFlipDispfb)
            return;
        lastFlipDispfb = dispfb;
        uint32_t slot = postFrames[0].fbp == fbp ? 0u : postFrames[1].fbp == fbp ? 1u : postNextSlot;
        if (slot == postNextSlot)
            postNextSlot ^= 1u;
        gs->flush();
        post.capture(*gs, dispfb, display, postFrames[slot]);
        postTint[slot] = tint;
        postCamera[slot] = flipCamera();
        postTime[slot] = std::chrono::duration<double>(std::chrono::steady_clock::now() - started).count();
        static uint32_t logged = 0;
        if (logged < 3u)
            std::fprintf(stderr, "[pgs] lighting: depth captured at display swap #%u (FBP 0x%x, %s)\n", ++logged, fbp,
                         postFrames[slot].valid ? "ok" : "not usable");
    }

    // The circuit a scanout shows (circuit 2 when on): its DISPFB and DISPLAY.
    static void shownCircuit(const ScanoutResult &result, const PrivRegisterState &priv, uint64_t &dispfb,
                             uint64_t &display)
    {
        const bool second = result.circuits[1].enabled || !result.circuits[0].enabled;
        std::memcpy(&dispfb, second ? (const void *)&priv.dispfb2 : (const void *)&priv.dispfb1, 8);
        std::memcpy(&display, second ? (const void *)&priv.display2 : (const void *)&priv.display1, 8);
    }

    // FFX's camera from the EE words of the last display swap (PS2X_FLIP_EE=3112e0,32: view
    // matrix 0x3112e0, GS Z scale 0x311334, projection as in updateCameraProjection).
    Critters::Camera flipCamera() const
    {
        Critters::Camera c;
        if (flipExtra.size() < 30 * 4)
            return c;
        float f[30];
        std::memcpy(f, flipExtra.data(), sizeof(f));
        std::memcpy(c.view, f, sizeof(c.view));
        c.fx = f[27] * f[24];
        c.fy = f[27] * f[25];
        c.cx = f[28];
        c.cy = f[29];
        c.zscale = f[21];
        const auto &xy = gs->get_register_state().ctx[0].xyoffset.desc;
        c.ofx = float(uint32_t(xy.OFX)) / 16.0f;
        c.ofy = float(uint32_t(xy.OFY)) / 16.0f;
        c.valid = c.fx > 50.0f && c.fy > 50.0f && c.zscale > 1000.0f && c.cx > 0.0f && c.cy > 0.0f;
        return c;
    }

    // At each display swap: a critters map whose trigger texture was drawn in the last second.
    void updateCritters()
    {
        if (!critters.loaded() || !textures)
            return;
        int map = -1;
        std::vector<uint64_t> triggers;
        critters.triggers(triggers);
        const uint64_t now = textures->current_frame();
        for (uint64_t t : triggers)
        {
            const uint64_t seen = textures->seen_frame(t);
            if (seen && now + 1 - seen <= 30)
                map = critters.map_of_trigger(t);
        }
        critters.set_active(map);
        if ((map >= 0) != critterOn)
            std::fprintf(stderr, "[critters] %s\n", map >= 0 ? "on" : "off");
        critterOn = map >= 0;
        post.set_critters(critterOn);
    }

    // At each display swap: the fire sprites of the frame now complete become (or keep) flames;
    // the game's sprites stay hidden while there is a camera to place flames with.
    void updateFire()
    {
        if (!fire.loaded())
            return;
        const Critters::Camera camera = flipCamera();
        const double t = std::chrono::duration<double>(std::chrono::steady_clock::now() - started).count();
        fire.observe(gs->get_fire_draws(), camera, t);
        gs->get_fire_draws().clear();
        // PS2X_FIRE_SHOW=1 (tests): the game's sprites are drawn as well.
        static const bool show = std::getenv("PS2X_FIRE_SHOW") != nullptr;
        gs->set_fire_hidden(!show && camera.valid);
        if (interp.gs)
        {
            interp.gs->get_fire_draws().clear();
            interp.gs->set_fire_hidden(!show && camera.valid);
        }
    }

    // tint: how much a fade over the frame let through (the game's own sprites were under it).
    const PostFx::Flames *flamesAt(double t, const Critters::Camera &camera, float tint)
    {
        if (!fire.loaded() || !camera.valid || tint < 0.004f)
            return nullptr;
        fire.frame(t, camera, flames.list, 16);
        if (flames.list.empty())
            return nullptr;
        for (Fire::Gpu &g : flames.list)
            g.look[0] *= tint;
        flames.cam[0] = camera.fx;
        flames.cam[1] = camera.fy;
        flames.cam[2] = camera.cx - camera.ofx;
        flames.cam[3] = camera.cy - camera.ofy;
        flames.cam2[0] = camera.zscale;
        flames.cam2[1] = float(std::fmod(t, 4096.0));
        flames.cam2[2] = flames.cam2[3] = 0.0f;
        return &flames;
    }

    const std::vector<Critters::Sprite> *crittersAt(double t, const Critters::Camera &camera)
    {
        if (!critterOn)
            return nullptr;
        critters.frame(t, camera, sprites, 64);
        // PGS_CRITTERS_LOG=1 (tests): what is drawn, every 120 frames.
        static const bool log = std::getenv("PGS_CRITTERS_LOG") != nullptr;
        static uint32_t calls = 0;
        if (log && (calls++ % 120u) == 0u)
        {
            std::fprintf(stderr, "[critters] t=%.2f camera %s f %.0f,%.0f c %.0f,%.0f off %.0f,%.0f z %.0f: %zu sprites",
                         t, camera.valid ? "ok" : "invalid", camera.fx, camera.fy, camera.cx, camera.cy, camera.ofx,
                         camera.ofy, camera.zscale, sprites.size());
            uint32_t shown = 0;
            for (int kind = 1; kind >= 0; kind--)
                for (size_t i = 0; i < sprites.size() && shown < 6; i++)
                    if ((sprites[i].kind > 0.5f) == (kind == 1) && shown++ < 6)
                        std::fprintf(stderr, " | %s %.0f,%.0f r %.1f z %.0f a %.2f", kind ? "bug" : "fly", sprites[i].x,
                                     sprites[i].y, sprites[i].radius, sprites[i].z, sprites[i].a);
            std::fprintf(stderr, "\n");
        }
        return &sprites;
    }

    // A real frame's scanout with the lighting pass (depth from its framebuffer's swap).
    ScanoutResult withPost(const ScanoutResult &result)
    {
        ScanoutResult out = result;
        if (!post.active() || !result.image)
            return out;
        uint64_t dispfb = 0, display = 0;
        shownCircuit(result, gs->get_priv_register_state(), dispfb, display);
        const uint32_t fbp = uint32_t(dispfb & 0x1ffu);
        for (uint32_t i = 0; i < 2; i++)
            if (postFrames[i].valid && postFrames[i].fbp == fbp)
                out.image = post.apply(result, postFrames[i], crittersAt(postTime[i], postCamera[i]),
                                       flamesAt(postTime[i], postCamera[i], postTint[i]));
        return out;
    }

    // An in-between frame's scanout: its depth is the in-between renderer's, read right away.
    // fraction: how far it is from the older of the two frames captured last to the newer.
    ScanoutResult withPostMid(GSInterface &mid, const ScanoutResult &result, float fraction = 0.5f)
    {
        ScanoutResult out = result;
        if (!post.active() || !result.image)
            return out;
        uint64_t dispfb = 0, display = 0;
        shownCircuit(result, mid.get_priv_register_state(), dispfb, display);
        mid.set_tint_tracking(true);
        const float tint = mid.get_frame_tint(uint32_t(dispfb & 0x1ffu));
        mid.flush();
        post.capture(mid, dispfb, display, postMid);
        mid.reset_frame_tint();
        // That far between the two frames captured last (older first).
        const bool both = postFrames[0].valid && postFrames[1].valid;
        const uint32_t older = postTime[1] < postTime[0] ? 1u : 0u, newer = older ^ 1u;
        const Critters::Camera camera =
            both ? Critters::Camera::lerp(postCamera[older], postCamera[newer], fraction) : postCamera[0];
        const double t = both ? postTime[older] + double(fraction) * (postTime[newer] - postTime[older]) : postTime[0];
        out.image = post.apply(result, postMid, crittersAt(t, camera), flamesAt(t, camera, tint));
        return out;
    }

    void setTextures(bool enabled)
    {
        if (!textures)
            return;
        gs->flush();
        if (interp.gs)
            interp.gs->flush();
        textures->set_enabled(enabled);
        std::fprintf(stderr, "[tex] replacement textures %s\n", enabled ? "on" : "off");
    }

    // Every 10 s while replacing or dumping: what the replacer did.
    void noteTextureStats()
    {
        if (!textures)
            return;
        const auto now = std::chrono::steady_clock::now();
        // PGS_TEX_RELOAD_TRIGGER=<file>: touching it reads every replacement image and height map
        // from disk again (as F4 off and on), for edits made while the game runs (tests).
        static const char *reloadTrigger = std::getenv("PGS_TEX_RELOAD_TRIGGER");
        if (reloadTrigger && now - reloadCheckedAt > std::chrono::milliseconds(500))
        {
            reloadCheckedAt = now;
            std::error_code ec;
            const auto stamp = std::filesystem::last_write_time(reloadTrigger, ec);
            if (!ec && stamp != reloadStamp)
            {
                const bool first = reloadStamp == std::filesystem::file_time_type{};
                reloadStamp = stamp;
                if (!first && textures->is_active())
                {
                    gs->flush();
                    if (interp.gs)
                        interp.gs->flush();
                    textures->set_enabled(false);
                    textures->set_enabled(true);
                    std::fprintf(stderr, "[tex] reloading replacement images\n");
                }
            }
        }
        if (now - texturesStatsAt < std::chrono::seconds(10))
            return;
        texturesStatsAt = now;
        const TextureReplacer::Stats &s = textures->stats;
        std::fprintf(stderr, "[tex] looked at %llu, identified %llu (%.1f ms), replaced %llu, loaded %llu, failed %llu, "
                             "dumped %llu; skipped: format %llu, region %llu, rendered %llu, palette format %llu, "
                             "palette rendered %llu\n",
                     (unsigned long long)s.lookups, (unsigned long long)s.identified, s.identify_ms,
                     (unsigned long long)s.replaced, (unsigned long long)s.loaded, (unsigned long long)s.failed,
                     (unsigned long long)s.dumped, (unsigned long long)s.skipped[0], (unsigned long long)s.skipped[1],
                     (unsigned long long)s.skipped[2], (unsigned long long)s.skipped[3],
                     (unsigned long long)s.skipped[4]);
        std::fprintf(stderr, "[tex] not looked at: off %llu, super-sampled %llu, feedback %llu, potential feedback %llu; "
                             "uploads %llu (%llu replayed), skipped %llu (same data), %llu KB; animation blends in "
                             "in-between frames %llu (%llu refused: a different texture there the frame before)\n",
                     (unsigned long long)s.not_looked[0], (unsigned long long)s.not_looked[1],
                     (unsigned long long)s.not_looked[2], (unsigned long long)s.not_looked[3],
                     (unsigned long long)s.uploads, (unsigned long long)s.uploads_replayed,
                     (unsigned long long)s.uploads_skipped, (unsigned long long)(s.upload_bytes >> 10),
                     (unsigned long long)s.blended, (unsigned long long)s.unalike);
        textures->stats = {};
    }

    void stopPublisher()
    {
        if (!publisher.joinable())
            return;
        {
            std::lock_guard<std::mutex> lock(publishMutex);
            for (uint32_t index : readbacksPending)
                publishQueue.push_back(index);
            readbacksPending.clear();
            publishQuit = true;
        }
        publishCv.notify_all();
        publisher.join();
    }

    void publisherLoop()
    {
        for (;;)
        {
            uint32_t index;
            {
                std::unique_lock<std::mutex> lock(publishMutex);
                publishCv.wait(lock, [&] { return publishQuit || !publishQueue.empty(); });
                if (publishQueue.empty())
                    return;
                index = publishQueue.front();
                publishQueue.pop_front();
            }
            publish(readbacks[index]);
            {
                std::lock_guard<std::mutex> lock(publishMutex);
                readbacks[index].pending = false;
            }
            publishedCv.notify_all();
        }
    }

    void shutdown()
    {
        stopPublisher();
        savePipelineCache(true);
        if (interp.gs)
            interp.gs->flush();
        if (gs)
            gs->flush();
        for (Readback &rb : readbacks)
            rb = {};
        if (device)
            device->wait_idle();
        delete interp.gs;
        interp.gs = nullptr;
        delete gs;
        delete device;
        delete context;
        gs = nullptr;
        device = nullptr;
        context = nullptr;
    }

    // On the publisher thread (or the worker with PGS_PUBLISH_INLINE=1); the caller clears
    // rb.pending afterwards.
    void publish(Readback &rb)
    {
        if (rb.blank)
        {
            std::lock_guard<std::mutex> lock(frameMutex);
            Frame &slot = frames[(frameSerial + 1) % kFrameRing];
            slot.pixels.clear();
            slot.width = slot.height = 0;
            slot.interpolated = rb.interpolated;
            slot.stamp = rb.stamp;
            ++frameSerial;
            return;
        }
        // Wait and copy without holding the frame lock, so the window thread
        // reading the previous frame is never held up by the GPU.
        rb.fence->wait();
        rb.fence.reset();
        const size_t pixels = size_t(rb.width) * rb.height;
        nextFrame.resize(pixels * 4u);
        const auto *src = static_cast<const uint32_t *>(device->map_host_buffer(*rb.buffer, MEMORY_ACCESS_READ_BIT));
        auto *dst = reinterpret_cast<uint32_t *>(nextFrame.data());
        for (size_t i = 0; i < pixels; ++i)
            dst[i] = src[i] | 0xFF000000u; // the scanout alpha is not display opacity
        device->unmap_host_buffer(*rb.buffer, MEMORY_ACCESS_READ_BIT);
        // PGS_DUMP_SCANOUTS=<dir>,<start s>,<count>: each published scanout from <start s>
        // after the bridge started, as raw RGBA (u32 width, u32 height, u32 interpolated,
        // pixels) named by serial: what the window will be offered, before any pacing.
        {
            static char dumpDir[512] = {};
            static double dumpStart = 0.0;
            static int dumpLeft = 0;
            static const bool parsed = [] {
                const char *spec = std::getenv("PGS_DUMP_SCANOUTS");
                return spec && std::sscanf(spec, "%511[^,],%lf,%d", dumpDir, &dumpStart, &dumpLeft) == 3;
            }();
            static const auto bridgeStart = std::chrono::steady_clock::now();
            if (parsed && dumpLeft > 0 &&
                std::chrono::duration<double>(std::chrono::steady_clock::now() - bridgeStart).count() >= dumpStart)
            {
                --dumpLeft;
                char path[640];
                std::snprintf(path, sizeof(path), "%s/scan_%06llu.rgba", dumpDir, (unsigned long long)(frameSerial + 1));
                if (std::FILE *f = std::fopen(path, "wb"))
                {
                    const uint32_t head[3] = {rb.width, rb.height, rb.interpolated ? 1u : 0u};
                    std::fwrite(head, sizeof(head), 1, f);
                    std::fwrite(nextFrame.data(), 1, nextFrame.size(), f);
                    std::fclose(f);
                }
            }
        }
        std::lock_guard<std::mutex> lock(frameMutex);
        Frame &slot = frames[(frameSerial + 1) % kFrameRing];
        std::swap(slot.pixels, nextFrame);
        slot.width = rb.width;
        slot.height = rb.height;
        slot.interpolated = rb.interpolated;
        slot.stamp = rb.stamp;
        ++frameSerial;
    }

    // The scanouts submitted since the last call: published now (PGS_PUBLISH_INLINE=1) or
    // handed to the publisher thread.
    void publishPending()
    {
        if (!publisher.joinable())
        {
            while (!readbacksPending.empty())
            {
                Readback &rb = readbacks[readbacksPending.front()];
                if (rb.pending)
                {
                    publish(rb);
                    rb.pending = false;
                }
                readbacksPending.pop_front();
            }
            return;
        }
        if (readbacksPending.empty())
            return;
        {
            std::lock_guard<std::mutex> lock(publishMutex);
            for (uint32_t index : readbacksPending)
                publishQueue.push_back(index);
        }
        readbacksPending.clear();
        publishCv.notify_one();
    }

    // stamp: when it is due, in VSyncs (default: the VSync being handled).
    void submitScanout(const ScanoutResult &result, bool interpolated = false, double stamp = -1.0)
    {
        Readback &rb = readbacks[readbackNext];
        if (!publisher.joinable())
        {
            if (rb.pending)
                publishPending(); // more than the pool in flight: should not happen
        }
        else
        {
            std::unique_lock<std::mutex> lock(publishMutex);
            if (rb.pending)
            {
                // The publisher is that far behind: hand it what is waiting and wait for this one.
                lock.unlock();
                publishPending();
                lock.lock();
                publishedCv.wait(lock, [&] { return !rb.pending; });
            }
            rb.pending = true;
        }
        readbacksPending.push_back(readbackNext);
        readbackNext = (readbackNext + 1u) % uint32_t(readbacks.size());
        rb.pending = true;
        rb.blank = !result.image;
        rb.interpolated = interpolated;
        rb.stamp = stamp >= 0.0 ? stamp : double(vsyncCount);
        if (rb.blank)
        {
            handOverNow();
            return;
        }

        const Image &image = *result.image;
        rb.width = image.get_width();
        rb.height = image.get_height();
        const VkDeviceSize size = VkDeviceSize(rb.width) * rb.height * 4u;
        if (!rb.buffer || rb.buffer->get_create_info().size < size)
        {
            BufferCreateInfo bufferInfo = {};
            bufferInfo.size = size;
            bufferInfo.usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT;
            bufferInfo.domain = BufferDomain::CachedHost;
            rb.buffer = device->create_buffer(bufferInfo);
        }
        auto cmd = device->request_command_buffer();
        cmd->copy_image_to_buffer(*rb.buffer, image, 0, {}, {rb.width, rb.height, 1}, 0, 0,
                                  {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1});
        cmd->barrier(VK_PIPELINE_STAGE_2_COPY_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT, VK_PIPELINE_STAGE_2_HOST_BIT,
                     VK_ACCESS_2_HOST_READ_BIT);
        device->submit(cmd, &rb.fence);
        handOverNow();
    }

    // With the publisher thread, each scanout goes to it as soon as it is submitted: it waits for
    // the GPU there and the window can show it as soon as it is drawn. Before, they waited for the
    // next VSync (publishPending at its start): a real frame and its three in-between ones reached
    // the window together, a field or more after they were drawn and later still when the flip's
    // work ran past that VSync, so when they arrived swung by 10 ms and more from frame to frame
    // at 4x, and the 120 fps pacing held and skipped frames by turns (F9 20261203-111705/111819).
    // PGS_PUBLISH_AT_VSYNC=1 (A/B tests): as before.
    void handOverNow()
    {
        static const bool atVsync = std::getenv("PGS_PUBLISH_AT_VSYNC") != nullptr;
        if (!atVsync && publisher.joinable())
            publishPending();
    }

    void resetInterp()
    {
        interp.older = {};
        interp.previous = {};
        interp.current = {};
        interp.frames = 0;
        interp.snapshots = 0;
        interp.vsyncsSinceFlip = 0;
        interp.currentBytes = 0;
        interp.lastDisplay = ~0ull;
        interp.midIncoming.clear();
        interp.midsCommitted.clear();
    }

    void setInterp(bool enabled)
    {
        if (enabled && !interp.gs)
        {
            GSOptions opts = {};
            opts.dynamic_super_sampling = true;
            interp.gs = new GSInterface;
            if (!interp.gs->init(device, opts))
            {
                delete interp.gs;
                interp.gs = nullptr;
                enabled = false;
            }
            else
            {
                applySuperSampling(*interp.gs);
                if (textures)
                    interp.gs->set_texture_replacer(textures.get());
                // Animated replacement textures (water, fire: a new image uploaded every frame)
                // drawn half each of the previous and the next frame's image in in-between
                // frames, so they move at 60 fps too. PGS_INTERP_TEX_BLEND=0: the next frame's.
                {
                    const char *blend = std::getenv("PGS_INTERP_TEX_BLEND");
                    interp.gs->set_blend_texture_animation(!blend || std::atoi(blend) != 0);
                }
                if (fire.loaded())
                    interp.gs->set_fire_textures(fire.textures());
                // PGS_INTERP_NO_CLUT_MEMO=1 (tests): the in-between renderer loads every palette.
                if (std::getenv("PGS_INTERP_NO_CLUT_MEMO"))
                {
                    Hacks hacks = {};
                    hacks.no_palette_memoization = true;
                    interp.gs->set_hacks(hacks);
                }
            }
            interp.vramAtFlip.resize(kVramBytes);
            interp.vramAtPreviousFlip.resize(kVramBytes);
        }
        interp.enabled = enabled;
        // PGS_NO_CPU_UPLOADS=1 (tests): image uploads only through the GPU, never forwarded
        // through the host copy of VRAM that the flip snapshots (map_vram_read) refresh.
        if (std::getenv("PGS_NO_CPU_UPLOADS"))
        {
            Hacks hacks = {};
            hacks.no_cpu_uploads = true;
            gs->flush();
            gs->set_hacks(hacks);
        }
        resetInterp();
        std::fprintf(stderr, "[pgs] frame interpolation %s\n", enabled ? "on" : "off");
    }

    // PS2X_GS_NATIVE=1: the native rasterizer (paraLLEl-GS GSRenderer::set_native_scale) draws in
    // place of super-sampling; the quality steps (F5: 1, 4, 8, 16) pick its scale, 1x to 4x the PS2
    // resolution, and the picture is shown at that resolution.
    static bool nativeMode()
    {
        static const bool on = [] { const char *e = std::getenv("PS2X_GS_NATIVE"); return e && *e && e[0] != '0'; }();
        return on;
    }

    static uint32_t nativeScaleFor(uint32_t rate)
    {
        return rate >= 16 ? 4u : rate >= 8 ? 3u : rate >= 4 ? 2u : 1u;
    }

    void applySuperSampling(GSInterface &target)
    {
        const uint32_t rate = config.superSampling;
        if (nativeMode())
        {
            target.set_native_scale(nativeScaleFor(rate));
            return;
        }
        const SuperSampling ss = rate >= 16 ? SuperSampling::X16 : rate >= 8 ? SuperSampling::X8
                                 : rate >= 4 ? SuperSampling::X4 : rate >= 2 ? SuperSampling::X2
                                                                 : SuperSampling::X1;
        target.flush();
        target.set_super_sampling_rate(ss, true, false);
    }

    // Where the in-between renderer's time goes (logged every 240 flips with several in-between
    // frames per flip, or with PGS_INTERP_TIMING=1).
    struct MidTiming
    {
        double setup = 0, packets = 0, replay = 0, scanout = 0, flip = 0;
        uint32_t mids = 0, flips = 0;
        // The rest of the thread's work, over the same flips: the real packets, flip records,
        // the real GS's VSyncs, the memory snapshots, the real frame's scan-out, and publishing.
        double transfers = 0, flipRecords = 0, gsVsync = 0, snapshot = 0, realOut = 0, publish = 0;
        uint64_t replayKept = 0, replayTotal = 0; // transfers replayed, of those after the flip
    } midTiming;
    static double msSince(std::chrono::steady_clock::time_point t)
    {
        return std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t).count();
    }

    // Called for each VSync while interpolating, after the real scanout was made.
    void interpVsync(const ScanoutResult &result, const VSyncInfo &info)
    {
        const auto vsyncStart = std::chrono::steady_clock::now();
        const uint32_t midsBefore = midTiming.mids;
        uint64_t dispfb1 = 0, dispfb2 = 0;
        if (interp.priv.size() >= 10 * 16)
        {
            std::memcpy(&dispfb1, interp.priv.data() + 7 * 16, 8);
            std::memcpy(&dispfb2, interp.priv.data() + 9 * 16, 8);
        }
        const uint64_t display = (dispfb1 & 0x1FFu) | ((dispfb2 & 0x1FFu) << 16);
        if (display == interp.lastDisplay)
        {
            // In-between frames are committed only just before a flip.
            if (!interp.midsCommitted.empty())
            {
                interp.midIncoming.clear();
                interp.midsCommitted.clear();
            }
            ++interp.vsyncsSinceFlip;
            // The first repeat of a 30 fps frame makes way for the in-between frame,
            // published together with the next frame.
            if (!(interp.frames >= 1u && interp.vsyncsSinceFlip == 1))
                submitScanout(withPost(result));
            return;
        }

        // The frame now shown was drawn from "previous" onto the memory of two flips ago;
        // the in-between one is drawn the same way from the halfway packets.
        const uint32_t interval = interp.vsyncsSinceFlip + 1u;
        // The replayed packets that matter for the frame shown (replayNeeded), found once per flip.
        // PGS_INTERP_REPLAY_ALL=1: all of them, as before. PGS_INTERP_REPLAYCHECK=1 (tests): the
        // rest replayed as well, and the shown pages compared before and after.
        PageRange shown[2] = {};
        {
            uint64_t display1 = 0, display2 = 0;
            if (interp.priv.size() >= 11 * 16)
            {
                std::memcpy(&display1, interp.priv.data() + 8 * 16, 8);
                std::memcpy(&display2, interp.priv.data() + 10 * 16, 8);
            }
            shown[0] = shownPages(dispfb1, display1);
            shown[1] = shownPages(dispfb2, display2);
        }
        size_t replayCount = SIZE_MAX;
        auto replayLength = [&]
        {
            if (replayCount == SIZE_MAX)
            {
                static const bool all = std::getenv("PGS_INTERP_REPLAY_ALL") != nullptr;
                replayCount = all ? interp.current.transfers.size()
                                  : replayNeeded(interp.current.transfers, interp.regsAtFlip, interp.pathsAtFlip, shown);
                midTiming.replayKept += replayCount;
                midTiming.replayTotal += interp.current.transfers.size();
            }
            return replayCount;
        };
        // fraction: how far from the frame shown since the last flip to the one shown now; the
        // scanout is due that far between their VSyncs.
        auto drawMid = [&](const std::vector<gs_interp::Transfer> &between, float fraction)
        {
            const auto partStart = std::chrono::steady_clock::now();
            GSInterface &mid = *interp.gs;
            // Animated textures show the older frame's image by the rest of the way.
            mid.set_blend_texture_weight(1.0f - fraction);
            // Consecutive in-between frames have consecutive numbers: animated textures blend
            // with the image this renderer drew in the one before (set_blend_texture_animation).
            mid.set_animation_frame(interp.flips);
            void *vram = mid.map_vram_write(0, kVramBytes);
            std::memcpy(vram, interp.vramAtPreviousFlip.data(), kVramBytes);
            mid.end_vram_write(0, kVramBytes);
            if (textures)
                mid.write_texture_shadow(interp.shadowAtPreviousFlip);
            mid.get_register_state() = interp.regsAtPreviousFlip;
            // The registers say which palettes the CLUT buffer holds (cached_cbp: TEX0 with
            // CLD 4/5 loads only another CBP), so it must hold the real renderer's palettes
            // at that flip, not what this renderer's own last frame loaded: the battle UI
            // (palette textures) then drew with a stale, transparent palette in some
            // in-between frames (once the party's cutscene models loaded many more palettes).
            if (!interp.clutAtPreviousFlip.empty() && !clutCopyDisabled())
                mid.write_clut(interp.clutAtPreviousFlip.data());
            else
                mid.get_register_state().cached_cbp[0] = mid.get_register_state().cached_cbp[1] = UINT32_MAX;
            mid.clobber_register_state();
            // The in-between renderer's GIF paths carry on from the last in-between frame it
            // drew, which is not where this frame's packets start when one was skipped or a
            // packet straddled a flip: a path left inside a long IMAGE transfer then takes
            // the next frame's packets for image data (the UI, drawn through PATH3, went
            // missing from in-between frames for a while).
            for (uint32_t p = 0; p < 4u; ++p)
            {
                GIFPath &path = mid.get_gif_path(p);
                const GIFPath &want = interp.pathsAtPreviousFlip[p];
                if (std::memcmp(&path, &want, sizeof(GIFPath)) != 0)
                {
                    if (interp.pathResyncs++ < 20u)
                        std::fprintf(stderr, "[pgs] in-between GIF path %u resynced (loop %u/%u flg %u -> loop %u/%u flg %u)\n", p,
                                     path.loop, uint32_t(path.tag.NLOOP), uint32_t(path.tag.FLG), want.loop, uint32_t(want.tag.NLOOP),
                                     uint32_t(want.tag.FLG));
                    path = want;
                }
            }
            // PGS_INTERP_XFERLOG=1: an image transfer left open in this renderer, or open in the
            // real one when this frame started.
            static const bool xferLog = std::getenv("PGS_INTERP_XFERLOG") != nullptr;
            if (xferLog)
            {
                uint32_t got = 0, need = 0;
                const bool open = mid.get_host_transfer_state(got, need);
                if (open || interp.transferOpenAtPreviousFlip)
                {
                    const long long ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                                             std::chrono::steady_clock::now().time_since_epoch())
                                             .count();
                    std::fprintf(stderr, "[pgs-xfer] ms=%lld in-between open %d (%u/%u qwords), real open at frame start %d\n", ms,
                                 open ? 1 : 0, got, need, interp.transferOpenAtPreviousFlip ? 1 : 0);
                }
            }
            const auto setupDone = std::chrono::steady_clock::now();
            for (const gs_interp::Transfer &t : between)
                mid.gif_transfer(t.path, t.data.data(), t.data.size());
            const auto packetsDone = std::chrono::steady_clock::now();
            // The real frame is shown only at this flip, after the packets that followed its
            // own: in a heavy frame its last ones (the battle menus and turn order, PATH3) reach
            // the GS only then, drawn into its framebuffer while the next frame is begun in the
            // other one. Those packets are drawn after the in-between frame's from the state the
            // real GS had then (what they draw into the other framebuffer is not shown).
            // PGS_INTERP_TIMING=1: the time this thread spends on the replayed packets.
            static const bool timing = std::getenv("PGS_INTERP_TIMING") != nullptr;
            const auto replayStart = std::chrono::steady_clock::now();
            static const bool replayCheck = std::getenv("PGS_INTERP_REPLAYCHECK") != nullptr;
            const size_t replayed = replayDisabled() ? 0u : replayLength();
            if (replayed || (replayCheck && !replayDisabled() && !interp.current.transfers.empty()))
            {
                // These are the next frame's packets (its animated textures' next images).
                mid.set_animation_frame(interp.flips + 1u);
                mid.get_register_state() = interp.regsAtFlip;
                mid.clobber_register_state();
                for (uint32_t p = 0; p < 4u; ++p)
                    mid.get_gif_path(p) = interp.pathsAtFlip[p];
                if (!interp.clutAtFlip.empty() && !clutCopyDisabled())
                    mid.write_clut(interp.clutAtFlip.data());
                for (size_t i = 0; i < replayed; ++i)
                    mid.gif_transfer(interp.current.transfers[i].path, interp.current.transfers[i].data.data(),
                                     interp.current.transfers[i].data.size());
                if (replayCheck && replayed < interp.current.transfers.size())
                {
                    // The shown pages without the rest, then with it.
                    std::vector<uint8_t> before;
                    for (const PageRange &r : shown)
                        if (r.end > r.begin && size_t(r.end) * 8192u <= kVramBytes)
                        {
                            const auto *v = static_cast<const uint8_t *>(mid.map_vram_read(size_t(r.begin) * 8192u, size_t(r.end - r.begin) * 8192u));
                            before.insert(before.end(), v, v + size_t(r.end - r.begin) * 8192u);
                        }
                    for (size_t i = replayed; i < interp.current.transfers.size(); ++i)
                        mid.gif_transfer(interp.current.transfers[i].path, interp.current.transfers[i].data.data(),
                                         interp.current.transfers[i].data.size());
                    uint32_t differing = 0;
                    size_t at = 0;
                    for (const PageRange &r : shown)
                        if (r.end > r.begin && size_t(r.end) * 8192u <= kVramBytes)
                        {
                            const auto *v = static_cast<const uint8_t *>(mid.map_vram_read(size_t(r.begin) * 8192u, size_t(r.end - r.begin) * 8192u));
                            for (uint32_t page = r.begin; page < r.end; ++page, at += 8192u)
                                differing += std::memcmp(v + size_t(page - r.begin) * 8192u, before.data() + at, 8192u) != 0;
                        }
                    static uint32_t checks = 0, failed = 0, logged = 0;
                    ++checks;
                    failed += differing != 0;
                    if (differing && logged++ < 30u)
                        std::fprintf(stderr, "[pgs-replay] kept %zu of %zu transfers: %u shown pages differ (pages %u-%u, %u-%u)\n",
                                     replayed, interp.current.transfers.size(), differing, shown[0].begin, shown[0].end,
                                     shown[1].begin, shown[1].end);
                    if ((checks % 300u) == 0u)
                        std::fprintf(stderr, "[pgs-replay] %u checks, %u with shown pages differing\n", checks, failed);
                }
            }
            if (timing)
            {
                static double total = 0.0;
                static size_t bytes = 0;
                static uint32_t count = 0;
                total += std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - replayStart).count();
                bytes += interp.currentBytes;
                if (++count == 60u)
                {
                    std::fprintf(stderr, "[pgs-timing] replay %.2f ms, %zu KB per in-between frame\n", total / count,
                                 bytes / count / 1024u);
                    total = 0.0;
                    bytes = 0;
                    count = 0;
                }
            }
            // PGS_INTERP_REGCHECK=1: GS registers (64-bit words of RegisterState) that differ
            // after the in-between frame's packets from the real GS after the frame's own.
            static const bool regCheck = std::getenv("PGS_INTERP_REGCHECK") != nullptr;
            if (regCheck)
            {
                const auto *m = reinterpret_cast<const uint64_t *>(&mid.get_register_state());
                const auto *r = reinterpret_cast<const uint64_t *>(&interp.regsAtFlip); // end of the frame whose packets these are
                std::string diff;
                for (size_t w = 0; w < sizeof(RegisterState) / 8u; ++w)
                    if (m[w] != r[w])
                    {
                        char text[64];
                        std::snprintf(text, sizeof(text), " +%zx:%llx/%llx", w * 8u, (unsigned long long)m[w],
                                      (unsigned long long)r[w]);
                        diff += text;
                    }
                const long long ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                                         std::chrono::steady_clock::now().time_since_epoch())
                                         .count();
                std::fprintf(stderr, "[pgs-regs] ms=%lld transfers %zu%s\n", ms, between.size(),
                             diff.empty() ? " same" : diff.substr(0, 600).c_str());
            }
            std::memcpy(&mid.get_priv_register_state(), &gs->get_priv_register_state(),
                        sizeof(gs->get_priv_register_state()));
            mid.flush();
            // PGS_INTERP_VRAMDIFF=1 (with PGS_INTERP_REALMID=1, where both renderers have drawn
            // the same frame): the 8 KB GS pages (page = FBP, = TBP/32) that differ from the
            // real renderer's memory at that frame's end.
            static const bool vramDiff = std::getenv("PGS_INTERP_VRAMDIFF") != nullptr;
            if (vramDiff)
            {
                const auto *m = static_cast<const uint8_t *>(mid.map_vram_read(0, kVramBytes));
                std::string ranges;
                uint32_t differing = 0;
                int32_t start = -1;
                for (uint32_t page = 0; page <= kVramBytes / 8192u; ++page)
                {
                    const bool diff = page < kVramBytes / 8192u &&
                                      std::memcmp(m + page * 8192u, interp.vramAtFlip.data() + page * 8192u, 8192u) != 0;
                    differing += diff;
                    if (diff && start < 0)
                        start = int32_t(page);
                    else if (!diff && start >= 0)
                    {
                        ranges += " " + std::to_string(start) + (int32_t(page) - 1 > start ? "-" + std::to_string(page - 1) : "");
                        start = -1;
                    }
                }
                const long long ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                                         std::chrono::steady_clock::now().time_since_epoch())
                                         .count();
                std::fprintf(stderr, "[pgs-vram] ms=%lld pages differing %u:%s\n", ms, differing, ranges.substr(0, 400).c_str());
            }
            const auto replayDone = std::chrono::steady_clock::now();
            VSyncInfo midInfo = info;
            const double stamp = double(interp.flipVsync) + double(fraction) * double(vsyncCount - interp.flipVsync);
            submitScanout(withPostMid(mid, mid.vsync(midInfo), fraction), true, stamp);
            const auto end = std::chrono::steady_clock::now();
            auto ms = [](auto a, auto b) { return std::chrono::duration<double, std::milli>(b - a).count(); };
            midTiming.setup += ms(partStart, setupDone);
            midTiming.packets += ms(setupDone, packetsDone);
            midTiming.replay += ms(packetsDone, replayDone);
            midTiming.scanout += ms(replayDone, end);
            ++midTiming.mids;
        };
        if (interp.runtimeMids)
        {
            // The committed in-between frames in order of their fractions; drawn when all are valid
            // (an invalid one is a camera cut).
            bool allValid = !interp.midsCommitted.empty();
            for (const auto &m : interp.midsCommitted)
                allValid = allValid && m.valid;
            if (interp.frames >= 2u && interp.snapshots >= 2u && interval == 2u && allValid)
            {
                // PGS_INTERP_REALMID=1 (tests): the frame's own packets instead of the
                // in-between ones, drawn the same way (checks the snapshots it starts from).
                static const bool realMid = std::getenv("PGS_INTERP_REALMID") != nullptr;
                // PGS_INTERP_STREAMCHECK=1: PATH2/PATH3 of the in-between packets against the
                // real frame's (they are copied unchanged, so they should be identical).
                static const bool streamCheck = std::getenv("PGS_INTERP_STREAMCHECK") != nullptr;
                if (streamCheck)
                {
                    auto collect = [](const std::vector<gs_interp::Transfer> &list, uint32_t path, std::vector<uint8_t> &out)
                    {
                        out.clear();
                        for (const gs_interp::Transfer &t : list)
                            if (t.path == path)
                                out.insert(out.end(), t.data.begin(), t.data.end());
                    };
                    std::vector<uint8_t> m, r;
                    std::string text;
                    for (uint32_t path = 1; path <= 3u; ++path)
                    {
                        collect(interp.midsCommitted.front().transfers, path, m);
                        collect(interp.previous.transfers, path, r);
                        if (m != r)
                        {
                            size_t at = 0;
                            while (at < m.size() && at < r.size() && m[at] == r[at])
                                ++at;
                            text += " path" + std::to_string(path + 1) + " mid " + std::to_string(m.size()) + " real " +
                                    std::to_string(r.size()) + " first diff at " + std::to_string(at);
                        }
                    }
                    const long long ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                                             std::chrono::steady_clock::now().time_since_epoch())
                                             .count();
                    std::fprintf(stderr, "[pgs-stream] ms=%lld%s\n", ms, text.empty() ? " same" : text.c_str());
                }
                // PGS_INTERP_FBLOG=1: the displayed framebuffer against those the in-between
                // packets draw into (FRAME_1/2 writes, A+D).
                static const bool fbLog = std::getenv("PGS_INTERP_FBLOG") != nullptr;
                if (fbLog)
                {
                    std::map<uint32_t, uint32_t> drawn;
                    for (const gs_interp::Transfer &t : interp.midsCommitted.front().transfers)
                    {
                        const uint8_t *d = t.data.data();
                        const size_t bytes = t.data.size();
                        size_t at = 0;
                        while (at + 16u <= bytes)
                        {
                            uint64_t lo, hi;
                            std::memcpy(&lo, d + at, 8);
                            std::memcpy(&hi, d + at + 8, 8);
                            const uint32_t nloop = uint32_t(lo & 0x7FFFu), flg = uint32_t((lo >> 58) & 3u);
                            uint32_t nreg = uint32_t((lo >> 60) & 15u);
                            if (nreg == 0)
                                nreg = 16;
                            at += 16u;
                            if (flg != 0)
                            {
                                at += size_t(flg == 1 ? (uint64_t(nloop) * nreg + 1u) / 2u : nloop) * 16u;
                                continue;
                            }
                            for (uint32_t l = 0; l < nloop && at + 16u <= bytes; ++l)
                                for (uint32_t r = 0; r < nreg && at + 16u <= bytes; ++r, at += 16u)
                                    if (((hi >> (4u * r)) & 15u) == 0xEu)
                                    {
                                        uint64_t v, a;
                                        std::memcpy(&v, d + at, 8);
                                        std::memcpy(&a, d + at + 8, 8);
                                        if ((a & 0xFFu) == 0x4Cu || (a & 0xFFu) == 0x4Du)
                                            ++drawn[uint32_t(v & 0x1FFu)];
                                    }
                        }
                    }
                    const auto &priv = gs->get_priv_register_state();
                    std::string text;
                    for (const auto &[fbp, n] : drawn)
                        text += " " + std::to_string(fbp) + "x" + std::to_string(n);
                    const long long ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                                             std::chrono::steady_clock::now().time_since_epoch())
                                             .count();
                    std::fprintf(stderr, "[pgs-fb] ms=%lld display en1 %u fbp %u en2 %u fbp %u | drawn into%s\n", ms,
                                 uint32_t(priv.pmode.EN1), uint32_t(priv.dispfb1.FBP), uint32_t(priv.pmode.EN2),
                                 uint32_t(priv.dispfb2.FBP), text.c_str());
                }
                // PGS_INTERP_NO_MID=1 (tests): the in-between renderer is never used.
                static const bool noMid = std::getenv("PGS_INTERP_NO_MID") != nullptr;
                if (!noMid)
                {
                    // Several for one flip: each from the texture places' memory before the first.
                    const bool several = interp.midsCommitted.size() > 1u;
                    if (several)
                        interp.gs->save_animation_memo();
                    for (size_t k = 0; k < interp.midsCommitted.size(); ++k)
                    {
                        if (k > 0)
                            interp.gs->restore_animation_memo();
                        const auto &m = interp.midsCommitted[k];
                        drawMid(realMid ? interp.previous.transfers : m.transfers, m.fraction);
                    }
                    interp.gs->set_blend_texture_weight(0.5f);
                }
            }
        }
        else
        {
            gs_interp::analyze(interp.current);
            static const bool noMid = std::getenv("PGS_INTERP_NO_MID") != nullptr;
            if (!noMid && interp.frames >= 2u && interp.snapshots >= 2u && interval == 2u)
            {
                gs_interp::Stats stats;
                const std::vector<gs_interp::Transfer> between =
                    gs_interp::interpolate(interp.older, interp.previous, 0.5f, &stats);
                if (!stats.cut)
                    drawMid(between, 0.5f);
            }
        }
        const auto realStart = std::chrono::steady_clock::now();
        submitScanout(withPost(result));
        midTiming.realOut += msSince(realStart);

        interp.midIncoming.clear();
        interp.midsCommitted.clear();
        interp.flipVsync = vsyncCount;
        {
            static const bool timingLog = std::getenv("PGS_INTERP_TIMING") != nullptr;
            const uint32_t made = midTiming.mids - midsBefore;
            if (made)
            {
                midTiming.flip += std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - vsyncStart).count();
                ++midTiming.flips;
            }
            if (midTiming.flips >= 240u && (timingLog || made > 1u))
            {
                const double m = double(std::max(midTiming.mids, 1u)), f = double(midTiming.flips);
                std::fprintf(stderr,
                             "[pgs] in-between frames: %.1f per flip; each: set-up %.2f ms, packets %.2f ms, replay %.2f ms, "
                             "scan-out %.2f ms; flips with them %.2f ms\n",
                             m / f, midTiming.setup / m, midTiming.packets / m, midTiming.replay / m, midTiming.scanout / m,
                             midTiming.flip / f);
                std::fprintf(stderr,
                             "[pgs] per flip: real packets %.2f ms, flip records %.2f ms, GS VSyncs %.2f ms, snapshots %.2f ms, "
                             "real scan-out %.2f ms, publishing %.2f ms; replayed %.1f of %.1f transfers\n",
                             midTiming.transfers / f, midTiming.flipRecords / f, midTiming.gsVsync / f, midTiming.snapshot / f,
                             midTiming.realOut / f, midTiming.publish / f, double(midTiming.replayKept) / f,
                             double(midTiming.replayTotal) / f);
                midTiming = {};
            }
        }

        interp.older = std::move(interp.previous);
        interp.previous = std::move(interp.current);
        interp.current = {};
        interp.currentBytes = 0;
        interp.frames = std::min(interp.frames + 1u, 2u);
        ++interp.flips;
        interp.lastDisplay = display;
        interp.vsyncsSinceFlip = 0;
        const auto snapshotStart = std::chrono::steady_clock::now();
        // GS memory at this flip: what the packets gathered until the next one draw on.
        std::swap(interp.vramAtPreviousFlip, interp.vramAtFlip);
        interp.regsAtPreviousFlip = interp.regsAtFlip;
        // PGS_INTERP_NO_SNAPSHOT=1 (tests): the real renderer's memory is not read at flips
        // (in-between frames then start from stale memory).
        static const bool noSnapshot = std::getenv("PGS_INTERP_NO_SNAPSHOT") != nullptr;
        if (!noSnapshot)
        {
            const void *vram = gs->map_vram_read(0, kVramBytes);
            std::memcpy(interp.vramAtFlip.data(), vram, kVramBytes);
        }
        if (textures)
        {
            std::swap(interp.shadowAtPreviousFlip, interp.shadowAtFlip);
            gs->read_texture_shadow(interp.shadowAtFlip);
        }
        interp.regsAtFlip = gs->get_register_state();
        dumpFlip();
        std::swap(interp.clutAtPreviousFlip, interp.clutAtFlip);
        if (!clutCopyDisabled() && !noSnapshot)
        {
            interp.clutAtFlip.resize(CLUTSize);
            gs->read_clut(interp.clutAtFlip.data());
        }
        for (uint32_t p = 0; p < 4u; ++p)
        {
            interp.pathsAtPreviousFlip[p] = interp.pathsAtFlip[p];
            interp.pathsAtFlip[p] = gs->get_gif_path(p);
        }
        {
            uint32_t got = 0, need = 0;
            interp.transferOpenAtPreviousFlip = interp.transferOpenAtFlip;
            interp.transferOpenAtFlip = gs->get_host_transfer_state(got, need);
        }
        interp.snapshots = std::min(interp.snapshots + 1u, 2u);
        midTiming.snapshot += msSince(snapshotStart);
    }

    void vsync(uint32_t field)
    {
        ++vsyncCount;
        const auto publishStart = std::chrono::steady_clock::now();
        publishPending(); // scanouts copied since the last VSync
        midTiming.publish += msSince(publishStart);
        VSyncInfo info = {};
        info.phase = field;
        info.dst_layout = VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
        info.dst_stage = VK_PIPELINE_STAGE_2_COPY_BIT;
        info.dst_access = VK_ACCESS_2_TRANSFER_READ_BIT;
        info.force_progressive = true;
        info.anti_blur = true;
        info.adapt_to_internal_horizontal_resolution = true;
        info.high_resolution_scanout = config.highResScanout != 0;
        const auto gsStart = std::chrono::steady_clock::now();
        gs->flush();
        ScanoutResult result = gs->vsync(info);
        midTiming.gsVsync += msSince(gsStart);

        static uint32_t s_logged = 0;
        if (s_logged < 8 || (s_logged % 600u) == 0u)
            std::fprintf(stderr, "[pgs] vsync %u: %s %ux%u\n", s_logged, result.image ? "image" : "no image",
                         result.image ? result.image->get_width() : 0u, result.image ? result.image->get_height() : 0u);
        ++s_logged;

        if (interp.enabled)
            interpVsync(result, info);
        else
        {
            captureFlip(result);
            submitScanout(withPost(result));
        }
    }

    // PGS_DUMP_FLIPS without frame interpolation (tests): at display flips, GS memory (depth)
    // and the scanout as shown (high resolution when super-sampling) of the same frame.
    void captureFlip(const ScanoutResult &result)
    {
        static const char *spec = std::getenv("PGS_DUMP_FLIPS");
        if (!spec || !result.image)
            return;
        const auto &priv = gs->get_priv_register_state();
        uint64_t dispfb = 0;
        std::memcpy(&dispfb, &priv.dispfb2, 8);
        static uint64_t lastDispfb = ~0ull;
        const bool flip = dispfb != lastDispfb;
        lastDispfb = dispfb;
        if (!flip)
            return;
        interp.vramAtFlip.resize(kVramBytes);
        std::memcpy(interp.vramAtFlip.data(), gs->map_vram_read(0, kVramBytes), kVramBytes);
        interp.regsAtFlip = gs->get_register_state();
        interp.priv.resize(11 * 16);
        std::memcpy(interp.priv.data() + 7 * 16, &priv.dispfb1, 8);
        std::memcpy(interp.priv.data() + 8 * 16, &priv.display1, 8);
        std::memcpy(interp.priv.data() + 9 * 16, &priv.dispfb2, 8);
        std::memcpy(interp.priv.data() + 10 * 16, &priv.display2, 8);
        const std::string written = dumpFlip();
        if (written.empty())
            return;

        // The scanout, copied now and waited for (tests only).
        const Image &image = *result.image;
        const uint32_t w = image.get_width(), h = image.get_height();
        BufferCreateInfo bufferInfo = {};
        bufferInfo.size = VkDeviceSize(w) * h * 4u;
        bufferInfo.usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT;
        bufferInfo.domain = BufferDomain::CachedHost;
        auto buffer = device->create_buffer(bufferInfo);
        auto cmd = device->request_command_buffer();
        cmd->copy_image_to_buffer(*buffer, image, 0, {}, {w, h, 1}, 0, 0, {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1});
        cmd->barrier(VK_PIPELINE_STAGE_2_COPY_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT, VK_PIPELINE_STAGE_2_HOST_BIT,
                     VK_ACCESS_2_HOST_READ_BIT);
        Vulkan::Fence fence;
        device->submit(cmd, &fence);
        fence->wait();
        const void *pixels = device->map_host_buffer(*buffer, MEMORY_ACCESS_READ_BIT);
        if (FILE *f = std::fopen((written + "_scanout.raw").c_str(), "wb"))
        {
            const uint32_t dims[2] = { w, h };
            std::fwrite(dims, sizeof(dims), 1, f);
            std::fwrite(pixels, 1, size_t(w) * h * 4u, f);
            std::fclose(f);
        }
        device->unmap_host_buffer(*buffer, MEMORY_ACCESS_READ_BIT);
    }

    // PGS_STREAM_RECORD=<file> (tests): the GS stream, to replay without the game (pgs_replay): a
    // snapshot of the GS at a display flip (kRecordSnapshot), then every record from that flip on
    // for PGS_STREAM_VSYNCS VSyncs (default 300). PGS_STREAM_TRIGGER=<file>: starts at the first
    // flip after that file appears (and deletes it); without it, at the first flip. A file name
    // with %u records a new numbered stream at each trigger (at most PGS_STREAM_MAX, default 8).
    static constexpr uint32_t kRecordSnapshot = 0x100;
    struct SnapshotHeader
    {
        uint32_t magic, version, vram, regs, priv, clut, paths, reserved;
    };
    static constexpr uint32_t kSnapshotMagic = 0x53534750; // "PGSS"
    struct StreamRecorder
    {
        std::FILE *file = nullptr;
        uint32_t vsyncsLeft = 0;
        uint32_t count = 0;
        bool done = false;
    } stream;

    void streamMaybeStart()
    {
        static const char *path = std::getenv("PGS_STREAM_RECORD");
        if (!path || !*path || stream.file || stream.done)
            return;
        if (const char *trigger = std::getenv("PGS_STREAM_TRIGGER"))
        {
            std::error_code ec;
            if (!std::filesystem::exists(trigger, ec))
                return;
            std::filesystem::remove(trigger, ec);
        }
        uint32_t got = 0, need = 0;
        if (gs->get_host_transfer_state(got, need))
            return; // an image transfer straddles this flip: the next one
        gs->flush();
        char name[1024];
        std::snprintf(name, sizeof(name), path, stream.count);
        std::FILE *f = std::fopen(name, "wb");
        if (!f)
        {
            stream.done = true;
            return;
        }
        ++stream.count;
        SnapshotHeader h = {kSnapshotMagic, 1u, uint32_t(kVramBytes), uint32_t(sizeof(RegisterState)),
                            uint32_t(sizeof(PrivRegisterState)), uint32_t(CLUTSize), uint32_t(4 * sizeof(GIFPath)), 0u};
        const uint32_t bytes = uint32_t(sizeof(h)) + h.vram + h.regs + h.priv + h.clut + h.paths;
        const PgsRecordHeader rec = {kRecordSnapshot, 0u, bytes, 0u};
        std::fwrite(&rec, sizeof(rec), 1, f);
        std::fwrite(&h, sizeof(h), 1, f);
        std::fwrite(gs->map_vram_read(0, kVramBytes), 1, kVramBytes, f);
        std::fwrite(&gs->get_register_state(), sizeof(RegisterState), 1, f);
        std::fwrite(&gs->get_priv_register_state(), sizeof(PrivRegisterState), 1, f);
        std::vector<uint8_t> clut(CLUTSize);
        gs->read_clut(clut.data());
        std::fwrite(clut.data(), 1, clut.size(), f);
        for (uint32_t p = 0; p < 4u; ++p)
            std::fwrite(&gs->get_gif_path(p), sizeof(GIFPath), 1, f);
        static const uint8_t zeros[16] = {};
        std::fwrite(zeros, 1, ((size_t(bytes) + 15u) & ~size_t(15u)) - bytes, f);
        stream.file = f;
        const char *n = std::getenv("PGS_STREAM_VSYNCS");
        stream.vsyncsLeft = n ? uint32_t(std::strtoul(n, nullptr, 10)) : 300u;
        std::fprintf(stderr, "[pgs] stream recording to %s (%u VSyncs)\n", name, stream.vsyncsLeft);
    }

    void streamWrite(const uint8_t *record, size_t bytes, bool vsync)
    {
        std::fwrite(record, 1, bytes, stream.file);
        if (vsync && --stream.vsyncsLeft == 0u)
        {
            std::fclose(stream.file);
            stream.file = nullptr;
            static const char *path = std::getenv("PGS_STREAM_RECORD");
            static const char *most = std::getenv("PGS_STREAM_MAX");
            stream.done = !std::strstr(path, "%u") || stream.count >= (most ? uint32_t(std::atoi(most)) : 8u);
            std::fprintf(stderr, "[pgs] stream recording done\n");
        }
    }

    void restoreSnapshot(const uint8_t *p, size_t bytes)
    {
        SnapshotHeader h;
        if (bytes < sizeof(h))
            return;
        std::memcpy(&h, p, sizeof(h));
        if (h.magic != kSnapshotMagic || h.vram != kVramBytes || h.regs != sizeof(RegisterState) ||
            h.priv != sizeof(PrivRegisterState) || h.clut != CLUTSize || h.paths != 4 * sizeof(GIFPath) ||
            bytes < sizeof(h) + h.vram + h.regs + h.priv + h.clut + h.paths)
        {
            std::fprintf(stderr, "[pgs] stream snapshot does not match this build\n");
            return;
        }
        p += sizeof(h);
        gs->flush();
        std::memcpy(gs->map_vram_write(0, kVramBytes), p, kVramBytes);
        gs->end_vram_write(0, kVramBytes);
        p += h.vram;
        std::memcpy(&gs->get_register_state(), p, h.regs);
        p += h.regs;
        std::memcpy(&gs->get_priv_register_state(), p, h.priv);
        p += h.priv;
        gs->write_clut(p);
        p += h.clut;
        gs->clobber_register_state();
        for (uint32_t i = 0; i < 4u; ++i)
            std::memcpy(&gs->get_gif_path(i), p + i * sizeof(GIFPath), sizeof(GIFPath));
        std::fprintf(stderr, "[pgs] stream snapshot restored\n");
    }

    void execute(const std::vector<uint8_t> &records)
    {
        size_t pos = 0;
        while (pos + sizeof(PgsRecordHeader) <= records.size())
        {
            const size_t recordStart = pos;
            PgsRecordHeader header;
            std::memcpy(&header, records.data() + pos, sizeof(header));
            pos += sizeof(header);
            const uint8_t *payload = records.data() + pos;
            if (header.bytes > records.size() - pos)
                break;
            pos += (size_t(header.bytes) + 15u) & ~size_t(15u);
            if (header.type == PGS_RECORD_FLIP && !stream.file)
                streamMaybeStart();
            if (stream.file)
                streamWrite(records.data() + recordStart, pos - recordStart, header.type == PGS_RECORD_VSYNC);
            switch (header.type)
            {
            case kRecordSnapshot:
                restoreSnapshot(payload, header.bytes);
                break;
            case PGS_RECORD_TRANSFER:
                if (header.value < 4u && header.bytes >= 16u)
                {
                    const uint32_t bytes = header.bytes & ~15u;
                    const auto transferStart = std::chrono::steady_clock::now();
                    gs->gif_transfer(header.value, payload, bytes);
                    // The real frames' packets are kept for the bridge's own matching, or for
                    // the diagnostics that compare with them.
                    static const bool keepReal = !replayDisabled() || std::getenv("PGS_INTERP_REALMID") != nullptr ||
                                                 std::getenv("PGS_INTERP_STREAMCHECK") != nullptr;
                    if (interp.enabled && (!interp.runtimeMids || keepReal))
                    {
                        // A frame this large is not a 30 fps game frame (loading, movies
                        // without flips): drop it instead of growing without bound.
                        if (interp.currentBytes > 64u * 1024u * 1024u)
                            resetInterp();
                        gs_interp::Transfer transfer;
                        transfer.path = header.value;
                        transfer.data.assign(payload, payload + bytes);
                        interp.current.transfers.push_back(std::move(transfer));
                        interp.currentBytes += bytes;
                    }
                    midTiming.transfers += msSince(transferStart);
                }
                break;
            case PGS_RECORD_PRIV_REGS:
                std::memcpy(&gs->get_priv_register_state(), payload,
                            std::min<size_t>(header.bytes, sizeof(gs->get_priv_register_state())));
                interp.priv.assign(payload, payload + header.bytes);
                break;
            case PGS_RECORD_INTERP:
                setInterp(header.value != 0);
                break;
            case PGS_RECORD_TEXTURES:
                setTextures(header.value != 0);
                break;
            case PGS_RECORD_POSTFX:
                post.set_mode(header.value & 0xffu, ((header.value >> 8) & 1u) != 0);
                lastFlipDispfb = ~0ull;
                std::fprintf(stderr, "[pgs] lighting pass %u (%s)\n", header.value & 0xffu,
                             (header.value >> 8) & 1u ? "widescreen" : "4:3");
                break;
            case PGS_RECORD_FLIP:
                if (header.bytes >= 16u)
                {
                    uint64_t dispfb, display;
                    std::memcpy(&dispfb, payload, 8);
                    std::memcpy(&display, payload + 8, 8);
                    flipExtra.assign(payload + 16, payload + header.bytes);
                    const auto flipStart = std::chrono::steady_clock::now();
                    flipRecorded(dispfb, display);
                    midTiming.flipRecords += msSince(flipStart);
                }
                break;
            case PGS_RECORD_MID_TRANSFER:
                if (interp.enabled && header.value < 4u && header.bytes >= 16u)
                {
                    gs_interp::Transfer transfer;
                    transfer.path = header.value;
                    transfer.data.assign(payload, payload + (header.bytes & ~15u));
                    interp.midIncoming.push_back(std::move(transfer));
                }
                break;
            case PGS_RECORD_MID_COMMIT:
                // value: bit 0 valid, bits 8-15 how far between the two frames in 1/256 (0: halfway).
                if (interp.enabled)
                {
                    interp.runtimeMids = true;
                    Interp::Mid m;
                    m.transfers = std::move(interp.midIncoming);
                    interp.midIncoming.clear();
                    m.valid = (header.value & 1u) != 0;
                    const uint32_t f = (header.value >> 8) & 0xFFu;
                    m.fraction = f ? float(f) / 256.0f : 0.5f;
                    interp.midsCommitted.push_back(std::move(m));
                }
                break;
            case PGS_RECORD_VSYNC:
                vsync(header.value);
                if (textures)
                    textures->next_frame();
                break;
            case PGS_RECORD_QUALITY:
            {
                const uint32_t rate = header.value & 0xFFu;
                config.superSampling = rate;
                applySuperSampling(*gs);
                if (interp.gs)
                    applySuperSampling(*interp.gs);
                resetInterp();
                config.highResScanout = (header.value >> 8) & 1u;
                break;
            }
            default:
                break;
            }
        }
    }

    // PS2X_PGS_STATS=1: every 10 s, the worker's busy share, its slowest block and
    // the longest gap between two VSyncs arriving from the game (bursty arrival or
    // a slow worker both make frames reach the window unevenly).
    struct TimingStats
    {
        std::chrono::steady_clock::time_point windowStart = std::chrono::steady_clock::now();
        std::chrono::steady_clock::time_point lastVsync{};
        double busy = 0.0, maxBlock = 0.0, maxGap = 0.0;
        uint32_t vsyncs = 0;
    } timing;

    void noteTiming(const Block &block, std::chrono::steady_clock::time_point busyStart)
    {
        static const bool enabled = [] { const char *e = std::getenv("PS2X_PGS_STATS"); return e && e[0] == '1'; }();
        if (!enabled)
            return;
        const auto now = std::chrono::steady_clock::now();
        const double busy = std::chrono::duration<double, std::milli>(now - busyStart).count();
        timing.busy += busy;
        timing.maxBlock = std::max(timing.maxBlock, busy);
        if (block.vsyncs)
        {
            if (timing.lastVsync.time_since_epoch().count() != 0)
                timing.maxGap = std::max(timing.maxGap,
                                         std::chrono::duration<double, std::milli>(busyStart - timing.lastVsync).count());
            timing.lastVsync = busyStart;
            timing.vsyncs += block.vsyncs;
        }
        const double window = std::chrono::duration<double, std::milli>(now - timing.windowStart).count();
        if (window >= 10000.0)
        {
            std::fprintf(stderr, "[pgs] stats: vsyncs=%.1f/s worker busy=%.0f%% slowest block=%.1f ms longest vsync gap=%.1f ms\n",
                         timing.vsyncs * 1000.0 / window, timing.busy * 100.0 / window, timing.maxBlock, timing.maxGap);
            timing = TimingStats{};
            timing.lastVsync = busyStart;
        }
    }

    void run()
    {
        const bool ok = init();
        {
            std::lock_guard<std::mutex> lock(mutex);
            initState = ok ? 1 : -1;
        }
        doneCv.notify_all();
        if (!ok)
        {
            shutdown();
            return;
        }
        if (!publishInline())
            publisher = std::thread([this] { publisherLoop(); });

        for (;;)
        {
            Block block;
            {
                std::unique_lock<std::mutex> lock(mutex);
                workCv.wait(lock, [&] { return quit || !queue.empty(); });
                if (queue.empty())
                    break;
                block = std::move(queue.front());
                queue.pop_front();
            }
            const auto busyStart = std::chrono::steady_clock::now();
            execute(block.records);
            if (block.vsyncs)
                savePipelineCache(false);
            noteTiming(block, busyStart);
            noteTextureStats();
            if (block.read)
            {
                if (isWhole(block.read->offset, block.read->bytes, 4u * 1024u * 1024u))
                {
                    if (const void *vram = gs->map_vram_read(block.read->offset, block.read->bytes))
                    {
                        std::memcpy(block.read->dst, vram, block.read->bytes);
                        block.read->ok = true;
                    }
                }
            }
            {
                std::lock_guard<std::mutex> lock(mutex);
                queuedVsyncs -= block.vsyncs;
                if (block.read)
                    block.read->done = true;
                if (spareRecords.size() < 4u)
                {
                    block.records.clear();
                    spareRecords.push_back(std::move(block.records));
                }
            }
            doneCv.notify_all();
        }
        shutdown();
    }

    void push(Block &&block, bool waitForRoom)
    {
        std::unique_lock<std::mutex> lock(mutex);
        if (waitForRoom)
        {
            const uint32_t limit = config.maxQueuedFrames ? config.maxQueuedFrames : 2u;
            doneCv.wait(lock, [&] { return queuedVsyncs < limit; });
        }
        queuedVsyncs += block.vsyncs;
        queue.push_back(std::move(block));
        lock.unlock();
        workCv.notify_one();
    }
};

#ifdef _WIN32
#define PGS_EXPORT __declspec(dllexport)
#else
#define PGS_EXPORT __attribute__((visibility("default")))
#endif

extern "C" PGS_EXPORT PgsBridge *pgsCreate(const PgsBridgeConfig *config)
{
    if (!config || config->apiVersion != PGS_BRIDGE_API_VERSION)
        return nullptr;
    auto *bridge = new PgsBridge;
    bridge->config = *config;
    bridge->worker = std::thread([bridge] { bridge->run(); });
    int state;
    {
        std::unique_lock<std::mutex> lock(bridge->mutex);
        bridge->doneCv.wait(lock, [&] { return bridge->initState != 0; });
        state = bridge->initState;
    }
    if (state < 0)
    {
        bridge->worker.join();
        delete bridge;
        return nullptr;
    }
    return bridge;
}

extern "C" PGS_EXPORT void pgsDestroy(PgsBridge *bridge)
{
    if (!bridge)
        return;
    {
        std::lock_guard<std::mutex> lock(bridge->mutex);
        bridge->quit = true;
    }
    bridge->workCv.notify_all();
    bridge->worker.join();
    delete bridge;
}

extern "C" PGS_EXPORT void pgsSubmit(PgsBridge *bridge, const void *records, size_t bytes)
{
    if (!bridge || !records || bytes == 0)
        return;
    Block block;
    {
        std::lock_guard<std::mutex> lock(bridge->mutex);
        auto &spare = bridge->spareRecords;
        if (!spare.empty())
        {
            auto largest = std::max_element(spare.begin(), spare.end(), [](const auto &a, const auto &b)
                                            { return a.capacity() < b.capacity(); });
            block.records = std::move(*largest);
            spare.erase(largest);
        }
    }
    block.records.assign(static_cast<const uint8_t *>(records), static_cast<const uint8_t *>(records) + bytes);
    for (size_t pos = 0; pos + sizeof(PgsRecordHeader) <= bytes;)
    {
        PgsRecordHeader header;
        std::memcpy(&header, block.records.data() + pos, sizeof(header));
        if (header.type == PGS_RECORD_VSYNC)
            ++block.vsyncs;
        pos += sizeof(header) + ((size_t(header.bytes) + 15u) & ~size_t(15u));
    }
    const bool hasVsync = block.vsyncs != 0;
    bridge->push(std::move(block), hasVsync);
}

extern "C" PGS_EXPORT int pgsCopyFrame(PgsBridge *bridge, uint8_t *dst, size_t capacity, uint32_t *width,
                                                  uint32_t *height, uint64_t *serial)
{
    if (!bridge)
        return 0;
    std::lock_guard<std::mutex> lock(bridge->frameMutex);
    const PgsBridge::Frame &frame = bridge->frameAt(bridge->frameSerial);
    if (width)
        *width = frame.width;
    if (height)
        *height = frame.height;
    if (serial && *serial == bridge->frameSerial)
        return 0;
    if (dst)
    {
        if (capacity < frame.pixels.size())
            return 0;
        if (!frame.pixels.empty())
            std::memcpy(dst, frame.pixels.data(), frame.pixels.size());
        if (serial)
            *serial = bridge->frameSerial;
    }
    return 1;
}

extern "C" PGS_EXPORT const uint8_t *pgsLockFrame(PgsBridge *bridge, uint32_t *width, uint32_t *height,
                                                             uint64_t *serial)
{
    if (!bridge)
        return nullptr;
    bridge->frameMutex.lock();
    const PgsBridge::Frame &frame = bridge->frameAt(bridge->frameSerial);
    if (width)
        *width = frame.width;
    if (height)
        *height = frame.height;
    if (serial)
        *serial = bridge->frameSerial;
    return frame.pixels.empty() ? nullptr : frame.pixels.data();
}

extern "C" PGS_EXPORT const uint8_t *pgsLockFrameAfter(PgsBridge *bridge, uint64_t shown, uint32_t steps,
                                                                  uint32_t *width, uint32_t *height, uint64_t *serial,
                                                                  uint64_t *newest)
{
    if (!bridge)
        return nullptr;
    bridge->frameMutex.lock();
    const uint64_t latest = bridge->frameSerial;
    uint64_t target = std::min(shown + steps, latest);
    // Keep within the frames still held, and at most two behind the newest.
    if (latest >= PgsBridge::kFrameRing && target <= latest - PgsBridge::kFrameRing)
        target = latest - PgsBridge::kFrameRing + 1;
    if (latest - target > 2)
        target = latest - 2;
    const PgsBridge::Frame &frame = bridge->frameAt(target);
    if (width)
        *width = frame.width;
    if (height)
        *height = frame.height;
    if (serial)
        *serial = target;
    if (newest)
        *newest = latest;
    return frame.pixels.empty() ? nullptr : frame.pixels.data();
}

// Pacing by time (120 fps in-between frames): from the scanout <shown>, steps on through those after
// it while <*due> (VSyncs of screen time owed since <shown> went up) covers the time each one before
// them is due on screen (the next one's stamp minus its own), taking that from <*due>; at most
// <maxSteps> of them (0: any). Never more than <maxLag> VSyncs behind the newest (older ones are
// skipped, <*due> starts over), and within
// the scanouts still held. Locks the scanout chosen like pgsLockFrame (pair with pgsUnlockFrame);
// *serial is its serial, *newest the newest's, *waiting 1 when the next one is not there yet
// (none after it, or due later than <*due> covers: 0 then).
extern "C" PGS_EXPORT const uint8_t *pgsLockFrameTimed(PgsBridge *bridge, uint64_t shown, double *due, double maxLag,
                                                                  uint32_t maxSteps, uint32_t *width, uint32_t *height,
                                                                  uint64_t *serial, uint64_t *newest, int *waiting)
{
    if (!bridge)
        return nullptr;
    bridge->frameMutex.lock();
    const uint64_t latest = bridge->frameSerial;
    uint64_t target = std::min(shown, latest);
    const uint64_t oldest = latest >= PgsBridge::kFrameRing ? latest - PgsBridge::kFrameRing + 1u : 0u;
    if (target < oldest)
        target = oldest;
    double owed = due ? *due : 0.0;
    // Far behind the newest (a stall): catch up. Half a field inside the limit, and the one caught up
    // to already half its turn into it (on screen one refresh at 120 Hz). Before, it stopped right at
    // the limit with nothing owed, so it stayed on screen two refreshes: the one skipped was given
    // back at once, the lag stayed at the limit, and every game frame skipped its first in-between
    // frame and held the next twice as long (F9 20261203-111705: things shook as the camera moved).
    // PGS_PACING_OLD_CATCHUP=1 (A/B tests): as before.
    if (latest > target && bridge->frameAt(latest).stamp - bridge->frameAt(target).stamp > maxLag)
    {
        static const bool oldCatchUp = std::getenv("PGS_PACING_OLD_CATCHUP") != nullptr;
        const double land = oldCatchUp ? maxLag : std::max(0.0, maxLag - 0.5);
        while (target < latest && bridge->frameAt(latest).stamp - bridge->frameAt(target).stamp > land)
            ++target;
        owed = !oldCatchUp && target < latest
                   ? 0.5 * std::max(0.0, bridge->frameAt(target + 1u).stamp - bridge->frameAt(target).stamp)
                   : 0.0;
    }
    else
    {
        for (uint32_t steps = 0; target < latest && (maxSteps == 0u || steps < maxSteps); ++steps)
        {
            const double turn = std::max(0.0, bridge->frameAt(target + 1u).stamp - bridge->frameAt(target).stamp);
            if (owed + 1e-6 < turn)
                break;
            owed -= turn;
            ++target;
        }
    }
    if (due)
        *due = owed;
    if (waiting)
        *waiting = target >= latest ? 1 : 0;
    const PgsBridge::Frame &frame = bridge->frameAt(target);
    if (width)
        *width = frame.width;
    if (height)
        *height = frame.height;
    if (serial)
        *serial = target;
    if (newest)
        *newest = latest;
    return frame.pixels.empty() ? nullptr : frame.pixels.data();
}

// 1 when the scanout with this serial is an in-between frame. For the frame locked with
// pgsLockFrame(After): call it before pgsUnlockFrame (it takes no lock).
extern "C" PGS_EXPORT int pgsFrameInterpolated(PgsBridge *bridge, uint64_t serial)
{
    if (!bridge)
        return 0;
    if (serial == 0 || serial > bridge->frameSerial || bridge->frameSerial - serial >= PgsBridge::kFrameRing)
        return 0;
    return bridge->frameAt(serial).interpolated ? 1 : 0;
}

extern "C" PGS_EXPORT void pgsUnlockFrame(PgsBridge *bridge)
{
    if (bridge)
        bridge->frameMutex.unlock();
}

extern "C" PGS_EXPORT int pgsReadVram(PgsBridge *bridge, void *dst, size_t offset, size_t bytes)
{
    if (!bridge || !dst || bytes == 0)
        return 0;
    VramRead read;
    read.dst = dst;
    read.offset = offset;
    read.bytes = bytes;
    Block block;
    block.read = &read;
    bridge->push(std::move(block), false);
    std::unique_lock<std::mutex> lock(bridge->mutex);
    bridge->doneCv.wait(lock, [&] { return read.done; });
    return read.ok ? 1 : 0;
}
