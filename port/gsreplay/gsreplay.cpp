// gsreplay: replays a GS stream recorded by the runtime (PS2X_GS_RECORD, the
// paraLLEl-GS raw dump format) through paraLLEl-GS and writes every Nth
// scanout as a PNG, timing the replay.
//
// Usage: gsreplay <stream> <output dir> [every N frames=60] [super-sampling 1|2|4|8|16=1] [max frames=0 (all)]
#include "gs_interface.hpp"
#include "gs_dump_parser.hpp"
#include "context.hpp"
#include "device.hpp"

#define STB_IMAGE_WRITE_IMPLEMENTATION
#include "stb_image_write.h"

#include <chrono>
#include <cstdio>
#include <cstdlib>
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
        device.submit(cmd);
        device.wait_idle();
    }
    const int w = int(result.image->get_width()), h = int(result.image->get_height());
    auto *pixels = static_cast<uint8_t *>(device.map_host_buffer(*readback, MEMORY_ACCESS_READ_BIT));
    for (int i = 0; i < w * h; ++i)
        pixels[i * 4 + 3] = 0xFF;
    const bool ok = stbi_write_png(path.c_str(), w, h, 4, pixels, w * 4) != 0;
    device.unmap_host_buffer(*readback, MEMORY_ACCESS_READ_BIT);
    return ok;
}

int main(int argc, char **argv)
{
    if (argc < 3)
    {
        std::fprintf(stderr, "usage: gsreplay <stream> <output dir> [every N frames] [super-sampling] [max frames]\n");
        return EXIT_FAILURE;
    }
    const std::string streamPath = argv[1], outDir = argv[2];
    const unsigned every = argc > 3 ? unsigned(std::atoi(argv[3])) : 60u;
    const unsigned ssaa = argc > 4 ? unsigned(std::atoi(argv[4])) : 1u;
    const unsigned maxFrames = argc > 5 ? unsigned(std::atoi(argv[5])) : 0u;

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
    std::printf("device: %s\n", device.get_gpu_properties().deviceName);

    GSInterface iface;
    GSOptions opts = {};
    switch (ssaa)
    {
    case 2: opts.super_sampling = SuperSampling::X2; break;
    case 4: opts.super_sampling = SuperSampling::X4; break;
    case 8: opts.super_sampling = SuperSampling::X8; break;
    case 16: opts.super_sampling = SuperSampling::X16; break;
    default: opts.super_sampling = SuperSampling::X1; break;
    }
    if (!iface.init(&device, opts))
        return EXIT_FAILURE;

    GSDumpParser parser;
    if (!parser.open_raw(streamPath.c_str(), opts.vram_size, &iface))
    {
        std::fprintf(stderr, "cannot open %s\n", streamPath.c_str());
        return EXIT_FAILURE;
    }

    const auto start = std::chrono::steady_clock::now();
    unsigned frames = 0, saved = 0;
    while (parser.iterate_until_vsync(false, false))
    {
        ScanoutResult result = parser.consume_vsync_result();
        if ((frames % 30u) == 0u)
        {
            const double t = std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
            std::printf("frame %u t=%.1fs image=%ux%u\n", frames, t, result.image ? result.image->get_width() : 0u,
                        result.image ? result.image->get_height() : 0u);
            std::fflush(stdout);
        }
        if (every && (frames % every) == 0u)
        {
            char name[512];
            std::snprintf(name, sizeof(name), "%s/frame_%05u.png", outDir.c_str(), frames);
            if (savePng(device, result, name))
                ++saved;
        }
        ++frames;
        if (maxFrames && frames >= maxFrames)
            break;
    }
    // Device::wait_idle blocks while a command buffer is still open in the GS.
    iface.flush();
    device.wait_idle();
    const double seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
    std::printf("%u frames in %.1f s (%.1f fps incl. parsing and %u PNG saves), ssaa x%u\n", frames, seconds,
                frames / seconds, saved, ssaa);
    return EXIT_SUCCESS;
}
