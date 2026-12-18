// Critters of ps2x_pgs (see critters.hpp).
#include "critters.hpp"
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace
{
constexpr float kPi = 3.14159265f;

// Deterministic 0..1 values from a seed (per critter, per flight).
float hash01(uint32_t x)
{
	x ^= x >> 16;
	x *= 0x7feb352du;
	x ^= x >> 15;
	x *= 0x846ca68bu;
	x ^= x >> 16;
	return float(x & 0xffffffu) / float(0x1000000u);
}

float range(uint32_t seed, uint32_t k, float lo, float hi)
{
	return lo + (hi - lo) * hash01(seed * 0x9e3779b9u + k * 0x85ebca6bu);
}

// World point -> GS (x, y) and view depth; false behind the camera.
bool project(const Critters::Camera &c, const float p[3], float &x, float &y, float &depth)
{
	float v[3];
	for (int j = 0; j < 3; j++)
		v[j] = p[0] * c.view[j] + p[1] * c.view[4 + j] + p[2] * c.view[8 + j] + c.view[12 + j];
	if (v[2] < 1.0f)
		return false;
	x = c.cx + c.fx * v[0] / v[2] - c.ofx;
	y = c.cy + c.fy * v[1] / v[2] - c.ofy;
	depth = v[2];
	return true;
}

// Insect wing colours: pale yellow, white, orange, blue, brown.
const float kWings[][3] = {{1.0f, 0.88f, 0.38f}, {0.95f, 0.95f, 0.90f}, {1.0f, 0.55f, 0.16f},
                           {0.38f, 0.62f, 1.0f},  {0.58f, 0.44f, 0.30f}};
constexpr int kBugsPerMap = 48;
constexpr float kReach = 80.0f;   // a flight goes to a perch this near (world units, ~6 m)
constexpr float kFarthest = 520.0f;
constexpr float kRelocate = 420.0f;  // an insect sitting farther from the camera than this ...
constexpr float kNearCamera = 260.0f; // ... moves to a perch this near it
}

Critters::Camera Critters::Camera::lerp(const Camera &a, const Camera &b, float t)
{
	Camera c = a;
	for (int i = 0; i < 16; i++)
		c.view[i] = a.view[i] + (b.view[i] - a.view[i]) * t;
	c.fx = a.fx + (b.fx - a.fx) * t;
	c.fy = a.fy + (b.fy - a.fy) * t;
	c.cx = a.cx + (b.cx - a.cx) * t;
	c.cy = a.cy + (b.cy - a.cy) * t;
	c.valid = a.valid && b.valid;
	return c;
}

bool Critters::load(const char *list)
{
	std::string all = list ? list : "";
	size_t start = 0;
	while (start < all.size())
	{
		size_t end = all.find(';', start);
		if (end == std::string::npos)
			end = all.size();
		std::string path = all.substr(start, end - start);
		start = end + 1;
		FILE *f = path.empty() ? nullptr : fopen(path.c_str(), "r");
		if (!f)
			continue;
		Map m;
		char line[256];
		while (fgets(line, sizeof(line), f))
		{
			char word[16];
			float v[6];
			if (sscanf(line, "%15s", word) != 1 || word[0] == '#')
				continue;
			if (!strcmp(word, "trigger"))
			{
				unsigned long long h = 0;
				if (sscanf(line, "%*s %llx", &h) == 1)
					m.triggers.push_back(h);
			}
			else if (!strcmp(word, "firefly") && sscanf(line, "%*s %f %f %f", &v[0], &v[1], &v[2]) == 3)
				m.fireflies.insert(m.fireflies.end(), v, v + 3);
			else if (!strcmp(word, "perch") &&
			         sscanf(line, "%*s %f %f %f %f %f %f", &v[0], &v[1], &v[2], &v[3], &v[4], &v[5]) == 6)
				m.perches.insert(m.perches.end(), v, v + 6);
		}
		fclose(f);
		const size_t perches = m.perches.size() / 6;
		m.nearby.resize(perches);
		for (size_t i = 0; i < perches; i++)
			for (size_t j = 0; j < perches; j++)
			{
				const float *a = &m.perches[i * 6], *b = &m.perches[j * 6];
				const float dx = a[0] - b[0], dy = a[1] - b[1], dz = a[2] - b[2];
				const float d2 = dx * dx + dy * dy + dz * dz;
				if (i != j && d2 < kReach * kReach && d2 > 9.0f)
					m.nearby[i].push_back(int(j));
			}
		if (perches)
			for (int i = 0; i < kBugsPerMap; i++)
			{
				Bug b;
				b.seed = 0x51ed27u + uint32_t(i) * 7919u;
				const float *w = kWings[uint32_t(hash01(b.seed) * 5.0f) % 5u];
				b.r = w[0];
				b.g = w[1];
				b.b = w[2];
				b.size = range(b.seed, 1, 1.0f, 1.7f);
				b.perch = b.next = int(hash01(b.seed + 3u) * float(perches)) % int(perches);
				m.bugs.push_back(b);
			}
		fprintf(stderr, "[critters] %s: %zu firefly homes, %zu perches, %zu triggers\n", path.c_str(),
		        m.fireflies.size() / 3, perches, m.triggers.size());
		if (!m.triggers.empty())
			maps.push_back(std::move(m));
	}
	return !maps.empty();
}

void Critters::triggers(std::vector<uint64_t> &out) const
{
	for (const Map &m : maps)
		out.insert(out.end(), m.triggers.begin(), m.triggers.end());
}

int Critters::map_of_trigger(uint64_t texels) const
{
	for (size_t i = 0; i < maps.size(); i++)
		for (uint64_t t : maps[i].triggers)
			if (t == texels)
				return int(i);
	return -1;
}

// A bug's schedule: sits on `perch` until `leave`, flies to `next`, lands at `land`.
void Critters::advance(Map &m, Bug &bug, double t)
{
	const size_t perches = m.perches.size() / 6;
	if (bug.land == 0)
	{
		// First seen: sitting somewhere, leaving at a random time.
		bug.leave = t + range(bug.seed, 7, 0.5f, 8.0f);
		bug.land = bug.leave;
	}
	uint32_t k = 0;
	while (t >= bug.land && k++ < 64)
	{
		bug.perch = bug.next;
		const auto &nearby = m.nearby[size_t(bug.perch)];
		const uint32_t s = bug.seed + uint32_t(bug.land * 997.0);
		bug.next = nearby.empty() ? int(hash01(s) * float(perches)) % int(perches)
		                        : nearby[size_t(hash01(s) * float(nearby.size())) % nearby.size()];
		const float *a = &m.perches[size_t(bug.perch) * 6], *b = &m.perches[size_t(bug.next) * 6];
		const float d = std::sqrt((a[0] - b[0]) * (a[0] - b[0]) + (a[1] - b[1]) * (a[1] - b[1]) + (a[2] - b[2]) * (a[2] - b[2]));
		bug.start = bug.land;
		bug.leave = bug.land + range(s, 2, 1.5f, 9.0f);
		bug.land = bug.leave + std::max(0.9, double(d) / range(s, 3, 10.0f, 18.0f));
	}
}

void Critters::bug_position(const Map &m, const Bug &bug, double t, float p[3], float &open, bool &perched) const
{
	const float *a = &m.perches[size_t(bug.perch) * 6];
	const float *b = &m.perches[size_t(bug.next) * 6];
	if (t < bug.leave)
	{
		// Sitting: wings opening and closing slowly.
		for (int i = 0; i < 3; i++)
			p[i] = a[i] + a[3 + i] * 0.3f;
		open = 0.15f + 0.45f * (0.5f + 0.5f * std::sin(float(t) * range(bug.seed, 4, 0.8f, 1.6f) + float(bug.seed & 63u)));
		perched = true;
		return;
	}
	// Flying: a curve out from the trunk, up a little, and in to the next one, fluttering.
	const float u0 = float((t - bug.leave) / std::max(1e-3, bug.land - bug.leave));
	const float u = std::min(1.0f, std::max(0.0f, u0));
	const float e = u * u * (3.0f - 2.0f * u);
	float c0[3], c1[3], c2[3], c3[3];
	for (int i = 0; i < 3; i++)
	{
		c0[i] = a[i] + a[3 + i] * 0.3f;
		c3[i] = b[i] + b[3 + i] * 0.3f;
		c1[i] = c0[i] + a[3 + i] * 14.0f;
		c2[i] = c3[i] + b[3 + i] * 14.0f;
	}
	c1[1] -= 8.0f; // y is down
	c2[1] -= 8.0f;
	const float v = 1.0f - e;
	const float wob = std::sin(kPi * u) * 1.4f;
	const float tt = float(t);
	for (int i = 0; i < 3; i++)
		p[i] = v * v * v * c0[i] + 3 * v * v * e * c1[i] + 3 * v * e * e * c2[i] + e * e * e * c3[i];
	p[0] += wob * std::sin(tt * 11.0f + float(bug.seed & 31u));
	p[1] += wob * 0.8f * std::sin(tt * 15.0f + float(bug.seed & 15u));
	p[2] += wob * std::cos(tt * 9.0f + float(bug.seed & 7u));
	open = std::fabs(std::cos(tt * 2.0f * kPi * 7.5f + float(bug.seed & 3u)));
	perched = false;
}

void Critters::frame(double t, const Camera &camera, std::vector<Sprite> &out, size_t max)
{
	out.clear();
	if (active < 0 || active >= int(maps.size()) || !camera.valid)
		return;
	Map &m = maps[size_t(active)];
	struct Candidate
	{
		float depth;
		Sprite s;
	};
	std::vector<Candidate> c;
	const float tt = float(std::fmod(t, 3600.0));
	// The camera's position: view = p R + T with R a rotation, so p = -T R^T.
	float eye[3];
	for (int i = 0; i < 3; i++)
		eye[i] = -(camera.view[12] * camera.view[i * 4] + camera.view[13] * camera.view[i * 4 + 1] +
		           camera.view[14] * camera.view[i * 4 + 2]);

	// Fireflies: drifting around their homes, flashing now and then.
	const size_t homes = m.fireflies.size() / 3;
	for (size_t i = 0; i < homes; i++)
	{
		const uint32_t s = uint32_t(i) * 2654435761u + 17u;
		const float *h = &m.fireflies[i * 3];
		float p[3];
		p[0] = h[0] + range(s, 1, 4, 11) * std::sin(tt * range(s, 2, 0.9f, 2.0f) * 0.25f + range(s, 3, 0, 6.3f)) +
		       1.5f * std::sin(tt * range(s, 4, 1.5f, 3.0f) + range(s, 5, 0, 6.3f));
		p[1] = h[1] + range(s, 6, 2, 5) * std::sin(tt * range(s, 7, 0.9f, 2.0f) * 0.3f + range(s, 8, 0, 6.3f)) +
		       0.8f * std::sin(tt * range(s, 9, 1.5f, 3.0f));
		p[2] = h[2] + range(s, 10, 4, 11) * std::sin(tt * range(s, 11, 0.9f, 2.0f) * 0.25f + range(s, 12, 0, 6.3f)) +
		       1.5f * std::cos(tt * range(s, 13, 1.5f, 3.0f) + range(s, 14, 0, 6.3f));
		float x, y, depth;
		if (!project(camera, p, x, y, depth) || depth > kFarthest || x < -40 || y < -40 || x > 760 || y > 560)
			continue;
		const float period = range(s, 15, 2.5f, 6.0f), dur = range(s, 16, 0.5f, 1.1f);
		const float ph = std::fmod(tt + range(s, 17, 0, 10.0f), period);
		const float flash = ph < dur ? std::pow(std::sin(kPi * ph / dur), 2.0f) : 0.0f;
		// Fading out far away, and right at the lens (a blur rather than a firefly).
		const float fade = std::min(1.0f, std::max(0.0f, 1.0f - (depth - 300.0f) / (kFarthest - 300.0f))) *
		                   std::min(1.0f, std::max(0.0f, (depth - 30.0f) / 40.0f));
		const float strength = (0.10f + 1.1f * flash) * fade;
		if (strength < 0.01f)
			continue;
		Sprite sp = {};
		sp.x = x;
		sp.y = y;
		sp.radius = std::min(6.0f, std::max(0.9f, camera.fx * 1.1f / depth));
		sp.z = camera.zscale / depth;
		sp.r = 0.80f;
		sp.g = 1.0f;
		sp.b = 0.35f;
		sp.a = strength;
		sp.kind = 0.0f;
		sp.aspect = camera.fy / camera.fx;
		c.push_back({depth, sp});
	}

	// Insects: perched on trunks, flying from one to another.
	for (Bug &bug : m.bugs)
	{
		advance(m, bug, t);
		float p[3], open;
		bool perched;
		bug_position(m, bug, t, p, open, perched);
		// One sitting far from the camera moves (unseen) to a trunk near it, so some are about.
		const float dx = p[0] - eye[0], dy = p[1] - eye[1], dz = p[2] - eye[2];
		if (perched && dx * dx + dy * dy + dz * dz > kRelocate * kRelocate && t > bug.relocated + 4.0)
		{
			const size_t perches = m.perches.size() / 6;
			const uint32_t s = bug.seed + uint32_t(t * 131.0);
			for (uint32_t tries = 0; tries < 24; tries++)
			{
				const size_t k = size_t(hash01(s + tries * 7u) * float(perches)) % perches;
				const float *q = &m.perches[k * 6];
				const float ex = q[0] - eye[0], ey = q[1] - eye[1], ez = q[2] - eye[2];
				if (ex * ex + ey * ey + ez * ez < kNearCamera * kNearCamera)
				{
					bug.perch = bug.next = int(k);
					bug.leave = t + range(s, 9, 1.0f, 6.0f);
					bug.land = bug.leave;
					break;
				}
			}
			bug.relocated = t;
			bug_position(m, bug, t, p, open, perched);
		}
		float x, y, depth;
		if (!project(camera, p, x, y, depth) || depth > kFarthest * 0.7f || x < -40 || y < -40 || x > 760 || y > 560)
			continue;
		// Heading on screen: the way it flies, or up the trunk when sitting.
		float q[3];
		float dt = 0.03f;
		if (perched)
		{
			q[0] = p[0];
			q[1] = p[1] - 2.0f;
			q[2] = p[2];
		}
		else
		{
			float o2;
			bool p2;
			bug_position(m, bug, t + dt, q, o2, p2);
		}
		float x2, y2, d2;
		float angle = 0.0f;
		if (project(camera, q, x2, y2, d2))
			angle = std::atan2((y2 - y) / camera.fy, (x2 - x) / camera.fx);
		Sprite sp = {};
		sp.x = x;
		sp.y = y;
		sp.radius = std::max(0.8f, camera.fx * bug.size * 0.5f / depth);
		sp.z = camera.zscale / depth;
		sp.r = bug.r;
		sp.g = bug.g;
		sp.b = bug.b;
		sp.a = std::min(1.0f, std::max(0.0f, 1.0f - (depth - 280.0f) / 90.0f));
		sp.kind = 1.0f;
		sp.angle = angle;
		sp.open = perched ? open : 0.25f + 0.75f * open;
		sp.aspect = camera.fy / camera.fx;
		c.push_back({depth, sp});
	}

	std::sort(c.begin(), c.end(), [](const Candidate &a, const Candidate &b) { return a.depth < b.depth; });
	for (size_t i = 0; i < c.size() && out.size() < max; i++)
		out.push_back(c[i].s);
}
