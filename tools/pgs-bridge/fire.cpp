// Fire of ps2x_pgs (see fire.hpp).
#include "fire.hpp"
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace
{
constexpr double kFadeIn = 0.3;   // seconds a new flame takes to light
constexpr double kLinger = 0.4;   // a flame the game stopped drawing burns on this long ...
constexpr double kGone = 0.9;     // ... and is out after this
constexpr double kForget = 120.0; // where it burnt is remembered this long
constexpr double kRelight = 0.15; // seconds a known flame takes to light again

// A flame fed by the game's sprites at time t: lit again (quickly) if it had gone out.
void feed(Fire::Flame &f, double t)
{
	if (t - f.last > kGone)
		f.first = t - (kFadeIn - kRelight);
	f.last = t;
}
constexpr float kTallest = 45.0f; // world units (the Kilika braziers' flames: ~12) ...
constexpr float kShortest = 4.0f; // ... a few sparks drifting off one: less than this

float smooth01(double x)
{
	const float t = float(std::min(std::max(x, 0.0), 1.0));
	return t * t * (3.0f - 2.0f * t);
}

// View (row vectors: v = [p, 1] M) -> world, through the inverse of the 3x3 part.
bool to_world(const float m[16], const float v[3], float p[3])
{
	const float a = m[0], b = m[1], c = m[2], d = m[4], e = m[5], f = m[6], g = m[8], h = m[9], i = m[10];
	const float det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g);
	if (std::fabs(det) < 1e-12f)
		return false;
	const float inv[9] = {(e * i - f * h) / det, (c * h - b * i) / det, (b * f - c * e) / det,
	                      (f * g - d * i) / det, (a * i - c * g) / det, (c * d - a * f) / det,
	                      (d * h - e * g) / det, (b * g - a * h) / det, (a * e - b * d) / det};
	const float w[3] = {v[0] - m[12], v[1] - m[13], v[2] - m[14]};
	for (int k = 0; k < 3; k++)
		p[k] = w[0] * inv[k] + w[1] * inv[3 + k] + w[2] * inv[6 + k];
	return true;
}

void to_view(const float m[16], const float p[3], float v[3])
{
	for (int j = 0; j < 3; j++)
		v[j] = p[0] * m[j] + p[1] * m[4 + j] + p[2] * m[8 + j] + m[12 + j];
}
}

bool Fire::load(const char *list)
{
	texels.clear();
	for (const char *s = list; s && *s;)
	{
		char *end = nullptr;
		const unsigned long long v = std::strtoull(s, &end, 16);
		if (end == s)
			break;
		if (v)
			texels.push_back(uint64_t(v));
		s = end;
		while (*s == ',' || *s == ';' || *s == ' ')
			s++;
	}
	std::fprintf(stderr, "[fire] %zu flame textures\n", texels.size());
	return !texels.empty();
}

void Fire::observe(const std::vector<ParallelGS::GSInterface::FireDraw> &draws, const Critters::Camera &c, double t)
{
	if (c.valid)
	{
		// The flame's particles (the first texture listed; the others, smoke, are only hidden),
		// each weighted by how much light it adds. Particles touching each other at about the
		// same depth are one fire (two braziers side by side stay two); a few stray sparks are
		// none.
		struct Particle
		{
			float x, y, w, h, weight;
			uint32_t z;
			int group;
		};
		std::vector<Particle> parts;
		for (const auto &d : draws)
		{
			const float w = d.x1 - d.x0, h = d.y1 - d.y0;
			if (d.texture != 0 || d.z == 0 || w > 640.0f || h > 640.0f || parts.size() >= 1024)
				continue;
			const float weight = d.brightness * std::max(w, 0.5f) * std::max(h, 0.5f);
			if (weight <= 0.0f)
				continue;
			parts.push_back({0.5f * (d.x0 + d.x1), 0.5f * (d.y0 + d.y1), w, h, weight, d.z, -1});
		}
		int groups = 0;
		for (size_t i = 0; i < parts.size(); i++)
		{
			if (parts[i].group >= 0)
				continue;
			parts[i].group = groups;
			std::vector<size_t> todo{i};
			while (!todo.empty())
			{
				const Particle a = parts[todo.back()];
				todo.pop_back();
				for (size_t j = 0; j < parts.size(); j++)
				{
					Particle &b = parts[j];
					if (b.group >= 0 || std::fabs(a.x - b.x) > 0.6f * (a.w + b.w) + 2.0f ||
					    std::fabs(a.y - b.y) > 0.6f * (a.h + b.h) + 2.0f ||
					    float(std::max(a.z, b.z)) > 1.25f * float(std::min(a.z, b.z)))
						continue;
					b.group = groups;
					todo.push_back(j);
				}
			}
			groups++;
		}

		// PGS_FIRE_LOG=2 (tests): every group of flame sprites, every frame, and what became of it.
		static const bool verbose = std::getenv("PGS_FIRE_LOG") && std::atoi(std::getenv("PGS_FIRE_LOG")) >= 2;
		for (int g = 0; g < groups; g++)
		{
			// Weighted middle and spread of the group's light (each particle's own extent counts).
			float sw = 0.0f, mx = 0.0f, my = 0.0f, zsum = 0.0f;
			uint32_t count = 0;
			for (const Particle &q : parts)
				if (q.group == g)
				{
					sw += q.weight;
					mx += q.weight * q.x;
					my += q.weight * q.y;
					zsum += q.weight * float(q.z);
					count++;
				}
			// Fewer than 6 sprites start no flame (a few sparks), but keep one burning that is known
			// there: a distant brazier's flame is often drawn with 4 (the temple hall's far pair
			// went dark for up to 3.6 s while their sprites stayed hidden).
			if (count < 2 || sw <= 0.0f)
				continue;
			const bool few = count < 6;
			mx /= sw;
			my /= sw;
			const uint32_t z = uint32_t(zsum / sw);
			float vx = 0.0f, vy = 0.0f;
			for (const Particle &q : parts)
				if (q.group == g)
				{
					vx += q.weight * ((q.x - mx) * (q.x - mx) + q.w * q.w / 12.0f);
					vy += q.weight * ((q.y - my) * (q.y - my) + q.h * q.h / 12.0f);
				}
			const float sx = std::sqrt(vx / sw), sy = std::sqrt(vy / sw);

			// How far down the particles reach (most of their light, not a stray spark): a tall
			// column (the temple hall's braziers) is brightest well above the bowl it rises from.
			float reach = my;
			{
				thread_local std::vector<std::pair<float, float>> lows;
				lows.clear();
				for (const Particle &q : parts)
					if (q.group == g)
						lows.push_back({q.y + 0.35f * q.h, q.weight});
				std::sort(lows.begin(), lows.end());
				float acc = 0.0f;
				for (const auto &l : lows)
				{
					reach = l.first;
					acc += l.second;
					if (acc >= 0.9f * sw)
						break;
				}
			}

			// Where that light sits, back to the world: the foot a little below the brightest
			// part (world y points down) or where the particles reach down to, the flame about
			// as tall and wide as the light spreads.
			const float vz = c.zscale / float(z);
			const float gx = mx + c.ofx, gy = std::max(my + sy * 0.9f, reach) + c.ofy;
			const float v[3] = {(gx - c.cx) * vz / c.fx, (gy - c.cy) * vz / c.fy, vz};
			float p[3];
			if (vz < 1.0f || !to_world(c.view, v, p))
			{
				if (verbose)
					std::fprintf(stderr, "[fire-g] t=%.3f %u sprites at %.0f,%.0f: behind\n", t, count, mx, my);
				continue;
			}
			const float height = 3.8f * sy * vz / c.fy, radius = 1.75f * sx * vz / c.fx;
			if (few)
			{
				Flame *known = nullptr;
				float known_d = 0.0f;
				for (Flame &f : flames)
				{
					const float dx = f.pos[0] - p[0], dy = f.pos[1] - p[1], dz = f.pos[2] - p[2];
					const float d = std::sqrt(dx * dx + dy * dy + dz * dz);
					if (d < std::max(1.5f * f.height, 6.0f) && (!known || d < known_d))
					{
						known = &f;
						known_d = d;
					}
				}
				if (verbose)
					std::fprintf(stderr, "[fire-g] t=%.3f %u sprites at %.0f,%.0f (world %.0f,%.0f,%.0f): too few -> %s\n", t, count, mx, my,
					             p[0], p[1], p[2], !known ? "nothing" : known->last < t ? "keeps a flame" : "flame already fed");
				if (known && known->last < t)
					feed(*known, t);
				continue;
			}
			// A brazier's flame, not a merger of several or a cloud of sparks: upright and at
			// most a few metres (world units ~8 cm).
			if (height < kShortest || height > kTallest || radius > 0.8f * height)
			{
				if (verbose)
					std::fprintf(stderr, "[fire-g] t=%.3f %u sprites at %.0f,%.0f (world %.0f,%.0f,%.0f): h %.1f r %.1f out of range\n", t,
					             count, mx, my, p[0], p[1], p[2], height, radius);
				continue;
			}
			const float strength = 1.0f;

			Flame *best = nullptr;
			float best_d = 0.0f;
			for (Flame &f : flames)
			{
				const float dx = f.pos[0] - p[0], dy = f.pos[1] - p[1], dz = f.pos[2] - p[2];
				const float d = std::sqrt(dx * dx + dy * dy + dz * dz);
				if (d < std::max(1.5f * std::max(height, f.height), 6.0f) && (!best || d < best_d))
				{
					best = &f;
					best_d = d;
				}
			}
			if (verbose)
				std::fprintf(stderr, "[fire-g] t=%.3f %u sprites at %.0f,%.0f (world %.0f,%.0f,%.0f): h %.1f r %.1f -> %s\n", t, count, mx, my,
				             p[0], p[1], p[2], height, radius,
				             !best ? "new flame" : best->last < t ? "flame" : "flame already fed");
			if (best && best->last < t)
			{
				// Follow the game's sprites slowly: they jump about as their frames change. But
				// grow faster than shrink: a brazier first seen at the edge of the view, or as the
				// game starts its sprites, measures small, and growing at the slow rate took 2-3 s.
				for (int k = 0; k < 3; k++)
					best->pos[k] += (p[k] - best->pos[k]) * 0.05f;
				best->height += (height - best->height) * (height > best->height ? 0.15f : 0.05f);
				best->radius += (radius - best->radius) * (radius > best->radius ? 0.15f : 0.05f);
				best->strength += (strength - best->strength) * 0.15f;
				feed(*best, t);
			}
			else if (!best && flames.size() < 64)
			{
				Flame f;
				std::memcpy(f.pos, p, sizeof(f.pos));
				f.height = height;
				f.radius = radius;
				f.strength = strength;
				f.first = f.last = t;
				f.seed = next_seed++;
				flames.push_back(f);
			}
		}
	}
	// A flame no longer drawn keeps its place and size a while: the brazier, back in view, lights
	// at once as it was instead of starting over.
	flames.erase(std::remove_if(flames.begin(), flames.end(), [&](const Flame &f) { return t - f.last > kForget || f.last > t + 1.0; }),
	             flames.end());

	// PGS_FIRE_LOG=1 (tests): what was seen, every 60 frames.
	static const bool log = std::getenv("PGS_FIRE_LOG") != nullptr;
	static uint32_t calls = 0;
	if (log && (calls++ % 60u) == 0u)
	{
		std::fprintf(stderr, "[fire] t=%.2f %zu sprites, camera %s, %zu flames", t, draws.size(), c.valid ? "ok" : "invalid",
		             flames.size());
		for (size_t i = 0; i < flames.size() && i < 6; i++)
			std::fprintf(stderr, " | %.0f,%.0f,%.0f h %.1f r %.1f s %.2f", flames[i].pos[0], flames[i].pos[1], flames[i].pos[2],
			             flames[i].height, flames[i].radius, flames[i].strength);
		if (!draws.empty())
			std::fprintf(stderr, " | first sprite %.0f,%.0f-%.0f,%.0f z %u b %.2f", draws[0].x0, draws[0].y0, draws[0].x1,
			             draws[0].y1, draws[0].z, draws[0].brightness);
		std::fprintf(stderr, "\n");
	}
}

void Fire::frame(double t, const Critters::Camera &c, std::vector<Gpu> &out, size_t max) const
{
	out.clear();
	if (!c.valid)
		return;
	// World up (y points down) and world x in view space; their lengths are the view's scale.
	float up[3] = {-c.view[4], -c.view[5], -c.view[6]}, side[3] = {c.view[0], c.view[1], c.view[2]};
	const float scale = std::sqrt(up[0] * up[0] + up[1] * up[1] + up[2] * up[2]);
	const float side_len = std::sqrt(side[0] * side[0] + side[1] * side[1] + side[2] * side[2]);
	if (scale < 1e-6f || side_len < 1e-6f)
		return;
	for (int k = 0; k < 3; k++)
	{
		up[k] /= scale;
		side[k] /= side_len;
	}
	for (const Flame &f : flames)
	{
		if (out.size() >= max)
			break;
		const float fade = smooth01((t - f.first) / kFadeIn) * (1.0f - smooth01((t - f.last - kLinger) / (kGone - kLinger)));
		if (fade <= 0.0f)
			continue;
		Gpu g;
		std::memset(&g, 0, sizeof(g));
		float base[3];
		to_view(c.view, f.pos, base);
		// PGS_FIRE_TEST_PUSH=<k> (tests): every flame k times as far along its view ray and k times
		// as big (the same on screen), so behind what is there: a flame hidden by the scene.
		static const float push = std::getenv("PGS_FIRE_TEST_PUSH") ? float(std::atof(std::getenv("PGS_FIRE_TEST_PUSH"))) : 1.0f;
		for (float &v : base)
			v *= push;
		const float radius = f.radius * scale * push, height = f.height * scale * push;
		std::memcpy(g.base, base, sizeof(base));
		g.base[3] = radius;
		std::memcpy(g.up, up, sizeof(up));
		g.up[3] = height;
		std::memcpy(g.side, side, sizeof(side));
		g.side[3] = float(f.seed % 997u);
		g.look[0] = f.strength * fade;

		// What the pass touches: a sphere around the flame reaching as far as its light.
		const float centre[3] = {base[0] + up[0] * height * 0.6f, base[1] + up[1] * height * 0.6f,
		                         base[2] + up[2] * height * 0.6f};
		const float reach = std::max(height * 3.4f, radius * 7.0f);
		if (centre[2] + reach < 1.0f)
			continue; // behind the camera
		if (centre[2] - reach < 1.0f)
		{
			g.box[0] = g.box[1] = -1e6f;
			g.box[2] = g.box[3] = 1e6f;
		}
		else
		{
			const float x = c.cx + c.fx * centre[0] / centre[2] - c.ofx, y = c.cy + c.fy * centre[1] / centre[2] - c.ofy;
			const float rx = reach * c.fx / (centre[2] - reach), ry = reach * c.fy / (centre[2] - reach);
			g.box[0] = x - rx;
			g.box[1] = y - ry;
			g.box[2] = x + rx;
			g.box[3] = y + ry;
		}
		out.push_back(g);
	}
}
