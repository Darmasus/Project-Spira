// Fire of ps2x_pgs: the game's flame sprites (textures listed in PS2X_FIRE) replaced with a
// volumetric flame, rising embers, heat shimmer and a flickering light on what is around it.
// Where a fire burns comes from the GS: the sprites it was asked to draw with those textures
// (hidden there) are grouped into flames, placed in the game's world space through the camera
// of their frame and seen through FFX's own camera from then on, so they stay put while the
// game's sprites jitter.
#pragma once

#include "critters.hpp"
#include "gs_interface.hpp"
#include <stdint.h>
#include <vector>

class Fire
{
public:
	// A flame as the fire pass draws it, in the view space of the frame's camera.
	struct Gpu
	{
		float base[4]; // middle of the flame's foot (view units), radius
		float up[4];   // world up in view space, height
		float side[4]; // world x in view space, seed
		float look[4]; // strength, 0, 0, 0
		float box[4];  // window pixels the flame, its light and shimmer reach: x0, y0, x1, y1
	};

	// PS2X_FIRE=<texel hash>[,<texel hash>...] (hex, as in texture dump names).
	bool load(const char *list);
	bool loaded() const { return !texels.empty(); }
	const std::vector<uint64_t> &textures() const { return texels; }

	// The fire sprites of a frame the GS drew, seen through that frame's camera at time t.
	void observe(const std::vector<ParallelGS::GSInterface::FireDraw> &draws, const Critters::Camera &camera,
	             double t);
	// The flames at time t through camera (up to max).
	void frame(double t, const Critters::Camera &camera, std::vector<Gpu> &out, size_t max) const;

	// A flame placed in the world from the game's sprites.
	struct Flame
	{
		float pos[3];          // foot (world)
		float radius, height;  // world units
		float strength;
		double first, last;    // first and last seen
		uint32_t seed;
	};

private:
	std::vector<Flame> flames;
	std::vector<uint64_t> texels;
	uint32_t next_seed = 1;
};
