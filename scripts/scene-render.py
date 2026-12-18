"""Renders a captured FFX frame (bridge PGS_DUMP_SCENE + PS2X_FLIP_EE camera) as real 3D
geometry with OpenGL: from the game's own camera (to check the reconstruction) and from another
camera with a sun and a shadow map (what a native renderer can do with the captured world).
Environment only: depth-written, perspective-textured triangles.

usage: tools/texenv/Scripts/python.exe scripts/scene-render.py <scene base> <texture dir> <out prefix>
           [yaw=deg] [pitch=deg] [back=units] [up=units] [sun=x,y,z] [relit=1]
"""
import math
import os
import sys
from pathlib import Path

import moderngl
import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent))
from scene3d import bits, camera, load_scene, unproject  # noqa: E402

W, H = 1024, 832  # 2x the game's 512x416 framebuffer

VS = """
#version 330
uniform vec4 proj;   // fx/half_w, fy/half_h, near, far
in vec3 in_view;     // camera-space position (x right, y down, z forward)
in vec2 in_uv;       // texel coordinates
in vec4 in_color;
in vec3 in_normal;   // camera space
in vec3 in_light;    // light-space position (x, y in [-1, 1], z depth)
out vec2 uv;
out vec4 color;
out vec3 normal;
out vec3 light_pos;
void main()
{
    float w = in_view.z;
    float n = proj.z, f = proj.w;
    gl_Position = vec4(in_view.x * proj.x, -in_view.y * proj.y, (w * (f + n) - 2.0 * f * n) / (f - n), w);
    uv = in_uv;
    color = in_color;
    normal = in_normal;
    light_pos = in_light;
}
"""

FS = """
#version 330
uniform sampler2D tex;
uniform sampler2D shadow_map;
uniform ivec2 wrap;       // GS wrap modes: 0 clamp, 1 repeat, 2 region clamp, 3 region repeat
uniform vec4 region;      // base u, base v, extent u, extent v (texels)
uniform vec4 full;        // texture size u, v; region repeat masks + 1 u, v
uniform vec3 sun;         // camera-space direction towards the sun
uniform float relit;
uniform float aref;       // alpha test: keep alpha >= aref (GS units / 128)
in vec2 uv;
in vec4 color;
in vec3 normal;
in vec3 light_pos;
out vec4 frag;

float wrap_axis(float u, int mode, float base, float extent, float size, float period)
{
    if (mode == 0) return clamp(u, 0.0, size) / extent;
    if (mode == 1) return u / extent;
    if (mode == 2) return (clamp(u, base, base + extent) - base) / extent;
    return mod(u, period) / extent;
}

void main()
{
    vec2 t = vec2(wrap_axis(uv.x, wrap.x, region.x, region.z, full.x, full.z),
                  wrap_axis(uv.y, wrap.y, region.y, region.w, full.y, full.w));
    vec4 c = texture(tex, t);
    float a = c.a * color.a * 2.0;          // texture alpha (255 = 0x80) x vertex alpha (0x80 = 1.0)
    if (a < aref)
        discard;
    vec3 rgb = c.rgb * color.rgb * 2.0;   // GS modulate (0x80 = 1.0)
    if (relit > 0.5)
    {
        vec3 l = light_pos * 0.5 + 0.5;
        float lit = 0.0;
        vec2 texel = 1.0 / vec2(textureSize(shadow_map, 0));
        for (int y = -1; y <= 1; y++)
            for (int x = -1; x <= 1; x++)
                lit += (l.z - 0.002 <= texture(shadow_map, l.xy + vec2(x, y) * texel).r) ? 1.0 : 0.0;
        lit /= 9.0;
        float ndl = max(dot(normalize(normal), sun), 0.0);
        rgb *= 0.45 + 0.85 * ndl * lit;
    }
    frag = vec4(min(rgb, vec3(1.0)), clamp(a, 0.0, 1.0));
}
"""

SHADOW_VS = """
#version 330
in vec3 in_light;
void main() { gl_Position = vec4(in_light.xy, in_light.z * 2.0 - 1.0, 1.0); }
"""
SHADOW_FS = """
#version 330
void main() {}
"""


def rot(yaw, pitch):
    cy, sy = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    cp, sp = math.cos(math.radians(pitch)), math.sin(math.radians(pitch))
    ry = np.array([[cy, 0, -sy], [0, 1, 0], [sy, 0, cy]])
    rx = np.array([[1, 0, 0], [0, cp, sp], [0, -sp, cp]])
    return rx @ ry


def main():
    base, texdir, out = sys.argv[1], sys.argv[2], sys.argv[3]
    opt = dict(kv.split('=') for kv in sys.argv[4:])
    sc = load_scene(base)
    cam = camera(sc)
    view, world, ok = unproject(sc, cam, ofx=int(sc.prims['ofx'][0]), ofy=int(sc.prims['ofy'][0]))
    p = sc.prims
    keep = ok & sc.tme & ~sc.fst & (p['n'] == 3)
    if opt.get('nokey', '0') != '1':
        keep &= p['key_texels'] != 0
    if opt.get('zmsk', '0') != '1':
        keep &= ~sc.zmsk
    idx = np.nonzero(keep)[0]
    print('environment triangles', len(idx), 'of', len(p))

    tri_world = world[idx]                                   # T x 3 x 3
    # Texel coordinates.
    tw = (1 << bits(p['tex0'], 26, 4).astype(int))[idx]
    th = (1 << bits(p['tex0'], 30, 4).astype(int))[idx]
    v = p['v'][idx]
    q = np.where(v['q'] > 0, v['q'], 1.0)
    uv = np.stack([v['s'] / q * tw[:, None], v['t'] / q * th[:, None]], axis=-1)
    rgba = v['rgba'].astype(np.uint32)
    col = np.stack([(rgba >> s) & 0xff for s in (0, 8, 16, 24)], axis=-1).astype(np.float32) / 255.0

    # Normals: face normals averaged over welded positions, facing the game's camera.
    cam_pos = np.linalg.inv(cam.view)[3, :3]
    e1 = tri_world[:, 1] - tri_world[:, 0]
    e2 = tri_world[:, 2] - tri_world[:, 0]
    fn = np.cross(e1, e2)
    fn /= np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-9)
    centre = tri_world.mean(axis=1)
    flip = np.einsum('ij,ij->i', fn, cam_pos - centre) < 0
    fn[flip] *= -1
    weld = np.round(tri_world.reshape(-1, 3) / 2.0).astype(np.int64)
    keys, inv = np.unique(weld, axis=0, return_inverse=True)
    acc = np.zeros((len(keys), 3))
    np.add.at(acc, inv, np.repeat(fn, 3, axis=0))
    vn = acc[inv]
    vn /= np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-9)
    vn = vn.reshape(-1, 3, 3)

    # Cameras: the game's, or moved (in the game camera's space).
    yaw, pitch = float(opt.get('yaw', 0)), float(opt.get('pitch', 0))
    back, upv = float(opt.get('back', 0)), float(opt.get('up', 0))
    R = rot(yaw, pitch)
    m = cam.view
    hom = np.concatenate([tri_world.reshape(-1, 3), np.ones((tri_world.size // 3, 1))], axis=1)
    v_game = (hom @ m)[:, :3]
    v_new = (v_game + np.array([0.0, upv, back])) @ R.T
    n_game = vn.reshape(-1, 3) @ m[:3, :3]
    n_new = n_game @ R.T

    # Sun (world direction towards it; world y points down in FFX) in the new camera's space.
    sun_w = np.array([float(x) for x in opt.get('sun', '0.45,-1.0,0.35').split(',')])
    sun_w /= np.linalg.norm(sun_w)
    sun_v = (sun_w @ m[:3, :3]) @ R.T
    # Light space: orthographic along the sun over the geometry.
    zax = -sun_w
    xax = np.cross([0.0, -1.0, 0.0] if abs(zax[1]) < 0.9 else [1.0, 0.0, 0.0], zax)
    xax /= np.linalg.norm(xax)
    yax = np.cross(zax, xax)
    pw = tri_world.reshape(-1, 3)
    ls = np.stack([pw @ xax, pw @ yax, pw @ zax], axis=1)
    lo, hi = np.percentile(ls, 1, axis=0), np.percentile(ls, 99, axis=0)
    light = (ls - lo) / np.maximum(hi - lo, 1e-6) * np.array([2.0, 2.0, 1.0]) - np.array([1.0, 1.0, 0.0])

    ctx = moderngl.create_standalone_context(require=330)
    prog = ctx.program(vertex_shader=VS, fragment_shader=FS)
    sprog = ctx.program(vertex_shader=SHADOW_VS, fragment_shader=SHADOW_FS)

    data = np.concatenate([v_new, uv.reshape(-1, 2), col.reshape(-1, 4), n_new, light], axis=1).astype('f4')
    vbo = ctx.buffer(data.tobytes())

    # Shadow map.
    smap = ctx.depth_texture((4096, 4096))
    sfbo = ctx.framebuffer(depth_attachment=smap)
    sfbo.use()
    sfbo.clear(depth=1.0)
    ctx.enable(moderngl.DEPTH_TEST)
    svao = ctx.vertex_array(sprog, [(vbo, '3x4 2x4 4x4 3x4 3f', 'in_light')])
    svao.render(moderngl.TRIANGLES)
    smap.compare_func = ''
    smap.filter = (moderngl.NEAREST, moderngl.NEAREST)

    color = ctx.texture((W, H), 4)
    depth = ctx.depth_renderbuffer((W, H))
    fbo = ctx.framebuffer(color_attachments=[color], depth_attachment=depth)
    fbo.use()
    fbo.clear(*[float(c) for c in opt.get('clear', '0.35,0.45,0.55').split(',')], 1.0, depth=1.0)
    ctx.enable(moderngl.DEPTH_TEST)
    ctx.disable(moderngl.CULL_FACE)
    prog['proj'].value = (cam.fx / 256.0, cam.fy / 208.0, 2.0, 20000.0)
    prog['sun'].value = tuple(sun_v / np.linalg.norm(sun_v))
    prog['relit'].value = float(opt.get('relit', 0))
    prog['tex'].value = 0
    prog['shadow_map'].value = 1
    smap.use(1)

    # Draw in the game's order (blending): runs of consecutive triangles with the same state.
    clamp = p['clamp'][idx]
    abe = sc.abe[idx]
    test = p['test'][idx]
    runs = []
    for i in range(len(idx)):
        key = (int(p['key_texels'][idx[i]]), int(p['key_palette'][idx[i]]), int(clamp[i]), int(tw[i]), int(th[i]),
               int(p['key_psm'][idx[i]]), int(p['key_size'][idx[i]]), bool(abe[i]), int(test[i]))
        if runs and runs[-1][0] == key:
            runs[-1][1].append(i)
        else:
            runs.append((key, [i]))
    names = {}
    psm_names = {0: 'ct32', 1: 'ct24', 2: 'ct16', 10: 'ct16s', 19: 't8', 20: 't4', 27: 't8h', 36: 't4hl', 44: 't4hh'}
    missing = 0
    vao_all = ctx.vertex_array(prog, [(vbo, '3f 2f 4f 3f 3f', 'in_view', 'in_uv', 'in_color', 'in_normal', 'in_light')])
    for (texels, palette, clampbits, tws, ths, psm, size, blend, testbits), tris in runs:
        w_, h_ = size & 0xffff, size >> 16
        name = f'{psm_names.get(psm, "psm")}-{w_}x{h_}-{texels:016x}-{palette:016x}.png'
        path = os.path.join(texdir, name)
        if not texels:
            # Unidentified texture: drawn flat red (diagnostic).
            name = '__unidentified__'
            if name not in names:
                names[name] = ctx.texture((1, 1), 4, bytes([255, 0, 0, 255]))
        elif not os.path.exists(path):
            missing += len(tris)
            continue
        if name not in names:
            img = np.array(Image.open(path).convert('RGBA'))
            t = ctx.texture((img.shape[1], img.shape[0]), 4, img.tobytes())
            t.build_mipmaps()
            t.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
            t.anisotropy = 16.0
            names[name] = t
        names[name].use(0)
        c = np.uint64(clampbits)
        wms, wmt = int(bits(c, 0, 2)), int(bits(c, 2, 2))
        minu, maxu = int(bits(c, 4, 10)), int(bits(c, 14, 10))
        minv, maxv = int(bits(c, 24, 10)), int(bits(c, 34, 10))

        def axis(mode, lo_, hi_, full_, extent_):
            if mode == 2:
                return float(lo_), float(hi_ - lo_ + 1), float(full_)
            if mode == 3:
                return float(hi_), float(extent_), float(lo_ + 1)
            return 0.0, float(full_), float(full_)

        bu, eu, pu = axis(wms, minu, maxu, tws, w_)
        bv, ev, pv = axis(wmt, minv, maxv, ths, h_)
        prog['wrap'].value = (wms, wmt)
        prog['region'].value = (bu, bv, eu, ev)
        prog['full'].value = (float(tws), float(ths), pu, pv)
        tb = np.uint64(testbits)
        ate, atst, aref_ = int(bits(tb, 0, 1)), int(bits(tb, 1, 3)), int(bits(tb, 4, 8))
        prog['aref'].value = (aref_ / 128.0 if ate and atst in (5, 6) else 0.004)
        if blend:
            ctx.enable(moderngl.BLEND)
            ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
        else:
            ctx.disable(moderngl.BLEND)
        first = tris[0]
        if tris[-1] - first + 1 == len(tris):
            vao_all.render(moderngl.TRIANGLES, vertices=len(tris) * 3, first=first * 3)
        else:
            for i in tris:
                vao_all.render(moderngl.TRIANGLES, vertices=3, first=i * 3)
    print('textures', len(names), 'triangles without a texture file', missing)
    img = np.frombuffer(fbo.read(components=4), np.uint8).reshape(H, W, 4)[::-1]
    Image.fromarray(img[..., :3]).save(out + '.png')


if __name__ == '__main__':
    main()
