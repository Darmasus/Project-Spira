"""Builds Final Fantasy X (PS2, USA, SLUS-20312) for Windows from your own disc image.

    python build.py --iso "D:\\Games\\Final Fantasy X (USA).iso" [--out "<folder>"] [--jobs N]
                    [--from STEP] [--only STEP] [--list]

Nothing of the game is in this repository: every step below reads your disc and writes
generated files into this folder (ignored by git). Result: a "Final Fantasy X" folder with
"Final Fantasy X.exe" (saves and settings go to Documents\\My Games\\Final Fantasy X).

Needs: Windows 10/11 x64, Visual Studio 2022 or newer (or its Build Tools) with the C++
workload, Python 3.10+, git, an internet connection (upstream sources and libraries), about
40 GB free. The first full build takes about an hour.
Each step logs to build/logs/<step>.log and is skipped next time once done (--from to redo).
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build"
LOGS = BUILD / "logs"
STATE = BUILD / "state"
PS2RECOMP = ROOT / "tools" / "PS2Recomp"
PARALLEL_GS = ROOT / "tools" / "parallel-gs"
BRIDGE = ROOT / "tools" / "pgs-bridge"
EXTRACTED = ROOT / "extracted"
US_ELF_SHA1 = "0954b6b25b996299b10c18be585e6d42dcfcbc56"  # SLUS_203.12 of the USA disc
# Upstream projects, fetched at these commits and patched (port/patches, scripts/make-patches.py)
UPSTREAM = [
    (PS2RECOMP, "https://github.com/ran-j/PS2Recomp.git", "eb8688b2fd191129f103a39543002c005b33409c", ["ps2recomp-ffx.patch"]),
    (PARALLEL_GS, "https://github.com/Arntzen-Software/parallel-gs.git", "cc6184af7e0c03da603045ca371ffa5dae9b0655",
     ["parallel-gs-ffx.patch", ("Granite", "granite-ffx.patch")]),
]
# The runner's build options (same as the tested build; tests and studio off)
RUNNER_OPTIONS = ["-DPS2X_BUILD_RECOMP=ON", "-DPS2X_BUILD_RUNTIME=ON", "-DPS2X_BUILD_ANALYZER=ON", "-DPS2X_BUILD_TEST=OFF",
                  "-DPS2X_BUILD_STUDIO=OFF", "-DPS2X_ENABLE_SCCACHE=OFF", "-DPS2X_SHOW_WINDOWS_CONSOLE=OFF",
                  "-DPS2X_ENABLE_DEBUG_UI=ON", "-DPS2X_ENABLE_FFMPEG=ON", "-DPS2X_ENABLE_RUNNER_PCH=ON",
                  "-DPS2X_ENABLE_RUNNER_UNITY_BUILD=ON", "-DPS2X_IOP_AOT_TEST=OFF", "-DPS2X_IOP_BUILD_TESTS=OFF"]
MODULES = [  # code modules recompiled ahead of time: (name, disc file, size, entry); link address 0x1b00000
    ("1b00000", 9683, "b9e60", "1b00a08"),
    ("1b00000_ev", 9659, "20000", "1b00840"),
]


def log(msg):
    print(f"[build] {msg}", flush=True)


def run(step, cmd, cwd=ROOT, env=None):
    LOGS.mkdir(parents=True, exist_ok=True)
    with open(LOGS / f"{step}.log", "a", encoding="utf-8", errors="replace") as out:
        out.write(f"\n$ {' '.join(str(c) for c in cmd)}\n")
        out.flush()
        r = subprocess.run([str(c) for c in cmd], cwd=cwd, stdout=out, stderr=subprocess.STDOUT,
                           env={**os.environ, **(env or {})})
    if r.returncode != 0:
        tail = (LOGS / f"{step}.log").read_text(encoding="utf-8", errors="replace").splitlines()[-15:]
        sys.exit(f"[build] step '{step}' failed (exit {r.returncode}); log: {LOGS / f'{step}.log'}\n" + "\n".join(tail))


def py(step, script, *args, env=None):
    run(step, [sys.executable, "-I", ROOT / "scripts" / script, *args], env=env)


# ---- tools -------------------------------------------------------------------------------
def find_visual_studio():
    vswhere = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft Visual Studio/Installer/vswhere.exe"
    if not vswhere.exists():
        sys.exit("[build] Visual Studio not found: install Visual Studio 2022+ or its Build Tools with the C++ workload")
    out = subprocess.run([str(vswhere), "-latest", "-products", "*", "-requires",
                          "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-format", "json"],
                         capture_output=True, text=True).stdout
    found = json.loads(out or "[]")
    if not found:
        sys.exit("[build] Visual Studio has no C++ tools: add the 'Desktop development with C++' workload")
    vs = found[0]
    major = int(vs["installationVersion"].split(".")[0])
    year = {16: "2019", 17: "2022", 18: "2026"}.get(major, "2026")
    generator = f"Visual Studio {major} {year}"
    cmake = Path(vs["installationPath"]) / "Common7/IDE/CommonExtensions/Microsoft/CMake/CMake/bin/cmake.exe"
    if not cmake.exists():
        cmake = shutil.which("cmake")
        if not cmake:
            sys.exit("[build] CMake not found (install it, or the Visual Studio CMake component)")
    return generator, Path(cmake)


# ---- steps -------------------------------------------------------------------------------
def step_fetch(ctx):
    """PS2Recomp (GPL-3.0) and paraLLEl-GS (LGPL-3.0) from GitHub, at the commits this port is made for."""
    for repo, url, commit, _ in UPSTREAM:
        if (repo / ".git").exists():
            head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
            if head != commit:
                sys.exit(f"[build] {repo} is at {head[:12]}, not the pinned {commit[:12]}: move it away and run again")
            log(f"{repo.name}: already fetched")
            continue
        # LF line endings, as in the repositories: the patches are made against them; long paths:
        # some submodules (SPIRV-Cross test files) go past Windows' 260 characters
        git = ["git", "-c", "core.autocrlf=false", "-c", "core.longpaths=true"]
        run("fetch", [*git, "clone", "--config", "core.autocrlf=false", "--config", "core.longpaths=true", url, repo])
        run("fetch", [*git, "checkout", "--quiet", commit], cwd=repo)
        run("fetch", [*git, "submodule", "update", "--init", "--recursive"], cwd=repo)


def step_patch(ctx):
    """Our changes to them (port/patches), applied once."""
    for repo, _, _, patches in UPSTREAM:
        for item in patches:
            where, name = (repo / item[0], item[1]) if isinstance(item, tuple) else (repo, item)
            patch = ROOT / "port/patches" / name
            back = subprocess.run(["git", "apply", "--reverse", "--check", patch], cwd=where, capture_output=True)
            if back.returncode == 0:
                log(f"{name}: already applied")
                continue
            run("patch", ["git", "apply", "--whitespace=nowarn", patch], cwd=where)


def step_sdl3(ctx):
    """SDL3 for game controllers (PlayStation, Switch and other pads, vibration), static, from Granite's copy."""
    gen, cmake = ctx["vs"]
    src = PARALLEL_GS / "Granite/third_party/sdl3"
    run("sdl3", [cmake, "-S", src, "-B", BUILD / "sdl3", "-G", gen, "-A", "x64", "-DSDL_SHARED=OFF", "-DSDL_STATIC=ON",
                 "-DSDL_VIDEO=OFF", "-DSDL_AUDIO=OFF", "-DSDL_DIALOG=OFF", "-DSDL_TRAY=OFF", "-DSDL_TEST_LIBRARY=OFF",
                 "-DSDL_EXAMPLES=OFF", "-DSDL_INSTALL=ON", f"-DCMAKE_INSTALL_PREFIX={ROOT / 'tools/sdl3'}"])
    run("sdl3", [cmake, "--build", BUILD / "sdl3", "--config", "Release", "--target", "install", "--parallel", str(ctx["jobs"])])


def step_extract(ctx):
    """The disc's boot files and game files (data\\ of the game folder), and the boot ELF for the recompiler."""
    data = ctx["out"] / "data"
    py("extract", "install-data.py", ctx["iso"], data)
    EXTRACTED.mkdir(exist_ok=True)
    for f in (data / "boot").iterdir():
        if f.is_file():
            shutil.copy2(f, EXTRACTED / f.name)
    elf = EXTRACTED / "SLUS_203.12"
    sha1 = hashlib.sha1(elf.read_bytes()).hexdigest()
    if sha1 != US_ELF_SHA1:
        sys.exit(f"[build] this disc's SLUS_203.12 (sha1 {sha1}) is not the USA Final Fantasy X this port is made for")


def configure(step, ctx):
    gen, cmake = ctx["vs"]
    run(step, [cmake, "-S", PS2RECOMP, "-B", PS2RECOMP / "out/build", "-G", gen, "-A", "x64", *RUNNER_OPTIONS])


def step_tools(ctx):
    """The recompiler and the interpreter table generator."""
    configure("tools", ctx)
    run("tools", [ctx["vs"][1], "--build", PS2RECOMP / "out/build", "--config", "Release", "--target", "ps2_recomp",
                  "ps2_interp_gen", "--parallel", str(ctx["jobs"])])


def local_config(template, out, values):
    """A copy of a recompiler config with this folder's paths."""
    text = template.read_text(encoding="utf-8")
    for key, value in values.items():
        line = f'{key} = "{Path(value).as_posix()}"'
        if re.search(rf"(?m)^{key}\s*=", text):
            text = re.sub(rf'(?m)^{key}\s*=.*$', line.replace("\\", "\\\\"), text)
        else:
            text = text.replace("[general]\n", f"[general]\n{line}\n", 1)
    out.write_text(text, encoding="utf-8")


def recompiler():
    return PS2RECOMP / "out/build/ps2xRecomp/Release/ps2_recomp.exe"


def step_recompile(ctx):
    """The main program: names from the code map, then PS2Recomp on the boot ELF."""
    py("recompile", "map-recomp-names.py")
    py("recompile", "map-names-table.py")
    py("recompile", "struct-gen.py")
    shutil.rmtree(ROOT / "recomp/output", ignore_errors=True)
    cfg = ROOT / "recomp/ffx.local.toml"
    local_config(ROOT / "recomp/ffx.toml", cfg, {"input": EXTRACTED / "SLUS_203.12", "output": ROOT / "recomp/output",
                                                  "ghidra_output": ROOT / "recomp/functions.csv",
                                                  "symbol_names": ROOT / "recomp/symbol-names.tsv"})
    run("recompile", [recompiler(), cfg])


def step_modules(ctx):
    """The two scene modules that run natively, from the disc's module files."""
    for name, number, size, entry in MODULES:
        d = ROOT / f"recomp/ovl_{name}"
        elf = d / f"OVL_{name.upper().replace('_EV', '_Ev')}.elf"
        py("modules", "disc-module-elf.py", ctx["iso"], str(number), "1b00000", size, elf, entry)
        shutil.rmtree(d / "output", ignore_errors=True)
        cfg = d / "config.local.toml"
        local_config(d / "config.toml", cfg, {"input": elf, "output": d / "output", "ghidra_output": d / "functions.csv"})
        run("modules", [recompiler(), cfg])
        py("modules", "build-code-module.py", d, elf, ROOT / f"port/ffx_code_module_{name}.cpp")


def step_interp(ctx):
    """The interpreter's tables for the other 577 scene modules (all from the disc)."""
    py("interp", "build-interp-ops.py", env={"FFX_ISO": str(ctx["iso"])})


def step_vu1(ctx):
    """The native VU1 programs: microcode from the boot ELF, compiled to C++."""
    py("vu1", "vu1-images.py", EXTRACTED / "SLUS_203.12", ROOT / "recomp/vu1progs")
    run("vu1", [sys.executable, "-I", ROOT / "scripts/vu1rec/vu1gen.py", ROOT / "recomp/vu1progs", ROOT / "port/ffx_vu1_programs.cpp"])


def step_iop(ctx):
    """The sound driver and pad/memory card modules, ahead of time, from the disc's IRX files."""
    dump = BUILD / "iop-modules"
    py("iop", "iop-modules.py", EXTRACTED, dump)
    py("iop", "iop-aot.py", dump, PS2RECOMP / "ps2xIOP/src/emulator/aot/iop_aot_runs.cpp")


def step_runner(ctx):
    """Hooks, sync and the game itself (about 42,000 generated files: the long part)."""
    gen, cmake = ctx["vs"]
    py("runner", "apply-constant-hooks.py")
    py("runner", "port-sync-symbols.py")
    py("runner", "sync-runner.py")
    configure("runner", ctx)  # again: the generated sources exist now (the build lists them when configuring)
    run("runner", [cmake, "--build", PS2RECOMP / "out/build", "--config", "Release", "--target", "ps2EntryRunner",
                   "--parallel", str(ctx["jobs"])])


def step_bridge(ctx):
    """The GPU renderer (paraLLEl-GS, LGPL-3.0) as ps2x_pgs.dll."""
    gen, cmake = ctx["vs"]
    out = BUILD / "pgs-bridge"
    run("bridge", [cmake, "-S", BRIDGE, "-B", out, "-G", gen, "-A", "x64", f"-DPARALLEL_GS_DIR={PARALLEL_GS}"])
    run("bridge", [cmake, "--build", out, "--config", "Release", "--target", "ps2x_pgs", "--parallel", str(ctx["jobs"])])
    for f in (out / "Release").glob("ps2x_pgs.*"):
        shutil.copy2(f, PS2RECOMP / "out/build/ps2xRuntime/Release" / f.name)


def step_package(ctx):
    """The game folder: Final Fantasy X.exe, its DLLs, data\\, README and licences."""
    py("package", "package-install.py", "--out", ctx["out"], "--build", PS2RECOMP / "out/build/ps2xRuntime/Release",
       "--saves", "")  # no starting saves: players keep their own (Documents\\My Games\\Final Fantasy X\\Saves)
    # Switches the in-game settings (F3-F8, settings.ini in Documents) do not cover; the
    # environment wins over these, and settings.ini over the runtime's own defaults.
    (ctx["out"] / "Final Fantasy X.ini").write_text(GAME_INI, encoding="utf-8")


GAME_INI = """; Final Fantasy X: switches read when the game starts (an environment variable of the same name wins).
; Graphics, motion, widescreen, lighting and audio are in-game settings (F3-F8), saved in
; Documents\\My Games\\Final Fantasy X\\settings.ini.

[Switches]
; native GS path on the graphics card (sharper upscaling)
PS2X_GS_NATIVE=1
; in-between frames per game frame with motion smoothing on (F7): 1 = 60 fps, 3 = 120 fps (120 Hz display)
PS2X_INTERP_FRAMES=1
; the detailed character models of the cutscenes everywhere (all / off)
PS2X_FFX_HI_MODELS=all
; where the game keeps its frame counter (frame pacing of the smoothing)
PS2X_FLIP_EE=3112e0,32
; EE timing by loop size (smoother heavy scenes)
PS2X_EE_LOOP_CYCLES=1
; textures that glow as fire (light through walls fixed)
PS2X_FIRE=42d563531fad9708,57c27b1221c49651
"""


STEPS = [("fetch", step_fetch), ("patch", step_patch), ("sdl3", step_sdl3), ("extract", step_extract), ("tools", step_tools), ("recompile", step_recompile),
         ("modules", step_modules), ("interp", step_interp), ("vu1", step_vu1), ("iop", step_iop),
         ("runner", step_runner), ("bridge", step_bridge), ("package", step_package)]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--iso", help="your Final Fantasy X (USA) disc image")
    ap.add_argument("--out", default=str(ROOT / "Final Fantasy X"), help="game folder to make")
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 8)
    ap.add_argument("--from", dest="start", help="redo from this step")
    ap.add_argument("--only", help="run just this step")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    if a.list:
        for name, fn in STEPS:
            print(f"{name:10} {fn.__doc__.strip().splitlines()[0]}")
        return
    if not a.iso and a.only not in ("fetch", "patch", "sdl3", "tools", "runner", "bridge"):
        ap.error("--iso is required")
    ctx = {"iso": Path(a.iso).resolve() if a.iso else None, "out": Path(a.out).resolve(), "jobs": a.jobs,
           "vs": find_visual_studio()}
    STATE.mkdir(parents=True, exist_ok=True)
    names = [n for n, _ in STEPS]
    redo_from = names.index(a.start) if a.start else len(names)
    for i, (name, fn) in enumerate(STEPS):
        if a.only and name != a.only:
            continue
        done = STATE / f"{name}.done"
        if done.exists() and not a.only and i < redo_from:
            log(f"{name}: done before (--from {name} to redo)")
            continue
        log(f"{name}: {fn.__doc__.strip().splitlines()[0]}")
        t = time.time()
        fn(ctx)
        done.write_text(time.strftime("%Y-%m-%d %H:%M:%S"))
        log(f"{name}: ok ({time.time() - t:.0f} s)")
    if not a.only:
        log(f"finished: {ctx['out'] / 'Final Fantasy X.exe'}")


if __name__ == "__main__":
    main()
