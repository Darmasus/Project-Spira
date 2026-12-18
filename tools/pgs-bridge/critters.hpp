// Critters of ps2x_pgs: fireflies and small flying insects that land on tree trunks, drawn
// into the frames of maps that have a critters file (scripts/critters-data.py; PS2X_CRITTERS=
// <file>[;<file>...]). They live in the game's world space and are seen through FFX's own camera
// (the EE words sent with each display swap), hidden by the game's depth buffer.
#pragma once

#include <stdint.h>
#include <string>
#include <unordered_set>
#include <vector>

class Critters
{
public:
	// FFX's camera at a display swap: world -> view (row vectors, 4x4), projection to GS
	// coordinates (fx, fy, cx, cy), the window offset (XYOFFSET, pixels), GS Z = zscale / depth.
	struct Camera
	{
		float view[16];
		float fx = 0, fy = 0, cx = 0, cy = 0, ofx = 0, ofy = 0, zscale = 0;
		bool valid = false;
		static Camera lerp(const Camera &a, const Camera &b, float t);
	};

	// What the critters pass draws: native framebuffer pixels, GS Z (bigger = nearer).
	struct Sprite
	{
		float x, y, radius, z; // radius: framebuffer pixels across (x)
		float r, g, b, a;       // firefly: glow colour and strength; insect: wing colour, opacity
		float kind, angle, open, aspect; // 0 firefly, 1 insect; heading on screen; wings open 0..1;
		                                // framebuffer pixels tall per pixel wide of a round thing (fy / fx)
	};

	// Reads the critter files; false when there are none.
	bool load(const char *list);
	bool loaded() const { return !maps.empty(); }
	// The texel hashes that switch a map's critters on.
	void triggers(std::vector<uint64_t> &out) const;
	// Which map is active (by trigger texel hash seen recently), -1 none.
	void set_active(int map) { active = map; }
	int map_of_trigger(uint64_t texels) const;

	// The sprites of the active map at time t (seconds) through camera (up to max).
	void frame(double t, const Camera &camera, std::vector<Sprite> &out, size_t max);

private:
	struct Bug
	{
		int perch = 0, next = 0;
		double start = 0, land = 0, leave = 0; // flight start, landing, take-off times
		double relocated = -100;               // last moved near the camera
		float r = 1, g = 1, b = 1, size = 1;
		uint32_t seed = 0;
	};
	struct Map
	{
		std::vector<uint64_t> triggers;
		std::vector<float> fireflies;          // x y z per home
		std::vector<float> perches;            // x y z nx ny nz per perch
		std::vector<std::vector<int>> nearby;  // perches within reach of each
		std::vector<Bug> bugs;
		double last = -1;
	};
	std::vector<Map> maps;
	int active = -1;

	void advance(Map &m, Bug &bug, double t);
	void bug_position(const Map &m, const Bug &bug, double t, float p[3], float &open, bool &perched) const;
};
