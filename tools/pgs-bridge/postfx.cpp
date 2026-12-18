// Lighting/post-processing pass of ps2x_pgs (see postfx.hpp).
#include "postfx.hpp"
#include "postfx_shaders.hpp"
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <utility>
#include <vector>

using namespace Vulkan;
using namespace ParallelGS;

struct PostFx::Params
{
	uint32_t native[4];
	int32_t circuit[4];
	uint32_t vram[4];
	uint32_t vram2[4];
	float camera[4];
	float ao[4];
	float light[4];
	float tone[4];
	uint32_t debug[4];
};

namespace
{
constexpr unsigned ParamsBinding = 10;

void compute_barrier(CommandBuffer &cmd)
{
	cmd.barrier(VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT,
	            VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT,
	            VK_ACCESS_2_SHADER_SAMPLED_READ_BIT | VK_ACCESS_2_SHADER_STORAGE_READ_BIT |
	                VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT);
}

uint32_t groups(uint32_t n)
{
	return (n + 7u) / 8u;
}
}

bool PostFx::init(Device *device_)
{
	device = device_;
	ResourceLayout layout;
	shaders = PostFxShaders::Shaders<>(*device, layout, 0);
	BufferCreateInfo info = {};
	info.size = 64;
	info.usage = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT;
	// Host-visible so PGS_POSTFX_LOG=1 can print it.
	info.domain = BufferDomain::CachedHost;
	stats = device->create_buffer(info);
	return shaders.composite != nullptr;
}

void PostFx::set_mode(uint32_t mode_, bool widescreen_)
{
	mode = std::min<uint32_t>(mode_, 2u);
	widescreen = widescreen_;
}

ImageHandle PostFx::storage_image(uint32_t width, uint32_t height, VkFormat format, const char *name)
{
	ImageCreateInfo info = ImageCreateInfo::immutable_2d_image(std::max(width, 1u), std::max(height, 1u), format);
	info.usage = VK_IMAGE_USAGE_STORAGE_BIT | VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT;
	info.initial_layout = VK_IMAGE_LAYOUT_GENERAL;
	info.layout = ImageLayout::General;
	ImageHandle image = device->create_image(info);
	if (image)
		device->set_name(*image, name);
	return image;
}

void PostFx::fill_params(Params &p, const Frame &frame, const ScanoutResult *result) const
{
	p = {};
	p.native[0] = frame.width;
	p.native[1] = frame.height;
	p.vram[0] = frame.fb_base;
	p.vram[1] = frame.fb_stride;
	p.vram[2] = frame.fb_psm;
	p.vram[3] = frame.z_base;
	p.vram2[0] = frame.z_psm;
	p.vram2[1] = frame.dbx;
	p.vram2[2] = frame.dby;
	p.vram2[3] = 4u * 1024u * 1024u - 1u;
	p.camera[0] = std::tan(50.0f * 3.14159265f / 360.0f); // vertical field of view (estimate)
	p.camera[1] = widescreen ? 16.0f / 9.0f : 4.0f / 3.0f;
	p.camera[2] = 1.0e6f;                                    // view depth = scale / GS Z
	p.camera[3] = 1.0f;
	if (result)
	{
		const auto &c = result->circuits[1].enabled ? result->circuits[1] : result->circuits[0];
		p.native[2] = result->image->get_width();
		p.native[3] = result->image->get_height();
		p.circuit[0] = c.x;
		p.circuit[1] = c.y;
		p.circuit[2] = int32_t(c.width);
		p.circuit[3] = int32_t(c.height);
		p.camera[3] = float(std::max<uint32_t>(result->scanout_scale, 1u));
	}

	const bool strong = mode >= 2;
	p.ao[0] = 1.4f;                        // radius (scene units)
	p.ao[1] = strong ? 1.6f : 1.0f;        // strength
	p.ao[2] = strong ? 0.25f : 0.35f;      // darkest allowed
	p.ao[3] = 24.0f;                       // samples
	p.light[0] = strong ? 8.0f : 5.0f;     // light shafts
	p.light[1] = 0.1f;                     // shaft threshold
	p.light[2] = strong ? 0.3f : 0.18f;    // bloom
	p.light[3] = 0.85f;                    // bloom threshold
	p.tone[0] = 0.3f;                      // HDR expansion
	p.tone[1] = 0.8f;                      // highlight shoulder
	p.tone[2] = 0.015f;                    // haze density
	p.tone[3] = 0.18f;                     // haze maximum
	// PGS_POSTFX_DEBUG=<n> (tests): shows a layer (1 AO, 2 shafts, 3 depth, 4 2D mask, 5 bloom,
	// 6 shaft source conditions, 7 shaft source).
	static const uint32_t debug_view = [] { const char *e = getenv("PGS_POSTFX_DEBUG"); return e ? uint32_t(atoi(e)) : 0u; }();
	p.debug[0] = debug_view;

	// PGS_POSTFX_TUNE_FILE=<path> (tuning): "key=value" lines read about once a second, applied
	// over the mode's values while running (debug, ao_radius, ao_strength, ao_min, rays,
	// ray_threshold, bloom, bloom_threshold, expand, shoulder, haze, haze_max, fov).
	static const char *tune_file = getenv("PGS_POSTFX_TUNE_FILE");
	static std::vector<std::pair<std::string, float>> tune;
	static uint32_t calls = 0;
	if (tune_file && (calls++ % 60u) == 0u)
	{
		tune.clear();
		if (FILE *f = fopen(tune_file, "r"))
		{
			char key[64];
			float value;
			while (fscanf(f, " %63[^=]=%f", key, &value) == 2)
				tune.emplace_back(key, value);
			fclose(f);
		}
	}
	for (const auto &t : tune)
	{
		const std::string &k = t.first;
		const float v = t.second;
		if (k == "debug") p.debug[0] = uint32_t(v);
		else if (k == "debug_gain") memcpy(&p.debug[1], &v, sizeof(v));
		else if (k == "ao_radius") p.ao[0] = v;
		else if (k == "ao_strength") p.ao[1] = v;
		else if (k == "ao_min") p.ao[2] = v;
		else if (k == "rays") p.light[0] = v;
		else if (k == "ray_threshold") p.light[1] = v;
		else if (k == "bloom") p.light[2] = v;
		else if (k == "bloom_threshold") p.light[3] = v;
		else if (k == "expand") p.tone[0] = v;
		else if (k == "shoulder") p.tone[1] = v;
		else if (k == "haze") p.tone[2] = v;
		else if (k == "haze_max") p.tone[3] = v;
		else if (k == "fov") p.camera[0] = std::tan(v * 3.14159265f / 360.0f);
	}
}

void PostFx::bind_params(CommandBuffer &cmd, const Params &p) const
{
	*cmd.allocate_typed_constant_data<Params>(0, ParamsBinding, 1) = p;
}

void PostFx::capture(GSInterface &gs, uint64_t dispfb, uint64_t display, Frame &frame)
{
	frame.valid = false;
	if (!active() || !device)
		return;

	const uint32_t fbp = uint32_t(dispfb & 0x1ffu);
	const uint32_t fbw = uint32_t((dispfb >> 9) & 0x3fu);
	const uint32_t psm = uint32_t((dispfb >> 15) & 0x1fu);
	const uint32_t dbx = uint32_t((dispfb >> 32) & 0x7ffu);
	const uint32_t dby = uint32_t((dispfb >> 43) & 0x7ffu);
	const uint32_t magh = uint32_t((display >> 23) & 0xfu) + 1u;
	const uint32_t dw = uint32_t((display >> 32) & 0xfffu) + 1u;
	const uint32_t dh = uint32_t((display >> 44) & 0x7ffu) + 1u;
	const uint32_t width = dw / magh;
	const uint32_t height = dh;
	if (!fbw || width < 64 || height < 64 || width > 2048 || height > 2048)
		return;
	if (psm != PSMCT32 && psm != PSMCT24 && psm != PSMCT16 && psm != PSMCT16S)
		return;

	const auto &zbuf = gs.get_register_state().ctx[0].zbuf.desc;
	frame.fbp = fbp;
	frame.fb_base = fbp * 32u;
	frame.fb_stride = fbw;
	frame.fb_psm = psm;
	frame.z_base = uint32_t(zbuf.ZBP) * 32u;
	frame.z_psm = uint32_t(zbuf.PSM) | 0x30u;
	frame.dbx = dbx;
	frame.dby = dby;
	if (frame.width != width || frame.height != height || !frame.depth)
	{
		frame.width = width;
		frame.height = height;
		frame.depth = storage_image(width, height, VK_FORMAT_R32_SFLOAT, "postfx-depth");
		frame.flat = storage_image(width, height, VK_FORMAT_R8_UNORM, "postfx-flat");
		frame.ao = storage_image(width, height, VK_FORMAT_R8_UNORM, "postfx-ao");
		frame.ao_tmp = storage_image(width, height, VK_FORMAT_R8_UNORM, "postfx-ao-tmp");
	}
	if (!frame.depth || !frame.flat || !frame.ao || !frame.ao_tmp)
		return;

	Params params;
	fill_params(params, frame, nullptr);

	auto cmd = device->request_command_buffer();
	// The GS's work on VRAM (submitted before) and our previous use of these images.
	cmd->barrier(VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT, VK_ACCESS_2_MEMORY_WRITE_BIT | VK_ACCESS_2_MEMORY_READ_BIT,
	             VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT,
	             VK_ACCESS_2_SHADER_STORAGE_READ_BIT | VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT |
	                 VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);

	cmd->set_program(shaders.capture);
	bind_params(*cmd, params);
	// A fade over the frame wrote depth everywhere: its depth (and 2D mask) from just before it.
	const bool snapshot = gs.has_postfx_snapshot(fbp) && gs.get_postfx_snapshot_vram() && gs.get_postfx_snapshot_mask();
	const Vulkan::Buffer &vram = snapshot ? *gs.get_postfx_snapshot_vram() : *gs.get_vram_buffer();
	cmd->set_storage_buffer(0, 0, vram);
	cmd->set_storage_buffer(0, 1, vram);
	cmd->set_storage_buffer(0, 2, snapshot ? *gs.get_postfx_snapshot_mask() : *gs.get_postfx_mask_buffer());
	cmd->set_storage_buffer(0, 5, *gs.get_postfx_mask_buffer());
	cmd->set_storage_texture(0, 3, frame.depth->get_view());
	cmd->set_storage_texture(0, 4, frame.flat->get_view());
	cmd->dispatch(groups(width), groups(height), 1);
	compute_barrier(*cmd);
	if (!mode)
	{
		// Critters only: depth and 2D mask, no ambient occlusion.
		device->submit(cmd);
		frame.valid = true;
		return;
	}

	cmd->set_program(shaders.ao);
	bind_params(*cmd, params);
	cmd->set_texture(0, 0, frame.depth->get_view(), StockSampler::NearestClamp);
	cmd->set_texture(0, 1, frame.flat->get_view(), StockSampler::NearestClamp);
	cmd->set_storage_texture(0, 2, frame.ao->get_view());
	cmd->dispatch(groups(width), groups(height), 1);
	compute_barrier(*cmd);

	for (int pass = 0; pass < 2; pass++)
	{
		const ImageHandle &in = pass == 0 ? frame.ao : frame.ao_tmp;
		const ImageHandle &out = pass == 0 ? frame.ao_tmp : frame.ao;
		cmd->set_program(shaders.blur);
		bind_params(*cmd, params);
		cmd->set_texture(0, 0, frame.depth->get_view(), StockSampler::NearestClamp);
		cmd->set_texture(0, 1, in->get_view(), StockSampler::NearestClamp);
		cmd->set_storage_texture(0, 2, out->get_view());
		cmd->dispatch(groups(width), groups(height), 1);
		compute_barrier(*cmd);
	}

	device->submit(cmd);
	frame.valid = true;
}

ImageHandle PostFx::draw_critters(CommandBuffer &cmd, const Params &params, const Image &input, const Frame &frame,
                                  const std::vector<Critters::Sprite> &sprites)
{
	const uint32_t W = input.get_width(), H = input.get_height();
	ImageHandle output = storage_image(W, H, VK_FORMAT_R8G8B8A8_UNORM, "postfx-critters");
	if (!output)
		return {};
	struct Block
	{
		uint32_t count[4];
		Critters::Sprite s[64];
	};
	static_assert(sizeof(Critters::Sprite) == 48, "three vec4");
	cmd.set_program(shaders.critters);
	bind_params(cmd, params);
	cmd.set_texture(0, 0, input.get_view(), StockSampler::NearestClamp);
	cmd.set_texture(0, 1, frame.depth->get_view(), StockSampler::NearestClamp);
	cmd.set_texture(0, 2, frame.flat->get_view(), StockSampler::NearestClamp);
	Block *block = cmd.allocate_typed_constant_data<Block>(0, 3, 1);
	memset(block, 0, sizeof(*block));
	block->count[0] = uint32_t(std::min<size_t>(sprites.size(), 64));
	memcpy(block->s, sprites.data(), block->count[0] * sizeof(Critters::Sprite));
	cmd.set_storage_texture(0, 7, output->get_view());
	cmd.dispatch(groups(W), groups(H), 1);
	return output;
}

ImageHandle PostFx::draw_fire(CommandBuffer &cmd, const Params &params, const Image &input, const Frame &frame,
                              const Flames &flames)
{
	const uint32_t W = input.get_width(), H = input.get_height();
	ImageHandle output = storage_image(W, H, VK_FORMAT_R8G8B8A8_UNORM, "postfx-fire");
	if (!output)
		return {};
	struct Block
	{
		uint32_t count[4];
		float cam[4], cam2[4];
		Fire::Gpu f[16];
	};
	static_assert(sizeof(Fire::Gpu) == 80, "five vec4");
	cmd.set_program(shaders.fire);
	bind_params(cmd, params);
	cmd.set_texture(0, 0, input.get_view(), StockSampler::LinearClamp);
	cmd.set_texture(0, 1, frame.depth->get_view(), StockSampler::NearestClamp);
	cmd.set_texture(0, 2, frame.flat->get_view(), StockSampler::NearestClamp);
	Block *block = cmd.allocate_typed_constant_data<Block>(0, 3, 1);
	memset(block, 0, sizeof(*block));
	block->count[0] = uint32_t(std::min<size_t>(flames.list.size(), 16));
	memcpy(block->cam, flames.cam, sizeof(block->cam));
	memcpy(block->cam2, flames.cam2, sizeof(block->cam2));
	memcpy(block->f, flames.list.data(), block->count[0] * sizeof(Fire::Gpu));
	cmd.set_storage_texture(0, 7, output->get_view());
	cmd.dispatch(groups(W), groups(H), 1);
	return output;
}

ImageHandle PostFx::apply(const ScanoutResult &result, const Frame &frame, const std::vector<Critters::Sprite> *sprites,
                          const Flames *flames)
{
	if (!active() || !frame.valid || !result.image || !device)
		return result.image;
	const auto &c = result.circuits[1].enabled ? result.circuits[1] : result.circuits[0];
	if (!c.enabled)
		return result.image;
	const bool any_sprites = sprites && !sprites->empty() && frame.depth && frame.flat;
	const bool any_fire = flames && !flames->list.empty() && frame.depth && frame.flat;

	const Image &scanout = *result.image;
	const uint32_t W = scanout.get_width(), H = scanout.get_height();

	if (!mode)
	{
		// Lighting off: the critters and fire only.
		if (!any_sprites && !any_fire)
			return result.image;
		Params params;
		fill_params(params, frame, &result);
		auto cmd = device->request_command_buffer();
		cmd->barrier(VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT, VK_ACCESS_2_MEMORY_WRITE_BIT | VK_ACCESS_2_MEMORY_READ_BIT,
		             VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT,
		             VK_ACCESS_2_SHADER_STORAGE_READ_BIT | VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT |
		                 VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);
		cmd->image_barrier(scanout, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
		                   VK_PIPELINE_STAGE_2_COPY_BIT, 0, VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT,
		                   VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);
		ImageHandle output = any_sprites ? draw_critters(*cmd, params, scanout, frame, *sprites) : ImageHandle{};
		if (any_fire)
		{
			if (output)
				cmd->barrier(VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT,
				             VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);
			if (ImageHandle with_fire = draw_fire(*cmd, params, output ? *output : scanout, frame, *flames))
				output = with_fire;
		}
		cmd->image_barrier(scanout, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
		                   VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, 0, VK_PIPELINE_STAGE_2_COPY_BIT,
		                   VK_ACCESS_2_TRANSFER_READ_BIT);
		cmd->barrier(VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT,
		             VK_PIPELINE_STAGE_2_COPY_BIT, VK_ACCESS_2_TRANSFER_READ_BIT);
		device->submit(cmd);
		return output ? output : result.image;
	}

	if (!source || source->get_width() != frame.width || source->get_height() != frame.height)
	{
		source = storage_image(frame.width, frame.height, VK_FORMAT_R16_SFLOAT, "postfx-shaft-source");
		shafts = storage_image(frame.width, frame.height, VK_FORMAT_R16_SFLOAT, "postfx-shafts");
	}
	if (!bloom[0] || bloom[0]->get_width() != std::max(W / 2u, 1u) || bloom[0]->get_height() != std::max(H / 2u, 1u))
		for (uint32_t l = 0; l < BloomLevels; l++)
			bloom[l] = storage_image(std::max(W >> (l + 1), 1u), std::max(H >> (l + 1), 1u),
			                         VK_FORMAT_R16G16B16A16_SFLOAT, "postfx-bloom");
	ImageHandle output = storage_image(W, H, VK_FORMAT_R8G8B8A8_UNORM, "postfx-output");
	if (!source || !shafts || !bloom[BloomLevels - 1] || !output)
		return result.image;

	Params params;
	fill_params(params, frame, &result);

	auto cmd = device->request_command_buffer();
	cmd->barrier(VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT, VK_ACCESS_2_MEMORY_WRITE_BIT | VK_ACCESS_2_MEMORY_READ_BIT,
	             VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT,
	             VK_ACCESS_2_SHADER_STORAGE_READ_BIT | VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT |
	                 VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);
	cmd->image_barrier(scanout, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
	                   VK_PIPELINE_STAGE_2_COPY_BIT, 0, VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT,
	                   VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);

	// Statistics: depth percentiles, haze colour, light shaft origin.
	cmd->set_program(shaders.stats);
	bind_params(*cmd, params);
	cmd->set_texture(0, 0, frame.depth->get_view(), StockSampler::NearestClamp);
	cmd->set_texture(0, 1, frame.flat->get_view(), StockSampler::NearestClamp);
	cmd->set_texture(0, 2, scanout.get_view(), StockSampler::LinearClamp);
	cmd->set_storage_buffer(0, 3, *stats);
	cmd->dispatch(1, 1, 1);
	compute_barrier(*cmd);

	// Light shafts: source, then the radial blur.
	for (int pass = 0; pass < 2; pass++)
	{
		cmd->set_program(pass == 0 ? shaders.shaft_source : shaders.shafts);
		bind_params(*cmd, params);
		cmd->set_texture(0, 0, frame.depth->get_view(), StockSampler::NearestClamp);
		cmd->set_texture(0, 1, frame.flat->get_view(), StockSampler::NearestClamp);
		if (pass == 0)
			cmd->set_texture(0, 2, scanout.get_view(), StockSampler::LinearClamp);
		else
			cmd->set_texture(0, 2, source->get_view(), StockSampler::LinearClamp);
		cmd->set_storage_buffer(0, 3, *stats);
		cmd->set_storage_texture(0, 4, (pass == 0 ? source : shafts)->get_view());
		cmd->dispatch(groups(frame.width), groups(frame.height), 1);
		compute_barrier(*cmd);
	}

	cmd->set_program(shaders.shaft_stats);
	bind_params(*cmd, params);
	cmd->set_texture(0, 0, shafts->get_view(), StockSampler::NearestClamp);
	cmd->set_storage_buffer(0, 3, *stats);
	cmd->dispatch(1, 1, 1);
	compute_barrier(*cmd);

	// Bloom: bright parts into the half-resolution level, down the chain, back up.
	struct BloomPush
	{
		uint32_t size[2];
		float inv_input[2];
		uint32_t mode;
	};
	auto bloom_pass = [&](uint32_t pass_mode, const ImageView &input, uint32_t in_w, uint32_t in_h, uint32_t level)
	{
		cmd->set_program(shaders.bloom);
		bind_params(*cmd, params);
		cmd->set_texture(0, 0, input, StockSampler::LinearClamp);
		cmd->set_texture(0, 1, frame.flat->get_view(), StockSampler::NearestClamp);
		cmd->set_storage_texture(0, 2, bloom[level]->get_view());
		cmd->set_storage_buffer(0, 3, *stats);
		BloomPush push = {};
		push.size[0] = bloom[level]->get_width();
		push.size[1] = bloom[level]->get_height();
		push.inv_input[0] = 1.0f / float(in_w);
		push.inv_input[1] = 1.0f / float(in_h);
		push.mode = pass_mode;
		cmd->push_constants(&push, 0, sizeof(push));
		cmd->dispatch(groups(push.size[0]), groups(push.size[1]), 1);
		compute_barrier(*cmd);
	};
	bloom_pass(0, scanout.get_view(), W, H, 0);
	for (uint32_t l = 1; l < BloomLevels; l++)
		bloom_pass(1, bloom[l - 1]->get_view(), bloom[l - 1]->get_width(), bloom[l - 1]->get_height(), l);
	for (uint32_t l = BloomLevels - 1; l-- > 0;)
		bloom_pass(2, bloom[l + 1]->get_view(), bloom[l + 1]->get_width(), bloom[l + 1]->get_height(), l);

	cmd->set_program(shaders.composite);
	bind_params(*cmd, params);
	cmd->set_texture(0, 0, scanout.get_view(), StockSampler::NearestClamp);
	cmd->set_texture(0, 1, frame.depth->get_view(), StockSampler::NearestClamp);
	cmd->set_texture(0, 2, frame.flat->get_view(), StockSampler::NearestClamp);
	cmd->set_texture(0, 3, frame.ao->get_view(), StockSampler::NearestClamp);
	// Debug view 7 (tests): the shaft source instead of the shafts (shown like view 2).
	const bool show_source = params.debug[0] == 7u;
	if (show_source)
	{
		params.debug[0] = 2u;
		bind_params(*cmd, params);
	}
	cmd->set_texture(0, 4, (show_source ? source : shafts)->get_view(), StockSampler::LinearClamp);
	cmd->set_texture(0, 5, bloom[0]->get_view(), StockSampler::LinearClamp);
	cmd->set_storage_buffer(0, 6, *stats);
	cmd->set_storage_texture(0, 7, output->get_view());
	cmd->dispatch(groups(W), groups(H), 1);
	if (any_sprites)
	{
		cmd->barrier(VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT,
		             VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);
		if (ImageHandle with_critters = draw_critters(*cmd, params, *output, frame, *sprites))
			output = with_critters;
	}
	if (any_fire)
	{
		cmd->barrier(VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT,
		             VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_SAMPLED_READ_BIT);
		if (ImageHandle with_fire = draw_fire(*cmd, params, *output, frame, *flames))
			output = with_fire;
	}

	cmd->image_barrier(scanout, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
	                   VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, 0, VK_PIPELINE_STAGE_2_COPY_BIT,
	                   VK_ACCESS_2_TRANSFER_READ_BIT);
	cmd->barrier(VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT,
	             VK_PIPELINE_STAGE_2_COPY_BIT, VK_ACCESS_2_TRANSFER_READ_BIT);
	device->submit(cmd);

	// PGS_POSTFX_LOG=1 (tests): the statistics of a recent frame, every 300 frames.
	static const bool log = getenv("PGS_POSTFX_LOG") != nullptr;
	static uint32_t applied = 0;
	if (log && (applied++ % 300u) == 0u)
	{
		if (const auto *v = static_cast<const float *>(device->map_host_buffer(*stats, MEMORY_ACCESS_READ_BIT)))
		{
			fprintf(stderr, "[postfx] %ux%u -> %ux%u circuit %d,%d %dx%d: q80 %.3f q92 %.3f light %.1f,%.1f haze %.3f %.3f %.3f (%.0f)\n",
			        frame.width, frame.height, W, H, c.x, c.y, int(c.width), int(c.height), v[0], v[1], v[2], v[3],
			        v[4], v[5], v[6], v[7]);
			device->unmap_host_buffer(*stats, MEMORY_ACCESS_READ_BIT);
		}
	}
	return output;
}
