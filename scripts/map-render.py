"""Renders a whole FFX map straight from its disc file (folder 0x13 "MAP1", see ffxmap.py) with
OpenGL: geometry from the file (file units x 10 = world units), textures decoded from a GS VRAM
snapshot of the area (bridge PGS_DUMP_SCENE .vram) using each batch's TEX0/CLAMP/ALPHA from the
file. Environment only.

usage: tools/texenv/Scripts/python.exe scripts/map-render.py <map file> <scene base> <out prefix>
           [view=game|top|moved] [yaw=deg] [pitch=deg] [back=units] [up=units] [texdir=<dump dir>]
           [light=1] [sun=x,y,z (world, towards the sun; y down)] [shafts=<strength>]
           [relief=<normal map dir>] [relief_strength=0.9]
           [pom=<height map dir>] [pom_depth=0.04 (fraction of a texture tile)] [pom_only=<name part,...>]
           [material=<ambientCG-style dir>] [material_on=<name part,...>] [mat_scale=1] [mat_depth=0.02]
           [mat_relief=1.0]

material: a scanned PBR material (Color, NormalDX, Displacement, AmbientOcclusion) replaces the
stones of the named textures: tiled over the texture's own coordinates, tinted to the original's
colours, with parallax depth; a mask from the original's stone layout keeps its painted edges.

light=1: sun shadows from the whole map (alpha-tested casters, so leaves dapple the light) and a
relight that keeps the game's baked vertex lighting as the base: lit surfaces are warmed and
brightened, shadowed ones cooled and darkened, so the average stays near the original. shafts:
light scattered in the air, ray-marched through the shadow map (fixed parameters, no per-frame
statistics).
"""
import importlib.util
import math
import sys
from pathlib import Path

import moderngl
import numpy as np
from PIL import Image, ImageFilter

sys.path.insert(0, str(Path(__file__).parent))
from ffxmap import load_batches  # noqa: E402
from scene3d import camera, load_scene  # noqa: E402

_spec = importlib.util.spec_from_file_location('gsdecode', Path(__file__).parent / 'gs-decode.py')
gsdecode = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gsdecode)

W, H = 1024, 832

VS = """
#version 330
uniform int shadow_pass;
in vec4 in_clip;
in vec2 in_uv;       // normalized texture coordinates (1.0 = texture size)
in vec4 in_color;
in vec3 in_normal;   // world space, unit
in vec3 in_light;    // light space: x, y, z in [-1, 1]
in vec3 in_world;
out vec2 uv;
out vec4 color;
out vec3 normal;
out vec3 light_pos;
out vec3 wpos;
void main()
{
    gl_Position = shadow_pass == 1 ? vec4(in_light, 1.0) : in_clip;
    uv = in_uv;
    color = in_color;
    normal = in_normal;
    light_pos = in_light;
    wpos = in_world;
}
"""

FS = """
#version 330
uniform sampler2D tex;
uniform ivec2 wrap;       // GS wrap modes: 0 repeat, 1 clamp, 2 region clamp, 3 region repeat
uniform vec4 region;      // GS CLAMP: MINU/MINV (or UMSK/VMSK), MAXU/MAXV (or UFIX/VFIX)
uniform vec2 size;        // texture size in texels (TEX0 TW/TH)
uniform vec2 origin;      // texel the image starts at (dumped region textures)
uniform vec2 dsize;       // image size in texels
uniform float aref;
uniform int shadow_pass;
uniform int lighting;
uniform int two_sided;    // foliage cards: lit from either side, some light passes through
uniform int is_sky;       // sky dome: keeps its original look
uniform float foliage_pass;  // fraction of sunlight a leaf card lets through (shadow pass)
uniform sampler2D nrm_tex;   // tangent-space normal map of the texture (same layout)
uniform int has_relief;
uniform float relief_strength;
uniform vec3 relief_light;   // world, towards the key light
uniform vec3 cam_pos;
uniform sampler2D hgt_tex;   // height map (white = high), same layout as the texture
uniform int has_pom;
uniform float pom_depth;     // relief depth as a fraction of the texture tile's world size
uniform int has_mat;         // scanned material replacing the stones (see usage)
uniform sampler2D mat_albedo;
uniform sampler2D mat_normal;
uniform sampler2D mat_height;
uniform sampler2D mat_ao;
uniform sampler2D mat_mask;  // where the original texture is stone (texture layout)
uniform float mat_scale;
uniform float mat_depth;
uniform float mat_relief;
uniform vec3 mat_gain;
uniform sampler2D shadow_map;
uniform vec3 sun;         // world, towards the sun
uniform vec3 sun_color;
uniform vec3 shade_color;
in vec2 uv;
in vec4 color;
in vec3 normal;
in vec3 light_pos;
in vec3 wpos;
out vec4 frag;

// Surface relief on top of the painted lighting: only the difference between bumped and flat
// shading under a soft key light, so crevices darken and edges catch light while the average
// brightness stays the artists'. Tangent frame from screen-space derivatives (no stored tangents).
vec3 apply_relief(vec3 rgb, vec3 nt, vec2 texel_uv, float strength)
{
    vec3 n = normalize(normal);
    if (dot(n, cam_pos - wpos) < 0.0)
        n = -n;
    vec3 dp1 = dFdx(wpos), dp2 = dFdy(wpos);
    vec2 duv1 = dFdx(texel_uv), duv2 = dFdy(texel_uv);
    vec3 dp2perp = cross(dp2, n), dp1perp = cross(n, dp1);
    vec3 T = dp2perp * duv1.x + dp1perp * duv2.x;
    vec3 B = dp2perp * duv1.y + dp1perp * duv2.y;
    float invmax = inversesqrt(max(max(dot(T, T), dot(B, B)), 1e-20));
    vec3 nb = normalize(mat3(T * invmax, B * invmax, n) * nt);
    float flat_l = max(dot(n, relief_light), 0.0);
    float bump_l = max(dot(nb, relief_light), 0.0);
    return rgb * max(1.0 + strength * (bump_l - flat_l), 0.2);
}

const vec2 POISSON[12] = vec2[](vec2(-0.326, -0.406), vec2(-0.840, -0.074), vec2(-0.696, 0.457),
    vec2(-0.203, 0.621), vec2(0.962, -0.195), vec2(0.473, -0.480), vec2(0.519, 0.767),
    vec2(0.185, -0.893), vec2(0.507, 0.064), vec2(0.896, 0.412), vec2(-0.322, -0.933),
    vec2(-0.792, -0.598));

float sun_visibility(vec3 l)
{
    vec3 p = l * 0.5 + 0.5;
    if (any(lessThan(p.xy, vec2(0.0))) || any(greaterThan(p.xy, vec2(1.0))))
        return 1.0;
    vec2 texel = 1.0 / vec2(textureSize(shadow_map, 0));
    float lit = 0.0;
    for (int i = 0; i < 12; i++)
        lit += (p.z - 0.0015 <= texture(shadow_map, p.xy + POISSON[i] * texel * 1.8).r) ? 1.0 : 0.0;
    return lit / 12.0;
}

float wrap_axis(float t, int mode, float lo, float hi, float n)
{
    float u = t * n;
    if (mode == 0) u = mod(u, n);
    else if (mode == 1) u = clamp(u, 0.0, n - 0.5);
    else if (mode == 2) u = clamp(u, lo, hi + 0.5);
    else u = float((int(floor(u)) & int(lo)) | int(hi)) + fract(u);
    return u;
}

vec2 tex_coord(vec2 uvn)
{
    return (vec2(wrap_axis(uvn.x, wrap.x, region.x, region.z, size.x),
                 wrap_axis(uvn.y, wrap.y, region.y, region.w, size.y)) - origin) / dsize;
}

// Parallax occlusion mapping: march the view ray down into the height field. The in-surface
// shift per unit depth comes from screen-space derivatives (world units per texture unit).
float height_at(sampler2D h, bool mapped, vec2 uvn, vec2 gx, vec2 gy)
{
    return textureGrad(h, mapped ? tex_coord(uvn) : uvn, gx, gy).r;
}

vec2 parallax(sampler2D h, bool mapped, vec2 uvn, vec2 gx, vec2 gy, float depth)
{
    vec3 n = normalize(normal);
    if (dot(n, cam_pos - wpos) < 0.0)
        n = -n;
    vec3 dp1 = dFdx(wpos), dp2 = dFdy(wpos);
    vec2 d1 = dFdx(uvn), d2 = dFdy(uvn);
    float det = d1.x * d2.y - d1.y * d2.x;
    if (abs(det) < 1e-14)
        return uvn;
    vec3 Tu = (dp1 * d2.y - dp2 * d1.y) / det;
    vec3 Tv = (dp2 * d1.x - dp1 * d2.x) / det;
    float tile = sqrt(length(Tu) * length(Tv));
    vec3 V = normalize(cam_pos - wpos);
    float vn = max(dot(V, n), 0.25);
    vec3 dir = -(V - n * dot(V, n)) / vn;
    mat2 G = mat2(dot(Tu, Tu), dot(Tu, Tv), dot(Tu, Tv), dot(Tv, Tv));
    vec2 shift = inverse(G) * vec2(dot(Tu, dir), dot(Tv, dir)) * (depth * tile);
    const int STEPS = 32;
    float layer = 1.0 / float(STEPS);
    float depth_ray = 0.0;
    float surf = 1.0 - height_at(h, mapped, uvn, gx, gy);
    float prev_ray = 0.0, prev_surf = surf;
    for (int i = 0; i < STEPS; i++)
    {
        if (depth_ray >= surf)
            break;
        prev_ray = depth_ray;
        prev_surf = surf;
        depth_ray += layer;
        surf = 1.0 - height_at(h, mapped, uvn + shift * depth_ray, gx, gy);
    }
    float a = surf - depth_ray, b = prev_surf - prev_ray;
    float w = clamp(a / (a - b + 1e-6), 0.0, 1.0);
    return uvn + shift * mix(depth_ray, prev_ray, w);
}

void main()
{
    vec2 t0 = tex_coord(uv);
    vec2 gx = dFdx(t0), gy = dFdy(t0);
    vec2 uvm = uv * mat_scale;
    vec2 gxm = dFdx(uvm), gym = dFdy(uvm);
    bool mat_on = has_mat == 1 && shadow_pass == 0;
    float mask = mat_on ? textureGrad(mat_mask, t0, gx, gy).r : 0.0;
    vec2 uvp = uv;
    if (has_pom == 1 && shadow_pass == 0 && is_sky == 0 && !mat_on)
        uvp = parallax(hgt_tex, true, uv, gx, gy, pom_depth);
    vec2 uvmp = uvm;
    if (mat_on)
        uvmp = parallax(mat_height, false, uvm, gxm, gym, mat_depth * mask);
    vec2 t = tex_coord(uvp);
    vec4 c = textureGrad(tex, t, gx, gy);
    if (mat_on)
    {
        vec3 m = textureGrad(mat_albedo, uvmp, gxm, gym).rgb * mat_gain;
        m *= mix(1.0, textureGrad(mat_ao, uvmp, gxm, gym).r, 0.7);
        c.rgb = mix(c.rgb, m, mask);
    }
    float a = c.a * color.a * 2.0;
    if (shadow_pass == 1)
    {
        if (a < 0.5)
            discard;
        // Leaves only partly block the sun: drop a dithered share of foliage casters, so light
        // through one layer of leaves is dappled and several layers add up.
        if (two_sided == 1 && fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233))) * 43758.5453) < foliage_pass)
            discard;
        frag = vec4(0.0);
        return;
    }
    if (a < aref)
        discard;
    vec3 rgb = c.rgb * color.rgb * 2.0;     // the game's look: texture x baked vertex lighting
    if ((has_relief == 1 || mat_on) && is_sky == 0)
    {
        vec3 nt = has_relief == 1 ? textureGrad(nrm_tex, t, gx, gy).xyz * 2.0 - 1.0 : vec3(0.0, 0.0, 1.0);
        if (mat_on)
            nt = normalize(mix(nt, textureGrad(mat_normal, uvmp, gxm, gym).xyz * 2.0 - 1.0, mask));
        rgb = apply_relief(rgb, nt, uv * size, mat_on ? mix(relief_strength, mat_relief, mask) : relief_strength);
    }
    if (lighting == 2)
    {
        frag = vec4(vec3(sun_visibility(light_pos)), 1.0);   // debug: where the sun reaches
        return;
    }
    if (lighting == 1 && is_sky == 0)
    {
        vec3 n = normalize(normal);
        float ndl = dot(n, sun);
        ndl = two_sided == 1 ? abs(ndl) * 0.7 + 0.3 : max(ndl, 0.0);
        float direct = sun_visibility(light_pos) * smoothstep(0.0, 0.35, ndl) * (0.55 + 0.45 * ndl);
        rgb *= mix(shade_color, sun_color, direct);
    }
    frag = vec4(rgb, clamp(a, 0.0, 1.0));
}
"""


POST_VS = """
#version 330
out vec2 ndc;
void main()
{
    vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2) * 2.0 - 1.0;
    ndc = p;
    gl_Position = vec4(p, 0.0, 1.0);
}
"""

# Light scattered by the air: march from the camera to the surface through the sun's shadow map.
# Fixed density/phase (no per-frame statistics), thicker near the ground. Then a soft shoulder
# instead of clipping (relit surfaces can exceed 1).
POST_FS = """
#version 330
uniform sampler2D scene;
uniform sampler2D depth;
uniform sampler2D shadow_map;
uniform vec4 proj;        // fx/256, fy/208, near, far
uniform mat4 view_to_light;
uniform mat4 view_to_world;
uniform vec3 sun_view;    // view space, towards the sun
uniform vec3 sun_color;
uniform float strength;
uniform float ground_y;   // world y of the forest floor (y down)
in vec2 ndc;
out vec4 frag;

float lit(vec3 l)
{
    vec3 p = l * 0.5 + 0.5;
    if (any(lessThan(p.xy, vec2(0.0))) || any(greaterThan(p.xy, vec2(1.0))))
        return 1.0;
    return p.z - 0.002 <= texture(shadow_map, p.xy).r ? 1.0 : 0.0;
}

vec3 shoulder(vec3 x)
{
    vec3 k = vec3(0.78);
    return mix(x, k + (1.0 - k) * (1.0 - exp(-(x - k) / (1.0 - k))), step(k, x));
}

void main()
{
    vec2 tc = ndc * 0.5 + 0.5;
    vec3 col = texture(scene, tc).rgb;
    float d = texture(depth, tc).r;
    float n = proj.z, f = proj.w;
    float zn = d * 2.0 - 1.0;
    float w = min(2.0 * f * n / ((f + n) - zn * (f - n)), 3500.0);
    vec3 vpos = vec3(ndc.x * w / proj.x, -ndc.y * w / proj.y, w);
    if (strength > 0.0)
    {
        const int STEPS = 72;
        float jitter = fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(0.06711056, 0.00583715))));
        vec3 dir = normalize(vpos);
        float cosv = dot(dir, sun_view);
        float g = 0.55;
        float phase = (1.0 - g * g) / pow(1.0 + g * g - 2.0 * g * cosv, 1.5);
        float len = length(vpos);
        float dl = len / float(STEPS);
        float scatter = 0.0, trans = 1.0;
        for (int i = 0; i < STEPS; i++)
        {
            vec3 p = vpos * ((float(i) + jitter) / float(STEPS));
            vec4 wp = view_to_world * vec4(p, 1.0);
            float height = max(ground_y - wp.y, 0.0);
            float density = 1.2e-4 * exp(-height / 450.0);
            vec4 lp = view_to_light * vec4(p, 1.0);
            scatter += trans * density * dl * lit(lp.xyz);
            trans *= exp(-density * dl * 0.6);
        }
        col = col * trans + sun_color * scatter * phase * strength * 0.35;
    }
    frag = vec4(shoulder(col), 1.0);
}
"""


def decode_texture(vram, tex0, cbp_load):
    """RGBA image of a TEX0 texture as the GS samples it (CSM1 palettes, PS2 alpha 0x80 = 1.0
    scaled to 255)."""
    psm = (tex0 >> 20) & 0x3F
    tbp, tbw = tex0 & 0x3FFF, (tex0 >> 14) & 0x3F
    tw, th = 1 << ((tex0 >> 26) & 0xF), 1 << ((tex0 >> 30) & 0xF)
    cpsm, csa = (tex0 >> 51) & 0xF, (tex0 >> 56) & 0x1F
    tcc = (tex0 >> 34) & 1
    clut = None
    if psm in (0x13, 0x1B, 0x14, 0x24, 0x2C):
        # FFX loads a 256-colour CLUT and points 4-bit textures at 16-colour slices (CSA).
        full = gsdecode.clut_entries(vram, cbp_load, cpsm, 256)
        clut = np.array(full if psm in (0x13, 0x1B) else full[csa * 16:csa * 16 + 16], np.uint8)
    img = np.zeros((th, tw, 4), np.uint8)
    for y in range(th):
        for x in range(tw):
            v = gsdecode.read_pixel(vram, psm, tbp, tbw, x, y)
            if clut is not None:
                img[y, x] = clut[v]
            elif psm in (0x02, 0x0A):
                img[y, x] = gsdecode.rgba5551(v)
            else:
                img[y, x] = (v & 255, (v >> 8) & 255, (v >> 16) & 255, (v >> 24) & 255)
    a = img[..., 3].astype(np.uint16)
    img[..., 3] = np.minimum(a * 2, 255) if tcc else 255
    return img


def batch_state(b, prev=None):
    """GS state of a batch from its header A+D list: last TEX0, the CBP a CLUT was loaded from,
    CLAMP, ALPHA, and PRIM from the vertex GIF tag. Registers the header does not set keep the
    previous batch's values (GS state carries over in draw order)."""
    h = b['header']
    st = dict(prev) if prev else dict(tex0=None, cbp=None, clamp=0, alpha=0x44, prim=0)
    for q in range(3, 8):
        reg = int(h[q, 2])
        val = int(h[q, 1]) << 32 | int(h[q, 0])
        if reg in (6, 7):
            if (val >> 61) & 7:
                st['cbp'] = (val >> 37) & 0x3FFF
            st['tex0'] = val
        elif reg in (8, 9):
            st['clamp'] = val
        elif reg in (0x42, 0x43):
            st['alpha'] = val
    tag = int(h[8, 1]) << 32 | int(h[8, 0])
    if (tag >> 46) & 1:
        st['prim'] = (tag >> 47) & 0x7FF
    if st['tex0'] is not None and st['cbp'] is None:
        st['cbp'] = (st['tex0'] >> 37) & 0x3FFF
    return st


def batch_states(bs):
    states, prev = [], None
    for b in bs:
        prev = batch_state(b, prev)
        states.append(prev)
    return states


def rot(yaw, pitch):
    cy, sy = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    cp, sp = math.cos(math.radians(pitch)), math.sin(math.radians(pitch))
    ry = np.array([[cy, 0, -sy], [0, 1, 0], [sy, 0, cy]])
    rx = np.array([[1, 0, 0], [0, cp, sp], [0, -sp, cp]])
    return rx @ ry


def main():
    map_path, scene_base, out = sys.argv[1], sys.argv[2], sys.argv[3]
    opt = dict(kv.split('=') for kv in sys.argv[4:])
    bs = load_batches(open(map_path, 'rb').read())
    sc = load_scene(scene_base)
    cam = camera(sc)
    vram = bytes(sc.vram)

    states = batch_states(bs)
    xyz = np.concatenate([b['xyz'] for b in bs]).astype(np.float64) * 10.0
    uv = np.concatenate([b['uv'] for b in bs]).astype(np.float32) / 4096.0
    col = np.concatenate([b['rgba'] for b in bs]).astype(np.float32) / 255.0
    first = np.cumsum([0] + [b['n'] for b in bs])
    # Sky: pieces whose bounds span (nearly) the whole map, i.e. the dome around the area. It casts
    # no shadow and keeps its look.
    pieces = {}
    for i, b in enumerate(bs):
        seg = xyz[first[i]:first[i + 1]]
        lo_hi = pieces.get(b['piece'])
        pieces[b['piece']] = (np.minimum(lo_hi[0], seg.min(0)), np.maximum(lo_hi[1], seg.max(0))) if lo_hi else (seg.min(0), seg.max(0))
    map_diag = np.linalg.norm(xyz.max(0) - xyz.min(0))
    sky_pieces = {k for k, (lo_, hi_) in pieces.items() if np.linalg.norm(hi_ - lo_) > 0.8 * map_diag}
    sky = np.array([b['piece'] in sky_pieces for b in bs])
    # Backdrop: other very large pieces (cliffs/scenery around the playable area).
    backdrop_pieces = {k for k, (lo_, hi_) in pieces.items() if np.linalg.norm(hi_ - lo_) > 0.3 * map_diag} - sky_pieces
    backdrop = np.array([b['piece'] in backdrop_pieces for b in bs])
    print('sky pieces', sorted(sky_pieces), 'batches', int(sky.sum()))
    print('batches', len(bs), 'triangles', len(xyz) // 3)

    view = opt.get('view', 'game')
    hom = np.concatenate([xyz, np.ones((len(xyz), 1))], axis=1)
    near, far = 2.0, 40000.0
    lighting = int(opt.get('light', '0'))

    # Normals from the file's winding (FFX culls back faces, so opaque meshes wind consistently),
    # oriented so floors face up (world y points down), smoothed over welded positions; vertices
    # where opposite faces meet (double-sided cards) keep their face normal.
    tri = xyz.reshape(-1, 3, 3)
    fn = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    if fn[:, 1].sum() > 0:
        fn = -fn
    fa = np.linalg.norm(fn, axis=1, keepdims=True)
    face = fn / np.maximum(fa, 1e-9)
    weld = np.round(xyz / 1.0).astype(np.int64)
    _, inv = np.unique(weld, axis=0, return_inverse=True)
    inv = inv.ravel()
    acc = np.zeros((inv.max() + 1, 3))
    tot = np.zeros(inv.max() + 1)
    np.add.at(acc, inv, np.repeat(fn, 3, axis=0))
    np.add.at(tot, inv, np.repeat(fa[:, 0], 3))
    nrm = acc[inv]
    good = np.linalg.norm(nrm, axis=1) > 0.3 * tot[inv]
    nrm = np.where(good[:, None], nrm, np.repeat(face, 3, axis=0))
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-9)

    ground = np.repeat(~sky, [b['n'] for b in bs])

    def light_space(sun):
        """World -> light clip space (orthographic along the sun over the map without the sky)."""
        zax = -sun
        xax = np.cross([0.0, 0.0, 1.0] if abs(zax[2]) < 0.9 else [1.0, 0.0, 0.0], zax)
        xax /= np.linalg.norm(xax)
        yax = np.cross(zax, xax)
        basis = np.eye(4)
        basis[:3, :3] = np.stack([xax, yax, zax], axis=1)
        ls = (hom @ basis)[:, :3]
        llo, lhi = ls[ground].min(axis=0) - 10, ls[ground].max(axis=0) + 10
        scale = np.diag(list(2.0 / (lhi - llo)) + [1.0])
        scale[3, :3] = -llo * 2.0 / (lhi - llo) - 1.0
        return basis @ scale

    # Sun: given (world, towards it), 'infer' (direction best matching the baked lighting; the woods'
    # baked light turned out painterly, not sun-shaped), or by default placed relative to the game
    # camera: <elevation> degrees up, <azimuth> degrees right of where the camera looks.
    sun_opt = opt.get('sun', '55,50')
    if sun_opt == 'infer':
        sun = np.array([0.0, -1.0, 0.0])
    elif sun_opt.count(',') == 1:
        elev, az = (math.radians(float(x)) for x in sun_opt.split(','))
        fwd = np.linalg.inv(cam.view)[2, :3]
        fwd = np.array([fwd[0], 0.0, fwd[2]]) / max(np.hypot(fwd[0], fwd[2]), 1e-9)
        right = np.array([-fwd[2], 0.0, fwd[0]])
        hdir = fwd * math.cos(az) + right * math.sin(az)
        sun = hdir * math.cos(elev) + np.array([0.0, -math.sin(elev), 0.0])
    else:
        sun = np.array([float(x) for x in sun_opt.split(',')])
    sun /= np.linalg.norm(sun)
    world_to_light = light_space(sun)
    light = (hom @ world_to_light)[:, :3]

    if view == 'top':
        lo, hi = np.percentile(xyz, 0.5, axis=0), np.percentile(xyz, 99.5, axis=0)
        cx, cz = (lo[0] + hi[0]) / 2, (lo[2] + hi[2]) / 2
        half = max(hi[0] - lo[0], (hi[2] - lo[2]) * W / H) / 2 * 1.04
        clip = np.stack([(xyz[:, 0] - cx) / half, (xyz[:, 2] - cz) / (half * H / W),
                         (xyz[:, 1] - lo[1]) / (hi[1] - lo[1] + 1) * 2 - 1, np.ones(len(xyz))], axis=1)
        world_to_view = None
    else:
        world_to_view = cam.view.copy()
        if view == 'moved':
            T = np.eye(4)
            T[3, :3] = [0.0, float(opt.get('up', 0)), float(opt.get('back', 0))]
            R4 = np.eye(4)
            R4[:3, :3] = rot(float(opt.get('yaw', 0)), float(opt.get('pitch', 0))).T
            world_to_view = world_to_view @ T @ R4
        v = (hom @ world_to_view)[:, :3]
        w = v[:, 2]
        clip = np.stack([v[:, 0] * cam.fx / 256.0, -v[:, 1] * cam.fy / 208.0,
                         (w * (far + near) - 2 * far * near) / (far - near), w], axis=1)

    ctx = moderngl.create_standalone_context(require=330)
    prog = ctx.program(vertex_shader=VS, fragment_shader=FS)
    data = np.concatenate([clip, uv, col, nrm, xyz], axis=1).astype('f4')
    vbo = ctx.buffer(data.tobytes())
    lbo = ctx.buffer(light.astype('f4').tobytes())
    vao = ctx.vertex_array(prog, [(vbo, '4f 2f 4f 3f 3f', 'in_clip', 'in_uv', 'in_color', 'in_normal', 'in_world'),
                                  (lbo, '3f', 'in_light')])
    # Relief: normal maps named like the texture dumps; key light from above, a little from the
    # camera's left and from behind it.
    relief_dir = Path(opt['relief']) if opt.get('relief') else None
    prog['nrm_tex'].value = 3
    prog['relief_strength'].value = float(opt.get('relief_strength', '0.9'))
    if world_to_view is not None:
        v2w = np.linalg.inv(world_to_view)
        cam_pos = v2w[3, :3]
        left, back = -v2w[0, :3], -v2w[2, :3]
    else:
        cam_pos = np.array([0.0, -1e5, 0.0])
        left, back = np.array([-1.0, 0.0, 0.0]), np.array([0.0, 0.0, -1.0])
    rl = np.array([0.0, -1.0, 0.0]) + 0.55 * left + 0.35 * back
    prog['relief_light'].value = tuple(rl / np.linalg.norm(rl))
    prog['cam_pos'].value = tuple(cam_pos)
    normal_maps = {}
    pom_dir = Path(opt['pom']) if opt.get('pom') else None
    pom_only = [x for x in opt.get('pom_only', '').split(',') if x]
    prog['hgt_tex'].value = 4
    prog['pom_depth'].value = float(opt.get('pom_depth', '0.04'))
    height_maps = {}
    mat = None
    if opt.get('material'):
        md = Path(opt['material'])

        def mfile(kind):
            return next(iter(sorted(md.glob('*_%s.png' % kind))))

        def gl_tex(arr, comps):
            t_ = ctx.texture((arr.shape[1], arr.shape[0]), comps, np.ascontiguousarray(arr).tobytes())
            t_.build_mipmaps()
            t_.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
            t_.anisotropy = 16.0
            t_.repeat_x = t_.repeat_y = True
            return t_

        col_m = np.array(Image.open(mfile('Color')).convert('RGB'))
        disp = np.array(Image.open(mfile('Displacement'))).astype(np.float32)
        if disp.ndim == 3:
            disp = disp[..., 0]
        disp = (disp - disp.min()) / max(disp.max() - disp.min(), 1e-6)
        mat = dict(albedo=gl_tex(col_m, 3), normal=gl_tex(np.array(Image.open(mfile('NormalDX')).convert('RGB')), 3),
                   height=gl_tex((disp * 255).astype(np.uint8), 1),
                   ao=gl_tex(np.array(Image.open(mfile('AmbientOcclusion')).convert('L')), 1),
                   mean=col_m.reshape(-1, 3).astype(np.float64).mean(0) / 255.0)
        print('material', md.name)
    mat_on = [x for x in opt.get('material_on', '').split(',') if x]
    prog['mat_albedo'].value, prog['mat_normal'].value, prog['mat_height'].value = 5, 6, 7
    prog['mat_ao'].value, prog['mat_mask'].value = 8, 9
    prog['mat_scale'].value = float(opt.get('mat_scale', '1'))
    prog['mat_depth'].value = float(opt.get('mat_depth', '0.02'))
    prog['mat_relief'].value = float(opt.get('mat_relief', '1.0'))
    mat_masks = {}
    ctx.disable(moderngl.CULL_FACE)
    prog['tex'].value = 0
    prog['shadow_map'].value = 1
    prog['foliage_pass'].value = float(opt.get('foliage_pass', '0.7'))
    prog['lighting'].value = int(lighting)
    prog['sun'].value = tuple(sun)
    prog['sun_color'].value = tuple(float(x) for x in opt.get('sun_color', '1.42,1.28,1.05').split(','))
    prog['shade_color'].value = tuple(float(x) for x in opt.get('shade_color', '0.60,0.66,0.78').split(','))

    # Textures as the GS sampled them during the captured frame (the bridge's texture dump, named
    # by content), by TEX0 and CLAMP: exact even where the end-of-frame VRAM no longer holds them
    # (FFX swaps menu graphics into the map texture area after drawing the map).
    dumped = {}
    if opt.get('texdir'):
        psm_names = {0: 'ct32', 1: 'ct24', 2: 'ct16', 10: 'ct16s', 19: 't8', 20: 't4', 27: 't8h', 36: 't4hl', 44: 't4hh'}
        pr = sc.prims
        for k in np.nonzero(sc.tme & (pr['key_texels'] != 0))[0]:
            size = int(pr['key_size'][k])
            name = '%s-%dx%d-%016x-%016x.png' % (psm_names.get(int(pr['key_psm'][k]), 'psm'), size & 0xFFFF, size >> 16,
                                                int(pr['key_texels'][k]), int(pr['key_palette'][k]))
            path = Path(opt['texdir']) / name
            if path.exists():
                t0 = int(pr['tex0'][k]) & ~(7 << 61)
                dumped.setdefault((t0, int(pr['clamp'][k])), path)
                dumped.setdefault((t0, None), path)

    textures = {}
    used = {'dump': 0, 'vram': 0}
    order = [i for i in range(len(bs)) if not (states[i]['prim'] >> 6) & 1] + \
            [i for i in range(len(bs)) if (states[i]['prim'] >> 6) & 1]

    def textures_two_sided(i):
        st = states[i]
        if st['tex0'] is None:
            return False
        t0, c = st['tex0'] & ~(7 << 61), st['clamp']
        path = dumped.get((t0, c)) or dumped.get((t0, None))
        key = path or (t0, st['cbp'])
        if key not in textures:
            return False
        return bool(textures[key][3])

    def draw(shadow):
      prog['shadow_pass'].value = int(shadow)
      for i in order:
          if shadow and sky[i]:
              continue
          prog['is_sky'].value = int(sky[i])
          st = states[i]
          if st['tex0'] is None:
              continue
          t0, c = st['tex0'] & ~(7 << 61), st['clamp']
          path = dumped.get((t0, c)) or dumped.get((t0, None))
          key = path or (t0, st['cbp'])
          if key not in textures:
              img = np.array(Image.open(path).convert('RGBA')) if path else decode_texture(vram, st['tex0'], st['cbp'])
              t = ctx.texture((img.shape[1], img.shape[0]), 4, img.tobytes())
              t.build_mipmaps()
              t.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
              t.anisotropy = 16.0
              # Cards with cut-out alpha (leaves, ferns, grass) are lit from both sides.
              textures[key] = (t, img.shape[1], img.shape[0], float((img[..., 3] < 128).mean()) > 0.02)
              if opt.get('dumptex') and not path:
                  Path(opt['dumptex']).mkdir(parents=True, exist_ok=True)
                  Image.fromarray(img).save(Path(opt['dumptex']) / ('%016x-%04x.png' % key))
          if not shadow:
              used['dump' if path else 'vram'] += 1
          t, iw, ih, _ = textures[key]
          if path is not None:
              # The dump's size is in its name; replacement images may be upscaled.
              iw, ih = (int(x) for x in Path(path).name.split('-')[1].split('x'))
          t.use(0)
          nmap = None
          if relief_dir is not None and path is not None:
              if path not in normal_maps:
                  npath = relief_dir / Path(path).name
                  if npath.exists():
                      nimg = np.array(Image.open(npath).convert('RGB'))
                      nt = ctx.texture((nimg.shape[1], nimg.shape[0]), 3, nimg.tobytes())
                      nt.build_mipmaps()
                      nt.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
                      normal_maps[path] = nt
                  else:
                      normal_maps[path] = None
              nmap = normal_maps[path]
          if nmap is not None:
              nmap.use(3)
          prog['has_relief'].value = int(nmap is not None and not shadow)
          hmap = None
          if pom_dir is not None and path is not None and not textures[key][3] and                   (not pom_only or any(x in Path(path).name for x in pom_only)):
              if path not in height_maps:
                  hpath = pom_dir / Path(path).name
                  if hpath.exists():
                      # Height from the model is noisy (moss and grass grain): smooth it, then
                      # shape it into flat-topped stones with bevelled edges plus a little detail.
                      hi_img = Image.open(hpath).convert('L')
                      blur = float(opt.get('pom_blur', '0.006')) * hi_img.width
                      h = np.array(hi_img.filter(ImageFilter.GaussianBlur(blur))).astype(np.float32)
                      hd = np.array(hi_img.filter(ImageFilter.GaussianBlur(blur * 0.4))).astype(np.float32)
                      lo_h, hi_h = np.percentile(h, 30), np.percentile(h, 75)
                      x = np.clip((h - lo_h) / max(hi_h - lo_h, 1.0), 0, 1)
                      plateau = x * x * (3 - 2 * x)
                      detail = (hd - h) / max(hi_h - lo_h, 1.0)
                      h = np.clip(0.85 * plateau + 0.15 * (0.5 + detail), 0, 1)
                      ht = ctx.texture((h.shape[1], h.shape[0]), 1, (h * 255).astype(np.uint8).tobytes())
                      ht.build_mipmaps()
                      ht.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
                      height_maps[path] = ht
                  else:
                      height_maps[path] = None
              hmap = height_maps[path]
          if hmap is not None:
              hmap.use(4)
          prog['has_pom'].value = int(hmap is not None and not shadow)
          use_mat = mat is not None and path is not None and not shadow and any(x in Path(path).name for x in mat_on)
          if use_mat:
              if path not in mat_masks:
                  # Stone area of the original: its height, blurred to a region and thresholded;
                  # tint = the original's colour there over the material's mean colour.
                  orig = np.array(Image.open(path).convert('RGB')).astype(np.float64) / 255.0
                  hsrc = (pom_dir / Path(path).name) if pom_dir is not None else None
                  if hsrc is not None and hsrc.exists():
                      hh = Image.open(hsrc).convert('L').resize((orig.shape[1], orig.shape[0]))
                  else:
                      green = orig[..., 1] - (orig[..., 0] + orig[..., 2]) / 2
                      hh = Image.fromarray((np.clip(0.5 - green * 4, 0, 1) * 255).astype(np.uint8))
                  hb = np.array(hh.filter(ImageFilter.GaussianBlur(orig.shape[1] * 0.04))).astype(np.float64)
                  lo_m, hi_m = np.percentile(hb, 35), np.percentile(hb, 65)
                  mk = np.clip((hb - lo_m) / max(hi_m - lo_m, 1.0), 0, 1)
                  mk = mk * mk * (3 - 2 * mk)
                  w_ = mk[..., None]
                  orig_mean = (orig * w_).reshape(-1, 3).sum(0) / max(w_.sum(), 1e-6)
                  gain = np.clip(1.0 + 0.75 * (orig_mean / np.maximum(mat['mean'], 1e-3) - 1.0), 0.4, 2.0)
                  mt = ctx.texture((mk.shape[1], mk.shape[0]), 1, (mk * 255).astype(np.uint8).tobytes())
                  mt.build_mipmaps()
                  mt.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
                  mat_masks[path] = (mt, gain)
                  print('material on', Path(path).name, 'stone area %.0f%%' % (100 * mk.mean()), 'tint', np.round(gain, 2).tolist())
              mt, gain = mat_masks[path]
              mt.use(9)
              mat['albedo'].use(5)
              mat['normal'].use(6)
              mat['height'].use(7)
              mat['ao'].use(8)
              prog['mat_gain'].value = tuple(gain)
          prog['has_mat'].value = int(use_mat)
          tw, th = 1 << ((t0 >> 26) & 0xF), 1 << ((t0 >> 30) & 0xF)
          wms, wmt = c & 3, (c >> 2) & 3
          lo_u, lo_v, hi_u, hi_v = (c >> 4) & 0x3FF, (c >> 24) & 0x3FF, (c >> 14) & 0x3FF, (c >> 34) & 0x3FF
          prog['wrap'].value = (wms, wmt)
          prog['region'].value = (lo_u, lo_v, hi_u, hi_v)
          prog['size'].value = (tw, th)
          # Dumped textures cover the effective rectangle: the clamp region (mode 2), the fixed
          # bits' block (mode 3) or the whole texture.
          ou =lo_u if (path and wms == 2) else hi_u if (path and wms == 3) else 0
          ov = lo_v if (path and wmt == 2) else hi_v if (path and wmt == 3) else 0
          du = (hi_u - lo_u + 1) if (path and wms == 2) else (iw if path and wms == 3 else tw)
          dv = (hi_v - lo_v + 1) if (path and wmt == 2) else (ih if path and wmt == 3 else th)
          prog['origin'].value = (ou, ov)
          prog['dsize'].value = (du, dv)
          blend = (st['prim'] >> 6) & 1
          prog['aref'].value = 0.004 if blend else 0.5
          prog['two_sided'].value = int(textures[key][3])
          if blend and not shadow:
              ctx.enable(moderngl.BLEND)
              ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
          else:
              ctx.disable(moderngl.BLEND)
          vao.render(moderngl.TRIANGLES, vertices=int(first[i + 1] - first[i]), first=int(first[i]))
    if lighting and sun_opt == 'infer':
        # The artists' sun: the direction whose sunlit vertices best match the brightly baked ones.
        lum = (col[:, :3] @ np.array([0.3, 0.59, 0.11]))
        sres = 2048
        stex = ctx.depth_texture((sres, sres))
        sfbo = ctx.framebuffer(depth_attachment=stex)
        sfbo.use()
        draw(True)   # loads the textures (foliage flags)
        # Scored on solid surfaces only: foliage cards' baked colours say little about the sun.
        sel = ground & np.repeat([not textures_two_sided(i) and not backdrop[i] for i in range(len(bs))], [b['n'] for b in bs])
        best = None
        for elev in (30, 42, 54, 66, 78):
            for az in range(0, 360, 15):
                e, a = math.radians(elev), math.radians(az)
                cand = np.array([math.cos(e) * math.cos(a), -math.sin(e), math.cos(e) * math.sin(a)])
                m = light_space(cand)
                lc = (hom @ m)[:, :3]
                lbo.write(lc.astype('f4').tobytes())
                sfbo.use()
                sfbo.clear(depth=1.0)
                ctx.enable(moderngl.DEPTH_TEST)
                ctx.disable(moderngl.BLEND)
                draw(True)
                dm = np.frombuffer(stex.read(), np.float32).reshape(sres, sres)
                pp = lc[sel] * 0.5 + 0.5
                px = np.clip((pp[:, 0] * sres).astype(int), 0, sres - 1)
                py = np.clip((pp[:, 1] * sres).astype(int), 0, sres - 1)
                vis = (pp[:, 2] - 0.003 <= dm[py, px]).astype(np.float64)
                ndl = np.clip(nrm[sel] @ cand, 0, 1)
                direct = vis * np.minimum(ndl / 0.35, 1.0)
                score = np.corrcoef(direct, lum[sel])[0, 1]
                if opt.get("sun_debug"):
                    print("  elev %d az %3d lit %.3f corr %.3f" % (elev, az, direct.mean(), score))
                if best is None or score > best[0]:
                    best = (score, cand, direct.mean())
        score, sun, lit_fraction = best
        print('inferred sun', np.round(sun, 3).tolist(), 'correlation with baked lighting %.3f, lit fraction %.2f' % (score, lit_fraction))
        world_to_light = light_space(sun)
        light = (hom @ world_to_light)[:, :3]
        lbo.write(light.astype('f4').tobytes())
        prog['sun'].value = tuple(sun)
        # Sun and shade levels for this map: keep the average brightness of the original.
        if 'sun_color' not in opt:
            tint_sun, tint_shade = np.array([1.0, 0.92, 0.76]), np.array([0.86, 0.93, 1.08])
            ratio = float(opt.get('contrast', '2.1'))
            shade = 1.0 / ((1.0 - lit_fraction) + ratio * lit_fraction)
            prog['sun_color'].value = tuple(tint_sun * shade * ratio / tint_sun.mean())
            prog['shade_color'].value = tuple(tint_shade * shade / tint_shade.mean())
            print('sun level %.2f shade level %.2f' % (shade * ratio, shade))

    if lighting and sun_opt != 'infer' and 'sun_color' not in opt:
        lum_sel = ground & np.repeat(~backdrop, [b['n'] for b in bs])
        sres = 2048
        stex = ctx.depth_texture((sres, sres))
        sfbo = ctx.framebuffer(depth_attachment=stex)
        sfbo.use()
        sfbo.clear(depth=1.0)
        ctx.enable(moderngl.DEPTH_TEST)
        ctx.disable(moderngl.BLEND)
        draw(True)
        dm = np.frombuffer(stex.read(), np.float32).reshape(sres, sres)
        pp = light[lum_sel] * 0.5 + 0.5
        px = np.clip((pp[:, 0] * sres).astype(int), 0, sres - 1)
        py = np.clip((pp[:, 1] * sres).astype(int), 0, sres - 1)
        lit_fraction = float(((pp[:, 2] - 0.003 <= dm[py, px]) * np.clip(nrm[lum_sel] @ sun / 0.35, 0, 1)).mean())
        tint_sun, tint_shade = np.array([1.0, 0.92, 0.76]), np.array([0.86, 0.93, 1.08])
        ratio = float(opt.get('contrast', '2.1'))
        shade = 1.0 / ((1.0 - lit_fraction) + ratio * lit_fraction)
        prog['sun_color'].value = tuple(tint_sun * shade * ratio / tint_sun.mean())
        prog['shade_color'].value = tuple(tint_shade * shade / tint_shade.mean())
        print('sun', np.round(sun, 3).tolist(), 'lit fraction %.2f sun level %.2f shade level %.2f' % (lit_fraction, shade * ratio, shade))

    smap = ctx.depth_texture((6144, 6144))
    if lighting:
        sfbo = ctx.framebuffer(depth_attachment=smap)
        sfbo.use()
        sfbo.clear(depth=1.0)
        ctx.enable(moderngl.DEPTH_TEST)
        ctx.disable(moderngl.BLEND)
        draw(True)
        if opt.get('smap_out'):
            dm = np.frombuffer(smap.read(), np.float32).reshape(6144, 6144)[::-1]
            print('shadow map depth min %.4f median %.4f max %.4f, cleared %.1f%%' % (dm.min(), np.median(dm), dm.max(), 100 * (dm >= 1.0).mean()))
            Image.fromarray((np.clip(dm, 0, 1) * 255).astype(np.uint8)[::8, ::8]).save(opt['smap_out'])
    smap.compare_func = ''
    smap.filter = (moderngl.NEAREST, moderngl.NEAREST)
    smap.use(1)

    color = ctx.texture((W, H), 4, dtype='f2')
    depth = ctx.depth_texture((W, H))
    fbo = ctx.framebuffer(color_attachments=[color], depth_attachment=depth)
    fbo.use()
    fbo.clear(0.35, 0.45, 0.55, 1.0, depth=1.0)
    ctx.enable(moderngl.DEPTH_TEST)
    draw(False)
    print('textures', len(textures), 'batches drawn with captured textures', used['dump'], 'with VRAM-decoded', used['vram'])

    # Post: light shafts (perspective views with lighting) and the soft shoulder.
    post = ctx.program(vertex_shader=POST_VS, fragment_shader=POST_FS)
    out_tex = ctx.texture((W, H), 4)
    ofbo = ctx.framebuffer(color_attachments=[out_tex])
    ofbo.use()
    ctx.disable(moderngl.DEPTH_TEST)
    ctx.disable(moderngl.BLEND)
    color.use(0)
    depth.compare_func = ''
    depth.use(2)
    post['scene'].value = 0
    post['shadow_map'].value = 1
    post['depth'].value = 2
    post['proj'].value = (cam.fx / 256.0, cam.fy / 208.0, near, far)
    shafts = float(opt.get('shafts', '1' if lighting else '0'))
    if world_to_view is not None and lighting and shafts > 0:
        view_to_world = np.linalg.inv(world_to_view)
        post['view_to_world'].value = tuple(view_to_world.ravel())
        post['view_to_light'].value = tuple((view_to_world @ world_to_light).ravel())
        sv = sun @ world_to_view[:3, :3]
        post['sun_view'].value = tuple(sv / np.linalg.norm(sv))
        post['sun_color'].value = tuple(float(x) for x in opt.get('shaft_color', '1.0,0.88,0.62').split(','))
        post['ground_y'].value = float(np.percentile(xyz[:, 1], 90))
        post['strength'].value = shafts
    else:
        post['strength'].value = 0.0
    ctx.vertex_array(post, []).render(moderngl.TRIANGLES, vertices=3)
    img = np.frombuffer(ofbo.read(components=4), np.uint8).reshape(H, W, 4)[::-1]
    Image.fromarray(img[..., :3]).save(out + '.png')


if __name__ == '__main__':
    main()
