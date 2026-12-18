// gsinterp: offline test bench for geometric frame interpolation (gs_frame_interp).
// Replays a recorded GS stream (PS2X_GS_RECORD) through paraLLEl-GS, splits it
// into game frames at display flips, builds the frame halfway between each pair
// of 30 fps frames on a second GS instance and writes real and in-between frames
// as PNGs for a range of game frames, with per-frame interpolation statistics.
//
// Usage: gsinterp <stream> <output dir> <first game frame> <frame count>
#include "gs_interface.hpp"
#include "context.hpp"
#include "device.hpp"
#include "gs_frame_interp.hpp"

#define STB_IMAGE_WRITE_IMPLEMENTATION
#include "stb_image_write.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>
#include <vector>

using namespace ParallelGS;
using namespace Vulkan;

static bool savePng(Device &device, const ScanoutResult &result, const std::string &path)
{
    if (!result.image)
        return false;
    BufferHandle readback;
    {
        auto cmd = device.request_command_buffer();
        cmd->image_barrier(*result.image, VK_IMAGE_LAYOUT_READ_ONLY_OPTIMAL, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
                           VK_PIPELINE_STAGE_2_FRAGMENT_SHADER_BIT, 0, VK_PIPELINE_STAGE_2_COPY_BIT,
                           VK_ACCESS_2_TRANSFER_READ_BIT);
        BufferCreateInfo info = {};
        info.size = result.image->get_width() * result.image->get_height() * sizeof(uint32_t);
        info.usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT;
        info.domain = BufferDomain::CachedHost;
        readback = device.create_buffer(info);
        cmd->copy_image_to_buffer(*readback, *result.image, 0, {},
                                  {result.image->get_width(), result.image->get_height(), 1}, 0, 0,
                                  {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1});
        cmd->image_barrier(*result.image, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, VK_IMAGE_LAYOUT_READ_ONLY_OPTIMAL,
                           VK_PIPELINE_STAGE_2_COPY_BIT, 0, VK_PIPELINE_STAGE_2_FRAGMENT_SHADER_BIT,
                           VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);
        cmd->barrier(VK_PIPELINE_STAGE_2_COPY_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT, VK_PIPELINE_STAGE_2_HOST_BIT,
                     VK_ACCESS_2_HOST_READ_BIT);
        Fence fence;
        device.submit(cmd, &fence);
        fence->wait();
    }
    const int w = int(result.image->get_width()), h = int(result.image->get_height());
    auto *pixels = static_cast<uint8_t *>(device.map_host_buffer(*readback, MEMORY_ACCESS_READ_BIT));
    for (int i = 0; i < w * h; ++i)
        pixels[i * 4 + 3] = 0xFF;
    const bool ok = stbi_write_png(path.c_str(), w, h, 4, pixels, w * 4) != 0;
    device.unmap_host_buffer(*readback, MEMORY_ACCESS_READ_BIT);
    return ok;
}

static VSyncInfo vsyncInfo(uint32_t field)
{
    VSyncInfo vsync = {};
    vsync.phase = field;
    vsync.dst_layout = VK_IMAGE_LAYOUT_READ_ONLY_OPTIMAL;
    vsync.dst_stage = VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT;
    vsync.dst_access = VK_ACCESS_2_SHADER_SAMPLED_READ_BIT;
    vsync.adapt_to_internal_horizontal_resolution = true;
    vsync.force_progressive = true;
    vsync.anti_blur = true;
    return vsync;
}

int main(int argc, char **argv)
{
    if (argc < 5)
    {
        std::fprintf(stderr, "usage: gsinterp <stream> <output dir> <first game frame> <frame count>\n");
        return EXIT_FAILURE;
    }
    const std::string outDir = argv[2];
    const uint32_t first = uint32_t(std::atoi(argv[3]));
    const uint32_t count = uint32_t(std::atoi(argv[4]));

    std::FILE *file = std::fopen(argv[1], "rb");
    if (!file)
        return EXIT_FAILURE;

    if (!Context::init_loader(nullptr))
        return EXIT_FAILURE;
    Context ctx;
    ctx.set_num_thread_indices(1);
    if (!ctx.init_instance_and_device(nullptr, 0, nullptr, 0,
                                      CONTEXT_CREATION_ENABLE_PUSH_DESCRIPTOR_BIT |
                                          CONTEXT_CREATION_ENABLE_DESCRIPTOR_HEAP_BIT |
                                          CONTEXT_CREATION_ENABLE_DESCRIPTOR_BUFFER_BIT))
        return EXIT_FAILURE;
    Device device;
    device.set_context(ctx);
    device.init_frame_contexts(4);

    GSOptions opts = {};
    GSInterface real, mid;
    if (!real.init(&device, opts) || !mid.init(&device, opts))
        return EXIT_FAILURE;
    constexpr size_t kVram = 4u * 1024u * 1024u;

    std::vector<uint8_t> priv(sizeof(PrivRegisterState));
    std::vector<uint8_t> vramAtFrameStart(kVram);
    RegisterState regsAtFrameStart = real.get_register_state();
    uint64_t lastDisplay = ~0ull;
    uint32_t vsyncsInFrame = 0, gameFrame = 0, vsyncCount = 0;
    gs_interp::Frame previous, current;
    bool havePrevious = false;
    std::vector<uint8_t> buffer;

    for (;;)
    {
        int type = std::fgetc(file);
        if (type == EOF)
            break;
        if (type == 0)
        {
            const int path = std::fgetc(file);
            uint32_t size = 0;
            if (std::fread(&size, 4, 1, file) != 1)
                break;
            gs_interp::Transfer transfer;
            transfer.path = uint32_t(path);
            transfer.data.resize(size);
            if (std::fread(transfer.data.data(), 1, size, file) != size)
                break;
            real.gif_transfer(transfer.path, transfer.data.data(), size);
            current.transfers.push_back(std::move(transfer));
        }
        else if (type == 3)
        {
            if (std::fread(priv.data(), 1, priv.size(), file) != priv.size())
                break;
            std::memcpy(&real.get_priv_register_state(), priv.data(), priv.size());
        }
        else if (type == 1)
        {
            const uint32_t field = uint32_t(std::fgetc(file));
            ++vsyncCount;
            ++vsyncsInFrame;
            real.flush();
            ScanoutResult scan = real.vsync(vsyncInfo(field));
            uint64_t dispfb1, dispfb2;
            std::memcpy(&dispfb1, priv.data() + 7 * 16, 8);
            std::memcpy(&dispfb2, priv.data() + 9 * 16, 8);
            const uint64_t display = (dispfb1 & 0x1FFu) | ((dispfb2 & 0x1FFu) << 16);
            if (display == lastDisplay)
                continue;
            // Flip: `current` holds everything drawn for the frame now shown.
            lastDisplay = display;
            const bool inRange = gameFrame >= first && gameFrame < first + count;
            if (inRange)
            {
                char name[512];
                std::snprintf(name, sizeof(name), "%s/f%05u_b_real.png", outDir.c_str(), gameFrame);
                savePng(device, scan, name);
            }
            if (havePrevious)
            {
                gs_interp::analyze(current);
                gs_interp::Stats stats;
                const std::vector<gs_interp::Transfer> between = gs_interp::interpolate(previous, current, 0.5f, &stats);
                if (inRange || (gameFrame % 100u) == 0u)
                    std::printf("frame %u (vsync %u, %u vsyncs): packets %u matched %u moved %u vertices %llu moved %llu%s\n",
                                gameFrame, vsyncCount, vsyncsInFrame, stats.packets, stats.matched, stats.interpolated,
                                (unsigned long long)stats.vertices, (unsigned long long)stats.movedVertices,
                                stats.cut ? " CUT" : "");
                if (inRange)
                {
                    // Render the in-between frame from GS memory as it was before this frame was drawn.
                    void *vram = mid.map_vram_write(0, kVram);
                    std::memcpy(vram, vramAtFrameStart.data(), kVram);
                    mid.end_vram_write(0, kVram);
                    mid.get_register_state() = regsAtFrameStart;
                    mid.clobber_register_state();
                    for (const auto &t : between)
                        mid.gif_transfer(t.path, t.data.data(), t.data.size());
                    std::memcpy(&mid.get_priv_register_state(), priv.data(), priv.size());
                    mid.flush();
                    ScanoutResult midScan = mid.vsync(vsyncInfo(field));
                    char name[512];
                    std::snprintf(name, sizeof(name), "%s/f%05u_a_mid.png", outDir.c_str(), gameFrame);
                    savePng(device, midScan, name);
                }
            }
            else
            {
                gs_interp::analyze(current);
            }
            previous = std::move(current);
            current = {};
            havePrevious = true;
            vsyncsInFrame = 0;
            ++gameFrame;
            if (gameFrame >= first + count && first + count > 0)
                break;
            // GS state the next frame starts from (only needed in range).
            if (gameFrame >= first && gameFrame < first + count)
            {
                const void *vram = real.map_vram_read(0, kVram);
                std::memcpy(vramAtFrameStart.data(), vram, kVram);
                regsAtFrameStart = real.get_register_state();
            }
        }
        else
        {
            std::fprintf(stderr, "unknown record %d\n", type);
            break;
        }
    }
    real.flush();
    mid.flush();
    device.wait_idle();
    std::printf("%u game frames, %u vsyncs\n", gameFrame, vsyncCount);
    return EXIT_SUCCESS;
}
