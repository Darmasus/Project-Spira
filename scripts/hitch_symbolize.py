"""Names the stacks in a game log's [hitch] reports (PS2X_HITCH_MS, ps2_hitch.cpp).

    python scripts/hitch_symbolize.py <game log> [--bin <folder with ps2EntryRunner.exe>] [--all]

Each report lists, per thread, the stacks sampled during one long game frame as m<index>+<offset>
with a module legend. This loads the matching executables and PDBs through DbgHelp (the game's
own folder first, then System32) and prints the frames as function [file:line]. --all also
prints the "ordinary frame" reports; --brief prints each stack as the one function it was in,
and a total for the game thread follows the reports.
"""
import argparse
import collections
import ctypes
import os
import re
from ctypes import wintypes

SYMOPT_UNDNAME, SYMOPT_LOAD_LINES, SYMOPT_FAIL_CRITICAL_ERRORS = 0x2, 0x10, 0x200


class SYMBOL_INFOW(ctypes.Structure):
    _fields_ = [('SizeOfStruct', wintypes.ULONG), ('TypeIndex', wintypes.ULONG), ('Reserved', ctypes.c_uint64 * 2),
                ('Index', wintypes.ULONG), ('Size', wintypes.ULONG), ('ModBase', ctypes.c_uint64), ('Flags', wintypes.ULONG),
                ('Value', ctypes.c_uint64), ('Address', ctypes.c_uint64), ('Register', wintypes.ULONG), ('Scope', wintypes.ULONG),
                ('Tag', wintypes.ULONG), ('NameLen', wintypes.ULONG), ('MaxNameLen', wintypes.ULONG), ('Name', wintypes.WCHAR * 1024)]


class IMAGEHLP_LINEW64(ctypes.Structure):
    _fields_ = [('SizeOfStruct', wintypes.DWORD), ('Key', ctypes.c_void_p), ('LineNumber', wintypes.DWORD),
                ('FileName', ctypes.c_wchar_p), ('Address', ctypes.c_uint64)]


class Symbols:
    def __init__(self, folders):
        self.dbg = ctypes.WinDLL('dbghelp.dll')
        self.dbg.SymLoadModuleExW.restype = ctypes.c_uint64
        self.dbg.SymLoadModuleExW.argtypes = [wintypes.HANDLE, wintypes.HANDLE, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                              ctypes.c_uint64, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        self.dbg.SymFromAddrW.argtypes = [wintypes.HANDLE, ctypes.c_uint64, ctypes.POINTER(ctypes.c_uint64), ctypes.POINTER(SYMBOL_INFOW)]
        self.dbg.SymGetLineFromAddrW64.argtypes = [wintypes.HANDLE, ctypes.c_uint64, ctypes.POINTER(wintypes.DWORD),
                                                   ctypes.POINTER(IMAGEHLP_LINEW64)]
        self.process = wintypes.HANDLE(0x4C4F47)  # an id for DbgHelp, not a real process
        self.folders = folders
        self.dbg.SymSetOptions(SYMOPT_UNDNAME | SYMOPT_LOAD_LINES | SYMOPT_FAIL_CRITICAL_ERRORS)  # deferred loads fail (126) without a real process
        self.dbg.SymInitializeW(self.process, ';'.join(folders), False)
        self.bases = {}
        self.next_base = 0x10000000000
        self.cache = {}

    def base(self, module):
        if module in self.bases:
            return self.bases[module]
        path = None
        for folder in self.folders + [os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32')]:
            if os.path.isfile(os.path.join(folder, module)):
                path = os.path.join(folder, module)
                break
        base = None
        if path:
            base = self.dbg.SymLoadModuleExW(self.process, None, path, None, self.next_base, 0, None, 0) or None
            self.next_base += 0x100000000
        self.bases[module] = base
        return base

    def name(self, module, offset, with_line):
        key = (module, offset, with_line)
        if key in self.cache:
            return self.cache[key]
        base = self.base(module)
        text = '%s+%x' % (module, offset)
        if base:
            info = SYMBOL_INFOW()
            info.SizeOfStruct = 88
            info.MaxNameLen = 1024
            disp = ctypes.c_uint64()
            if self.dbg.SymFromAddrW(self.process, base + offset, ctypes.byref(disp), ctypes.byref(info)):
                text = info.Name
                if not module.lower().startswith('ps2'):
                    text = '%s!%s' % (module.rsplit('.', 1)[0], text)
                if with_line:
                    line = IMAGEHLP_LINEW64()
                    line.SizeOfStruct = ctypes.sizeof(IMAGEHLP_LINEW64)
                    ldisp = wintypes.DWORD()
                    if self.dbg.SymGetLineFromAddrW64(self.process, base + offset, ctypes.byref(ldisp), ctypes.byref(line)):
                        text += ' [%s:%d]' % (os.path.basename(line.FileName), line.LineNumber)
        self.cache[key] = text
        return text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('log')
    ap.add_argument('--bin', default=str(__import__('pathlib').Path(__file__).resolve().parents[1] / 'tools/PS2Recomp/out/build/ps2xRuntime/Release-user'))
    ap.add_argument('--all', action='store_true')
    ap.add_argument('--brief', action='store_true', help='one line per stack: where the thread was')
    a = ap.parse_args()
    symbols = Symbols([a.bin])
    report, show = [], False
    totals, long_frames = collections.Counter(), 0
    plumbing = ('ntdll!', 'KERNELBASE!', 'KERNEL32!', 'MSVCP140!', 'ucrtbase!', 'win32u!', '_Cnd_', 'std::', 'Cnd_')

    def where(frames):
        """The first frame of ours that is not OS or C++ library plumbing: what the thread was in."""
        for f in frames:
            if not f.startswith(plumbing):
                return f.split(' [')[0]
        return frames[0] if frames else '?'

    def flush():
        nonlocal long_frames
        if not report or not show:
            return
        legend = {}
        for line in report:
            if line.lstrip().startswith('modules'):
                legend = dict(re.findall(r'm(\d+)=(\S+)', line))
        is_long = report[0].startswith('LONG')
        long_frames += is_long
        in_game = False
        for line in report:
            if line.lstrip().startswith('modules'):
                continue
            if re.match(r'\s*(game thread|thread) \d+', line):
                in_game = 'game thread' in line
            m = re.match(r'(\s*)(\d+)x((?: \S+)+)$', line)
            if not m:
                if 'loops charging it:' in line:  # "<share>% m<i>+<offset>" items: name each loop
                    head, items = line.split(':', 1)
                    print(head + ':')
                    for share, mod, off in re.findall(r'([\d.]+%) m(-?\d+)\+([0-9a-f]+)', items):
                        print('%s      %6s  %s' % (re.match(r'\s*', line).group(0), share,
                                                    symbols.name(legend.get(mod, '?'), int(off, 16), True)))
                    continue
                print(line)
                continue
            frames, last = [], None
            for i, f in enumerate(m.group(3).split()):
                fm = re.match(r'm(\d+)\+([0-9a-f]+)$', f)
                text = symbols.name(legend.get(fm.group(1), '?'), int(fm.group(2), 16), i < 3) if fm else f
                if text != last:
                    frames.append(text)
                last = text
            if in_game and is_long:
                totals[where(frames)] += int(m.group(2))
            if a.brief:
                print('%s%sx in %s' % (m.group(1), m.group(2), where(frames)))
                continue
            separator = '\n%s      < ' % m.group(1)
            print('%s%sx %s' % (m.group(1), m.group(2), separator.join(frames)))
        print()

    for raw in open(a.log, errors='replace'):
        if not raw.startswith('[hitch]'):
            continue
        line = raw[len('[hitch]'):].rstrip('\n')
        if 'frame' in line and 'ms (report limit' in line:
            flush()
            report = [line.strip()]
            show = a.all or 'LONG' in line
        else:
            report.append(line)
    flush()
    if long_frames:
        total = sum(totals.values())
        print('Game thread over %d long frames (samples in the top stacks of each):' % long_frames)
        for name, count in totals.most_common(15):
            print('  %5.1f%%  %s' % (100.0 * count / total, name))


if __name__ == '__main__':
    main()
