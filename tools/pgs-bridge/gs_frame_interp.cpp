#include "gs_frame_interp.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <unordered_map>

namespace gs_interp
{
namespace
{
uint64_t load64(const uint8_t *p)
{
    uint64_t v;
    std::memcpy(&v, p, 8);
    return v;
}

uint32_t load32(const uint8_t *p)
{
    uint32_t v;
    std::memcpy(&v, p, 4);
    return v;
}

void store64(uint8_t *p, uint64_t v)
{
    std::memcpy(p, &v, 8);
}

void store32(uint8_t *p, uint32_t v)
{
    std::memcpy(p, &v, 4);
}

uint64_t mix(uint64_t h, uint64_t v)
{
    h ^= v + 0x9E3779B97F4A7C15ull + (h << 6) + (h >> 2);
    return h * 0xFF51AFD7ED558CCDull;
}

// GS registers whose current values decide what a vertex packet draws; their
// values are part of a packet's signature.
enum StateSlot
{
    SlotPrim,
    SlotTex0_1,
    SlotTex0_2,
    SlotFrame1,
    SlotFrame2,
    SlotZbuf1,
    SlotZbuf2,
    SlotTest1,
    SlotTest2,
    SlotAlpha1,
    SlotAlpha2,
    SlotXyOffset1,
    SlotXyOffset2,
    SlotCount
};

int stateSlot(uint32_t address)
{
    switch (address)
    {
    case 0x00: return SlotPrim;
    case 0x06: return SlotTex0_1;
    case 0x07: return SlotTex0_2;
    case 0x4C: return SlotFrame1;
    case 0x4D: return SlotFrame2;
    case 0x4E: return SlotZbuf1;
    case 0x4F: return SlotZbuf2;
    case 0x47: return SlotTest1;
    case 0x48: return SlotTest2;
    case 0x42: return SlotAlpha1;
    case 0x43: return SlotAlpha2;
    case 0x18: return SlotXyOffset1;
    case 0x19: return SlotXyOffset2;
    default: return -1;
    }
}

struct Vertex
{
    int32_t x, y;
    uint32_t z;
};

Vertex readVertex(const uint8_t *p, uint8_t format)
{
    switch (format)
    {
    case PackedXYZF2: return {int32_t(load32(p) & 0xFFFFu), int32_t(load32(p + 4) & 0xFFFFu), (load32(p + 8) >> 4) & 0xFFFFFFu};
    case PackedXYZ2: return {int32_t(load32(p) & 0xFFFFu), int32_t(load32(p + 4) & 0xFFFFu), load32(p + 8)};
    case RegXYZF2:
    {
        const uint64_t v = load64(p);
        return {int32_t(v & 0xFFFFu), int32_t((v >> 16) & 0xFFFFu), uint32_t((v >> 32) & 0xFFFFFFu)};
    }
    default:
    {
        const uint64_t v = load64(p);
        return {int32_t(v & 0xFFFFu), int32_t((v >> 16) & 0xFFFFu), uint32_t(v >> 32)};
    }
    }
}

void writeVertex(uint8_t *p, uint8_t format, const Vertex &v)
{
    switch (format)
    {
    case PackedXYZF2:
        store32(p, (load32(p) & ~0xFFFFu) | (uint32_t(v.x) & 0xFFFFu));
        store32(p + 4, (load32(p + 4) & ~0xFFFFu) | (uint32_t(v.y) & 0xFFFFu));
        store32(p + 8, (load32(p + 8) & ~(0xFFFFFFu << 4)) | ((v.z & 0xFFFFFFu) << 4));
        break;
    case PackedXYZ2:
        store32(p, (load32(p) & ~0xFFFFu) | (uint32_t(v.x) & 0xFFFFu));
        store32(p + 4, (load32(p + 4) & ~0xFFFFu) | (uint32_t(v.y) & 0xFFFFu));
        store32(p + 8, v.z);
        break;
    case RegXYZF2:
    {
        uint64_t r = load64(p) & ~0x00FFFFFFFFFFFFFFull;
        r |= uint64_t(uint32_t(v.x) & 0xFFFFu) | (uint64_t(uint32_t(v.y) & 0xFFFFu) << 16) |
             (uint64_t(v.z & 0xFFFFFFu) << 32);
        store64(p, r);
        break;
    }
    default:
        store64(p, uint64_t(uint32_t(v.x) & 0xFFFFu) | (uint64_t(uint32_t(v.y) & 0xFFFFu) << 16) |
                       (uint64_t(v.z) << 32));
        break;
    }
}

int vertexFormatForPacked(uint32_t descriptor)
{
    switch (descriptor)
    {
    case 0x4:
    case 0xC: return PackedXYZF2;
    case 0x5:
    case 0xD: return PackedXYZ2;
    default: return -1;
    }
}

int vertexFormatForRegister(uint32_t address)
{
    switch (address)
    {
    case 0x04:
    case 0x0C: return RegXYZF2;
    case 0x05:
    case 0x0D: return RegXYZ2;
    default: return -1;
    }
}
}

void analyze(Frame &frame)
{
    frame.packets.clear();
    frame.vertexCount = 0;
    uint64_t state[SlotCount] = {};
    for (uint32_t t = 0; t < frame.transfers.size(); ++t)
    {
        const Transfer &transfer = frame.transfers[t];
        const uint8_t *data = transfer.data.data();
        const size_t size = transfer.data.size();
        size_t pos = 0;
        while (pos + 16 <= size)
        {
            const uint64_t tagLo = load64(data + pos);
            const uint64_t regs = load64(data + pos + 8);
            const uint32_t nloop = uint32_t(tagLo & 0x7FFFu);
            const bool pre = (tagLo >> 46) & 1u;
            const uint32_t prim = uint32_t((tagLo >> 47) & 0x7FFu);
            const uint32_t flg = uint32_t((tagLo >> 58) & 3u);
            uint32_t nreg = uint32_t((tagLo >> 60) & 0xFu);
            if (nreg == 0)
                nreg = 16;
            pos += 16;
            if (pre)
                state[SlotPrim] = prim;

            Packet packet;
            packet.transfer = t;
            uint64_t texcoords = 0x9E3779B97F4A7C15ull;
            // Signature: the tag's structure and the render state the vertices use.
            uint64_t signature = mix(mix(mix(transfer.path, flg), nloop), regs);
            signature = mix(signature, nreg);
            for (uint64_t s : state)
                signature = mix(signature, s);

            if (flg == 0) // PACKED
            {
                for (uint32_t loop = 0; loop < nloop && pos + 16 <= size; ++loop)
                {
                    for (uint32_t r = 0; r < nreg && pos + 16 <= size; ++r, pos += 16)
                    {
                        const uint32_t descriptor = uint32_t((regs >> (4 * r)) & 0xFu);
                        const int format = vertexFormatForPacked(descriptor);
                        if (format >= 0)
                        {
                            packet.vertices.push_back({uint32_t(pos), uint8_t(format)});
                            continue;
                        }
                        if (descriptor == 0xE) // A+D
                        {
                            const uint32_t address = uint32_t(load64(data + pos + 8) & 0xFFu);
                            const int regFormat = vertexFormatForRegister(address);
                            if (regFormat >= 0)
                                packet.vertices.push_back({uint32_t(pos), uint8_t(regFormat)});
                            else if (address == 0x02 || address == 0x03)
                                texcoords = mix(texcoords, load64(data + pos));
                            else if (const int slot = stateSlot(address); slot >= 0)
                            {
                                uint64_t value = load64(data + pos);
                                // Double buffering: consecutive frames draw to different
                                // buffers, so the frame base pointer is not part of the state.
                                if (slot == SlotFrame1 || slot == SlotFrame2)
                                    value &= ~0x1FFull;
                                state[slot] = value;
                            }
                        }
                        else if (descriptor == 0x0)
                            state[SlotPrim] = load64(data + pos) & 0x7FFu;
                        else if (descriptor == 0x2) // ST: S/Q and T/Q do not change with depth
                        {
                            float s, tq, q;
                            std::memcpy(&s, data + pos, 4);
                            std::memcpy(&tq, data + pos + 4, 4);
                            std::memcpy(&q, data + pos + 8, 4);
                            if (q != 0.0f && std::isfinite(s / q) && std::isfinite(tq / q))
                            {
                                texcoords = mix(texcoords, uint64_t(int64_t(std::lround(double(s / q) * 512.0))));
                                texcoords = mix(texcoords, uint64_t(int64_t(std::lround(double(tq / q) * 512.0))));
                            }
                        }
                        else if (descriptor == 0x3) // UV (texels)
                            texcoords = mix(texcoords, load64(data + pos) & 0x3FFF3FFFull);
                        else if (descriptor == 0x6)
                            state[SlotTex0_1] = load64(data + pos);
                        else if (descriptor == 0x7)
                            state[SlotTex0_2] = load64(data + pos);
                    }
                }
            }
            else if (flg == 1) // REGLIST
            {
                const uint64_t words = uint64_t(nloop) * nreg;
                for (uint64_t w = 0; w < words && pos + 8 <= size; ++w, pos += 8)
                {
                    const uint32_t descriptor = uint32_t((regs >> (4 * (w % nreg))) & 0xFu);
                    const int format = vertexFormatForRegister(descriptor == 0x4 || descriptor == 0xC ? 0x04
                                                               : descriptor == 0x5 || descriptor == 0xD ? 0x05
                                                                                                        : 0xFF);
                    if (format >= 0)
                        packet.vertices.push_back({uint32_t(pos), uint8_t(format)});
                    else if (descriptor == 0x0)
                        state[SlotPrim] = load64(data + pos) & 0x7FFu;
                    else if (descriptor == 0x2 || descriptor == 0x3)
                        texcoords = mix(texcoords, load64(data + pos));
                }
                if (words & 1u)
                    pos += 8; // padded to 128 bits
            }
            else // IMAGE
            {
                pos += size_t(nloop) * 16u;
            }

            if (!packet.vertices.empty())
            {
                packet.signature = signature;
                packet.identity = mix(mix(signature, packet.vertices.size()), texcoords);
                int64_t sx = 0, sy = 0;
                for (const VertexRef &v : packet.vertices)
                {
                    const Vertex p = readVertex(data + v.offset, v.format);
                    sx += p.x;
                    sy += p.y;
                }
                // TEST of the drawing context: ZTE (bit 16) on and ZTST (bits 17-18) not ALWAYS.
                const uint64_t test = (state[SlotPrim] >> 9) & 1u ? state[SlotTest2] : state[SlotTest1];
                packet.world = ((test >> 16) & 1u) && ((test >> 17) & 3u) != 1u;
                packet.cx = int32_t(sx / int64_t(packet.vertices.size()));
                packet.cy = int32_t(sy / int64_t(packet.vertices.size()));
                frame.vertexCount += packet.vertices.size();
                frame.packets.push_back(std::move(packet));
            }
        }
    }
}

std::vector<Transfer> interpolate(const Frame &a, const Frame &b, float t, Stats *stats)
{
    std::vector<Transfer> out = b.transfers;
    Stats local;
    local.packets = uint32_t(b.packets.size());
    local.vertices = b.vertexCount;

    // Vertices further apart than this (1/16 pixel units) are not the same vertex
    // moving: a camera cut or a mismatch.
    constexpr int32_t kMaxMove = 64 * 16;
    // The vertices of a matched packet move together (camera, limbs): each may stray
    // from the packet's mean move by this much, or half the mean move if larger.
    // Particles reshuffled inside a packet do not, and would stretch into slivers.
    constexpr int32_t kMaxSpread = 10 * 16;

    std::vector<uint8_t> usedA(a.packets.size(), 0);
    std::vector<int32_t> partnerOf(b.packets.size(), -1);

    // Accepts a as b's partner if every vertex is near and they move together.
    auto coherent = [&](const Packet &pa, const Packet &pb) -> bool
    {
        const uint8_t *da = a.transfers[pa.transfer].data.data();
        const uint8_t *db = b.transfers[pb.transfer].data.data();
        const size_t n = pb.vertices.size();
        int64_t sx = 0, sy = 0;
        thread_local std::vector<int32_t> dx, dy;
        dx.resize(n);
        dy.resize(n);
        for (size_t v = 0; v < n; ++v)
        {
            const Vertex va = readVertex(da + pa.vertices[v].offset, pa.vertices[v].format);
            const Vertex vb = readVertex(db + pb.vertices[v].offset, pb.vertices[v].format);
            dx[v] = va.x - vb.x;
            dy[v] = va.y - vb.y;
            if (std::abs(dx[v]) > kMaxMove || std::abs(dy[v]) > kMaxMove)
                return false;
            sx += dx[v];
            sy += dy[v];
        }
        const int32_t mx = int32_t(sx / int64_t(n)), my = int32_t(sy / int64_t(n));
        const int32_t spread = std::max<int32_t>(kMaxSpread, (std::abs(mx) + std::abs(my)) / 2);
        for (size_t v = 0; v < n; ++v)
            if (std::abs(dx[v] - mx) + std::abs(dy[v] - my) > spread)
                return false;
        return true;
    };

    // Nearest unused packet of A in a group that moves coherently with it (the three
    // nearest are tried).
    auto matchFrom = [&](const std::vector<uint32_t> &group, uint32_t i) -> bool
    {
        const Packet &pb = b.packets[i];
        uint32_t tried[3];
        int triedCount = 0;
        for (int attempt = 0; attempt < 3; ++attempt)
        {
            uint32_t best = ~0u;
            int64_t bestDistance = INT64_MAX;
            for (const uint32_t candidate : group)
            {
                if (usedA[candidate] || std::find(tried, tried + triedCount, candidate) != tried + triedCount)
                    continue;
                const Packet &pc = a.packets[candidate];
                if (pc.vertices.size() != pb.vertices.size())
                    continue;
                const int64_t distance = std::abs(int64_t(pc.cx) - pb.cx) + std::abs(int64_t(pc.cy) - pb.cy);
                if (distance < bestDistance)
                {
                    bestDistance = distance;
                    best = candidate;
                }
            }
            if (best == ~0u || bestDistance > 2 * kMaxMove)
                return false;
            if (coherent(a.packets[best], pb))
            {
                usedA[best] = 1;
                partnerOf[i] = int32_t(best);
                return true;
            }
            tried[triedCount++] = best;
        }
        return false;
    };

    // Pass 1: same identity (structure, render state, vertex count, texture coordinates).
    std::unordered_map<uint64_t, std::vector<uint32_t>> byIdentity;
    for (uint32_t i = 0; i < a.packets.size(); ++i)
        byIdentity[a.packets[i].identity].push_back(i);
    for (uint32_t i = 0; i < b.packets.size(); ++i)
    {
        auto it = byIdentity.find(b.packets[i].identity);
        if (it != byIdentity.end())
            matchFrom(it->second, i);
    }
    // Pass 2: texture coordinates changed (scrolling water, animated effects): same
    // structure and render state, by position.
    std::unordered_map<uint64_t, std::vector<uint32_t>> byShape;
    for (uint32_t i = 0; i < a.packets.size(); ++i)
        if (!usedA[i] && a.packets[i].world)
            byShape[mix(a.packets[i].signature, a.packets[i].vertices.size())].push_back(i);
    for (uint32_t i = 0; i < b.packets.size(); ++i)
    {
        if (partnerOf[i] >= 0 || !b.packets[i].world)
            continue;
        auto it = byShape.find(mix(b.packets[i].signature, b.packets[i].vertices.size()));
        if (it != byShape.end())
            matchFrom(it->second, i);
    }

    uint64_t matchedVertices = 0;
    for (uint32_t i = 0; i < b.packets.size(); ++i)
        if (partnerOf[i] >= 0)
        {
            ++local.matched;
            matchedVertices += b.packets[i].vertices.size();
        }

    // Too little in common: a cut or a new scene; show B as it is.
    if (b.vertexCount == 0 || matchedVertices * 10 < b.vertexCount * 3)
    {
        local.cut = true;
        if (stats)
            *stats = local;
        return out;
    }

    // Motion of the matched vertices (towards A, scaled by 1 - t): exact per position,
    // so a vertex shared with an unmatched neighbour moves the same way (no cracks), and
    // averaged per 32 pixel tile for the rest of the unmatched geometry.
    const float back = 1.0f - t;
    struct Move
    {
        int32_t dx, dy;
        int64_t dz;
    };
    std::unordered_map<uint64_t, Move> exact;
    struct TileSum
    {
        int64_t x = 0, y = 0;
        uint32_t n = 0;
    };
    std::unordered_map<uint64_t, TileSum> tiles;
    auto key = [](int32_t x, int32_t y) { return (uint64_t(uint32_t(x)) << 32) | uint32_t(y); };
    auto tileKey = [](int32_t x, int32_t y) { return (uint64_t(uint32_t(x >> 9)) << 32) | uint32_t(y >> 9); };
    int64_t allX = 0, allY = 0;
    uint64_t allN = 0;

    for (uint32_t i = 0; i < b.packets.size(); ++i)
    {
        if (partnerOf[i] < 0)
            continue;
        const Packet &pb = b.packets[i];
        const Packet &pa = a.packets[uint32_t(partnerOf[i])];
        const uint8_t *da = a.transfers[pa.transfer].data.data();
        uint8_t *db = out[pb.transfer].data.data();
        bool moved = false;
        for (size_t v = 0; v < pb.vertices.size(); ++v)
        {
            const Vertex va = readVertex(da + pa.vertices[v].offset, pa.vertices[v].format);
            const Vertex vb = readVertex(db + pb.vertices[v].offset, pb.vertices[v].format);
            Move m;
            m.dx = int32_t(std::lround((va.x - vb.x) * back));
            m.dy = int32_t(std::lround((va.y - vb.y) * back));
            m.dz = int64_t(std::llround((double(va.z) - double(vb.z)) * back));
            exact.emplace(key(vb.x, vb.y), m);
            TileSum &tile = tiles[tileKey(vb.x, vb.y)];
            tile.x += m.dx;
            tile.y += m.dy;
            ++tile.n;
            allX += m.dx;
            allY += m.dy;
            ++allN;
            if (m.dx == 0 && m.dy == 0 && m.dz == 0)
                continue;
            Vertex vm;
            vm.x = vb.x + m.dx;
            vm.y = vb.y + m.dy;
            vm.z = uint32_t(int64_t(vb.z) + m.dz);
            writeVertex(db + pb.vertices[v].offset, pb.vertices[v].format, vm);
            ++local.movedVertices;
            moved = true;
        }
        if (moved)
            ++local.interpolated;
    }

    // Unmatched geometry follows the motion around it.
    const int32_t meanX = allN ? int32_t(allX / int64_t(allN)) : 0;
    const int32_t meanY = allN ? int32_t(allY / int64_t(allN)) : 0;
    for (uint32_t i = 0; i < b.packets.size(); ++i)
    {
        if (partnerOf[i] >= 0 || !b.packets[i].world)
            continue; // the HUD and 2D overlays stay where frame B has them
        const Packet &pb = b.packets[i];
        uint8_t *db = out[pb.transfer].data.data();
        for (size_t v = 0; v < pb.vertices.size(); ++v)
        {
            const Vertex vb = readVertex(db + pb.vertices[v].offset, pb.vertices[v].format);
            Vertex vm = vb;
            if (auto e = exact.find(key(vb.x, vb.y)); e != exact.end())
            {
                vm.x += e->second.dx;
                vm.y += e->second.dy;
                vm.z = uint32_t(int64_t(vb.z) + e->second.dz);
            }
            else
            {
                // This tile and its neighbours, else the whole frame's mean.
                int64_t sx = 0, sy = 0;
                uint32_t n = 0;
                for (int oy = -1; oy <= 1; ++oy)
                    for (int ox = -1; ox <= 1; ++ox)
                        if (auto tl = tiles.find(tileKey(vb.x + ox * 512, vb.y + oy * 512)); tl != tiles.end())
                        {
                            sx += tl->second.x;
                            sy += tl->second.y;
                            n += tl->second.n;
                        }
                vm.x += n ? int32_t(sx / int64_t(n)) : meanX;
                vm.y += n ? int32_t(sy / int64_t(n)) : meanY;
            }
            if (vm.x != vb.x || vm.y != vb.y || vm.z != vb.z)
            {
                writeVertex(db + pb.vertices[v].offset, pb.vertices[v].format, vm);
                ++local.movedVertices;
            }
        }
    }
    if (stats)
        *stats = local;
    return out;
}
}
