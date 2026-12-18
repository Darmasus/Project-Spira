r"""Assemble the installed game folder: "Final Fantasy X.exe" + its DLLs beside data\.

    python -I scripts/package-install.py [--out "install/Final Fantasy X"] [--build <Release dir>]

data\ itself (boot files, game files, disc.map) comes from scripts/install-data.py. This
adds the program and what it needs to run on a PC without Visual Studio:
  Final Fantasy X.exe     the recompiled game (ps2EntryRunner.exe, no console window)
  ps2x_pgs.dll            graphics (paraLLEl-GS on Vulkan, LGPL-3.0, kept as its own DLL)
  *.dll                   every DLL the two import that sits in the build folder (FFmpeg
                          for movies...), found by reading their PE import tables
  msvcp140.dll, ...       Microsoft C++ runtime, app-local (no redistributable install)
  data\saves\mc0, mc1     starting saves copied to Documents on first run (--saves)
  README.txt, LICENSES\   controls, file locations, third-party notices
The matching .pdb files go to <out>\..\symbols (not part of the install) so crash logs
from another PC can be resolved here.
"""
import argparse
import glob
import os
import shutil
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, 'tools', 'PS2Recomp', 'out', 'build', 'ps2xRuntime', 'Release')


def vc_redist_root():
    """VC\\Redist\\MSVC of the newest Visual Studio with C++ tools (vswhere), or VCToolsRedistDir."""
    env = os.environ.get('VCToolsRedistDir')
    if env:
        return os.path.dirname(os.path.normpath(env))
    vswhere = os.path.join(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)'),
                           'Microsoft Visual Studio', 'Installer', 'vswhere.exe')
    if os.path.exists(vswhere):
        import subprocess
        path = subprocess.run([vswhere, '-latest', '-products', '*', '-requires',
                               'Microsoft.VisualStudio.Component.VC.Tools.x86.x64', '-property', 'installationPath'],
                              capture_output=True, text=True).stdout.strip()
        if path:
            return os.path.join(path, 'VC', 'Redist', 'MSVC')
    return r'C:\Program Files\Microsoft Visual Studio\18\Community\VC\Redist\MSVC'


VC_REDIST = vc_redist_root()
EXE_NAME = 'Final Fantasy X.exe'


def pe_imports(path):
    """DLL names in a PE file's import table (lower case)."""
    with open(path, 'rb') as f:
        data = f.read()
    pe = struct.unpack_from('<I', data, 0x3C)[0]
    assert data[pe:pe + 4] == b'PE\0\0', path
    sections = struct.unpack_from('<H', data, pe + 6)[0]
    opt_size = struct.unpack_from('<H', data, pe + 20)[0]
    opt = pe + 24
    magic = struct.unpack_from('<H', data, opt)[0]
    dirs = opt + (112 if magic == 0x20B else 96)
    import_rva = struct.unpack_from('<I', data, dirs + 8)[0]
    table = opt + opt_size

    def offset(rva):
        for i in range(sections):
            s = table + i * 40
            vsize, vaddr, rsize, raddr = struct.unpack_from('<IIII', data, s + 8)
            if vaddr <= rva < vaddr + max(vsize, rsize):
                return rva - vaddr + raddr
        raise ValueError(hex(rva))

    names = []
    if not import_rva:
        return names
    d = offset(import_rva)
    while True:
        name_rva = struct.unpack_from('<I', data, d + 12)[0]
        if not name_rva:
            break
        o = offset(name_rva)
        names.append(data[o:data.index(b'\0', o)].decode('ascii').lower())
        d += 20
    return names


def vc_runtime_dir():
    for crt in sorted(glob.glob(os.path.join(VC_REDIST, '*', 'x64', 'Microsoft.VC*.CRT')), reverse=True):
        return crt
    sys.exit('Visual C++ runtime DLLs not found under ' + VC_REDIST)


def copy(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst) and os.path.getsize(dst) == os.path.getsize(src) \
            and os.path.getmtime(dst) >= os.path.getmtime(src):
        return False
    shutil.copy2(src, dst)
    return True


README = r"""FINAL FANTASY X (PC, recompiled from the PS2 version)
=====================================================

Start "Final Fantasy X" from the Start menu or desktop.

Controls: a game controller (Xbox / DualShock / DualSense) works as on the PS2.
Keyboard:
  Arrows or WASD  D-pad              Enter      Start
  X or Space      Cross (confirm)    Backspace  Select
  C or Esc        Circle (cancel)    Q / E      L1 / R1
  Z               Square             L-Shift / R-Shift   L2 / R2
  V               Triangle (menu)

Skip a cutscene or movie: press Start (the game pauses), then Select. The scene plays
out at full speed behind a black screen and you are back in control where it ends.
Press Start while skipping to stop.

  F5   graphics: native / 4x supersampling (HD)
  F6   audio: PC-quality resampling / exactly like the PS2
  F7   motion: 60 fps (frame interpolation) / original 30 fps
  F8   widescreen 16:9 / original 4:3
  Tab  (hold) fast forward
  F11 or Alt+Enter   fullscreen

Your choices are remembered.

Files
  Saves and settings:  Documents\My Games\Final Fantasy X\
                         Saves\mc0   = memory card 1, Saves\mc1 = memory card 2
                         settings.ini (same options as F5-F8, plus window size)
  Logs:                %LOCALAPPDATA%\Final Fantasy X\logs\game.log
                         (send this file if something goes wrong)

Uninstalling keeps your saves and settings.

Requirements: Windows 10/11 64-bit, a Vulkan 1.1 graphics card with current drivers
(NVIDIA GTX 900 / AMD RX 400 / Intel Arc or newer), 6 GB free disk space.

This build is made from a disc you own and is for personal use only. Do not share it.
"""

NOTICES = r"""Third-party components
======================

paraLLEl-GS (ps2x_pgs.dll) - PlayStation 2 GS renderer in Vulkan compute.
  Copyright (c) Hans-Kristian Arntzen. GNU Lesser General Public License v3.0.
  ps2x_pgs.dll is a separate library; it can be replaced by a build of the same
  interface from the paraLLEl-GS sources (https://github.com/Arntzen-Software/parallel-gs).

FFmpeg (avcodec, avutil, swscale, swresample) - GNU LGPL v2.1 or later. https://ffmpeg.org
libjxl, libwebp, brotli, zlib, Imath/OpenEXR - BSD-style / zlib licenses.
raylib - zlib license. Dear ImGui - MIT license.
Microsoft Visual C++ runtime - redistributed under the Visual Studio license terms.

PS2Recomp - static recompiler and runtime (see its repository for license).
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=os.path.join(ROOT, 'install', 'Final Fantasy X'))
    ap.add_argument('--build', default=BUILD)
    ap.add_argument('--saves', default=os.path.join(ROOT, 'extracted'),
                    help='folder holding mc0/mc1 to ship as starting saves ("" = none)')
    args = ap.parse_args()

    out, build = args.out, args.build
    if not os.path.exists(os.path.join(out, 'data', 'disc.map')):
        sys.exit(out + r'\data\disc.map missing: run scripts/install-data.py first')

    changed = []
    exe_src = os.path.join(build, 'ps2EntryRunner.exe')
    if copy(exe_src, os.path.join(out, EXE_NAME)):
        changed.append(EXE_NAME)

    # DLL closure: whatever the exe and its DLLs import that ships in the build folder or
    # is part of the Visual C++ runtime. Everything else is Windows itself.
    crt = vc_runtime_dir()
    local = {f.lower(): os.path.join(build, f) for f in os.listdir(build) if f.lower().endswith('.dll')}
    runtime = {f.lower(): os.path.join(crt, f) for f in os.listdir(crt) if f.lower().endswith('.dll')}
    wanted = {'ps2x_pgs.dll'}  # loaded at run time (LoadLibrary), not imported
    queue = [exe_src, local['ps2x_pgs.dll']]
    seen = set()
    while queue:
        pe = queue.pop()
        for name in pe_imports(pe):
            if name in seen:
                continue
            seen.add(name)
            if name in local:
                wanted.add(name)
                queue.append(local[name])
            elif name in runtime:
                wanted.add(name)
                queue.append(runtime[name])
    for name in sorted(wanted):
        src = local.get(name) or runtime[name]
        if copy(src, os.path.join(out, os.path.basename(src))):
            changed.append(os.path.basename(src))
    # DLLs left over from an older package that nothing imports any more.
    for f in os.listdir(out):
        if f.lower().endswith('.dll') and f.lower() not in wanted:
            os.remove(os.path.join(out, f))
            changed.append('-' + f)

    # Debug symbols beside (not inside) the install.
    symbols = os.path.join(os.path.dirname(out), 'symbols')
    for pdb in ('ps2EntryRunner.pdb', 'ps2x_pgs.pdb'):
        if os.path.exists(os.path.join(build, pdb)):
            copy(os.path.join(build, pdb), os.path.join(symbols, pdb))

    if args.saves:
        for card in ('mc0', 'mc1'):
            src = os.path.join(args.saves, card)
            dst = os.path.join(out, 'data', 'saves', card)
            if os.path.isdir(src):
                shutil.rmtree(dst, ignore_errors=True)
                shutil.copytree(src, dst)
                changed.append(r'data\saves\%s (%d saves)' % (card, len(os.listdir(src))))

    with open(os.path.join(out, 'README.txt'), 'w', newline='\r\n') as f:
        f.write(README)
    os.makedirs(os.path.join(out, 'LICENSES'), exist_ok=True)
    with open(os.path.join(out, 'LICENSES', 'THIRD-PARTY.txt'), 'w', newline='\r\n') as f:
        f.write(NOTICES)

    total = 0
    for dirpath, _, files in os.walk(out):
        total += sum(os.path.getsize(os.path.join(dirpath, f)) for f in files)
    print('DLLs: ' + ', '.join(sorted(wanted)))
    print('updated: ' + (', '.join(changed) if changed else 'nothing'))
    print('install folder: %s (%.2f GB)' % (out, total / 1e9))


if __name__ == '__main__':
    main()
