// Lighting/post-processing pass of ps2x_pgs: ambient occlusion, light shafts, bloom, haze and
// a soft highlight roll-off added to the scanned-out frame, from the depth buffer of the frame
// shown. Menus and HUD (pixels last drawn without depth test or write) are left untouched.
#pragma once

#include "gs_interface.hpp"
#include "device.hpp"
#include "postfx_shaders_iface.hpp"
#include "critters.hpp"
#include "fire.hpp"
#include <stdint.h>

class PostFx
{
public:
	// What a frame's lighting is computed from: its depth and 2D mask (native resolution),
	// captured when the GS has finished drawing it, and the ambient occlusion made from them.
	struct Frame
	{
		Vulkan::ImageHandle depth, flat, ao, ao_tmp;
		uint32_t fbp = UINT32_MAX; // framebuffer page (DISPFB.FBP) the capture belongs to
		uint32_t width = 0, height = 0;
		uint32_t fb_base = 0, fb_stride = 0, fb_psm = 0, z_base = 0, z_psm = 0, dbx = 0, dby = 0;
		bool valid = false;
	};

	bool init(Vulkan::Device *device);
	// mode 0: off, 1: normal, 2: stronger. widescreen sets the display aspect for depth.
	void set_mode(uint32_t mode, bool widescreen);
	uint32_t get_mode() const { return mode; }
	// Critters drawn into frames (critters.hpp): depth is then captured with the lighting off too.
	void set_critters(bool on) { critters = on; }
	// Fire drawn into frames (fire.hpp): the same.
	void set_fire(bool on) { fire = on; }
	bool active() const { return mode || critters || fire; }
	// The flames of a frame and the camera they are seen through.
	struct Flames
	{
		float cam[4];  // fx, fy, cx - OFX, cy - OFY
		float cam2[4]; // GS Z scale (view depth = scale / GS Z), time (s), 0, 0
		std::vector<Fire::Gpu> list;
	};

	// After the GS drew the frame on display (dispfb/display: DISPFB and DISPLAY of the circuit
	// showing it; flushed): reads its depth and 2D mask and computes ambient occlusion.
	void capture(ParallelGS::GSInterface &gs, uint64_t dispfb, uint64_t display, Frame &frame);
	// The scanout with the lighting pass and the sprites (critters, may be null), or result.image
	// (off, or no matching capture).
	Vulkan::ImageHandle apply(const ParallelGS::ScanoutResult &result, const Frame &frame,
	                          const std::vector<Critters::Sprite> *sprites = nullptr, const Flames *flames = nullptr);

private:
	struct Params;
	void fill_params(Params &p, const Frame &frame, const ParallelGS::ScanoutResult *result) const;
	void bind_params(Vulkan::CommandBuffer &cmd, const Params &p) const;
	Vulkan::ImageHandle storage_image(uint32_t width, uint32_t height, VkFormat format, const char *name);

	Vulkan::Device *device = nullptr;
	PostFxShaders::Shaders<> shaders;
	uint32_t mode = 0;
	bool critters = false;
	bool fire = false;
	bool widescreen = true;
	Vulkan::ImageHandle draw_critters(Vulkan::CommandBuffer &cmd, const Params &params, const Vulkan::Image &input,
	                                  const Frame &frame, const std::vector<Critters::Sprite> &sprites);
	Vulkan::ImageHandle draw_fire(Vulkan::CommandBuffer &cmd, const Params &params, const Vulkan::Image &input,
	                              const Frame &frame, const Flames &flames);
	Vulkan::BufferHandle stats;
	Vulkan::ImageHandle source, shafts;
	static constexpr uint32_t BloomLevels = 5;
	Vulkan::ImageHandle bloom[BloomLevels];
};
