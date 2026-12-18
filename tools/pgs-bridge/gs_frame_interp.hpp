// Geometric frame interpolation from the GS packet stream.
//
// A 30 fps PS2 game draws each frame with GIF packets between two display flips.
// Given the packets of consecutive frames A and B, the packets of B are matched to
// those of A with the same identity (structure, render state, vertex count and texture
// coordinates, which name the mesh piece, glyph or particle), nearest first; a copy of
// B is made
// with every matched vertex moved halfway towards its position in A. Rendered from
// the GS memory as it was before B was drawn, that copy is the in-between frame.
// Packets without a counterpart (new objects, clipped meshes, particles) keep B's
// positions; a camera cut (most packets unmatched or far apart) is not interpolated.
#pragma once

#include <cstddef>
#include <cstdint>
#include <vector>

namespace gs_interp
{
// One GIF transfer as streamed to the GS.
struct Transfer
{
    uint32_t path = 0;
    std::vector<uint8_t> data; // whole GIF packets (multiple of 16 bytes)
};

// Where a vertex position lives inside a transfer.
struct VertexRef
{
    uint32_t offset; // byte offset of the 128-bit packed word or 64-bit register value
    uint8_t format;  // see VertexFormat
};

enum VertexFormat : uint8_t
{
    PackedXYZF2, // packed: X bits 0-15, Y 32-47, Z 68-91 (24 bit)
    PackedXYZ2,  // packed: X bits 0-15, Y 32-47, Z 64-95 (32 bit)
    RegXYZF2,    // register: X 0-15, Y 16-31, Z 32-55 (24 bit)
    RegXYZ2      // register: X 0-15, Y 16-31, Z 32-63 (32 bit)
};

// A GIF tag and its data: the unit of matching.
struct Packet
{
    uint32_t transfer = 0; // index into the frame's transfers
    uint64_t signature = 0;
    uint64_t identity = 0;  // signature + vertex count + texture coordinates
    int32_t cx = 0, cy = 0; // centroid (1/16 pixel)
    bool world = false;     // depth tested: scene geometry, not the HUD or a 2D overlay
    std::vector<VertexRef> vertices;
};

struct Frame
{
    std::vector<Transfer> transfers;
    std::vector<Packet> packets; // filled by analyze()
    uint64_t vertexCount = 0;
};

// Splits the frame's transfers into packets with their vertex positions.
void analyze(Frame &frame);

struct Stats
{
    uint32_t packets = 0;
    uint32_t matched = 0;     // packets of B with a counterpart in A
    uint32_t interpolated = 0; // matched and moved
    uint64_t vertices = 0;
    uint64_t movedVertices = 0;
    bool cut = false; // too little matched: B returned unchanged
};

// Builds the transfers of the frame halfway between a and b (both analyzed).
// t is the position between them (0.5 for the midpoint).
std::vector<Transfer> interpolate(const Frame &a, const Frame &b, float t, Stats *stats = nullptr);
}
