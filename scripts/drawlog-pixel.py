"""Lists the draws in a PS2X_GS_DRAWLOG capture that cover a framebuffer pixel.

Usage: python drawlog-pixel.py <ps2x_drawlog.txt> <x> <y> [fbp hex]

Coordinates are framebuffer pixels (window-relative, i.e. after XYOFFSET).
For each covering triangle/sprite the draw header and the interpolated
texture coordinate at the pixel are printed, newest last.
"""
import re
import sys

DRAW = re.compile(r"^draw (\d+) (.*)$")
VERT = re.compile(r"^  v x=([-\d.]+) y=([-\d.]+) z=(\S+) rgba=(\S+) stq=([^ ]+) uv=([^ ]+) fog=(\d+)")


def field(header, name):
    m = re.search(r"\b" + name + r"=(\S+)", header)
    return m.group(1) if m else ""


def parse(path):
    draws = []
    current = None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = DRAW.match(line)
            if m:
                current = {"index": int(m.group(1)), "header": m.group(2), "verts": []}
                draws.append(current)
                continue
            m = VERT.match(line)
            if m and current is not None:
                s, t, q = (float(v) for v in m.group(5).split(","))
                u, v = (float(c) for c in m.group(6).split(","))
                current["verts"].append({"x": float(m.group(1)), "y": float(m.group(2)), "rgba": m.group(4),
                                         "s": s, "t": t, "q": q, "u": u, "v": v})
    return draws


def barycentric(px, py, a, b, c):
    det = (b["y"] - c["y"]) * (a["x"] - c["x"]) + (c["x"] - b["x"]) * (a["y"] - c["y"])
    if abs(det) < 1e-9:
        return None
    l1 = ((b["y"] - c["y"]) * (px - c["x"]) + (c["x"] - b["x"]) * (py - c["y"])) / det
    l2 = ((c["y"] - a["y"]) * (px - c["x"]) + (a["x"] - c["x"]) * (py - c["y"])) / det
    l3 = 1.0 - l1 - l2
    if min(l1, l2, l3) < -1e-6:
        return None
    return l1, l2, l3


def main():
    path, x, y = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
    want_fbp = sys.argv[4].lower() if len(sys.argv) > 4 else None
    for d in parse(path):
        h = d["header"]
        if want_fbp and field(h, "frame").split("/")[0] != want_fbp:
            continue
        ofx, ofy = (float(c) for c in field(h, "ofs").split(","))
        px, py = x + ofx + 0.5, y + ofy + 0.5
        verts = d["verts"]
        prim = int(field(h, "prim"))
        hit = None
        if prim == 6 and len(verts) == 2:
            a, b = verts
            if min(a["x"], b["x"]) <= px < max(a["x"], b["x"]) and min(a["y"], b["y"]) <= py < max(a["y"], b["y"]):
                fx = (px - a["x"]) / (b["x"] - a["x"]) if b["x"] != a["x"] else 0.0
                fy = (py - a["y"]) / (b["y"] - a["y"]) if b["y"] != a["y"] else 0.0
                hit = (fx, fy)
                u = a["u"] + (b["u"] - a["u"]) * fx
                v = a["v"] + (b["v"] - a["v"]) * fy
                s = a["s"] + (b["s"] - a["s"]) * fx
                t = a["t"] + (b["t"] - a["t"]) * fy
                tex = f"uv=({u:.2f},{v:.2f}) st=({s:.4f},{t:.4f})"
        elif len(verts) == 3:
            lam = barycentric(px, py, *verts)
            if lam:
                hit = lam
                u = sum(l * v["u"] for l, v in zip(lam, verts))
                vv = sum(l * v["v"] for l, v in zip(lam, verts))
                q = sum(l * v["q"] for l, v in zip(lam, verts))
                s = sum(l * v["s"] for l, v in zip(lam, verts)) / q if q else 0.0
                t = sum(l * v["t"] for l, v in zip(lam, verts)) / q if q else 0.0
                tex = f"uv=({u:.2f},{vv:.2f}) st/q=({s:.4f},{t:.4f}) rgba0={verts[0]['rgba']}"
        if hit:
            print(f"draw {d['index']}: {h}")
            print(f"    at pixel: {tex}")


if __name__ == "__main__":
    main()
