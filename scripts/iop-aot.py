"""iop-aot.py <dump dir> <out.cpp>: compiles the IOP modules dumped with PS2X_IOP_DUMP_DIR
(modules.txt, irx_<base>.elf, irx_<base>.ram) ahead of time into runs of C++ for
ps2xIOP/src/emulator/aot (see iop_aot.h).

A run is a stretch of straight-line code ending with a branch and its delay slot (or before an
instruction only the interpreter executes: coprocessor, system, unknown). It can be entered at any
of its instructions and behaves like ps2xIOP's interpreter (core/iop_cpu.cpp) instruction by
instruction: a load reaches its register only after the next instruction (pr/pv hold it until
then, and in the CPU state when the run ends first), an access or addition that would trap leaves
the run just before it so the interpreter raises the exception, and a delay slot that does so
leaves the branch pending.
"""
import os
import struct
import sys

MAX_RUN = 400


def elf_code_ranges(elf):
    """(offset, size) of the executable sections (offsets from the module's load base)."""
    if elf[:4] != b'\x7fELF':
        return []
    shoff, = struct.unpack_from('<I', elf, 0x20)
    shentsize, shnum = struct.unpack_from('<HH', elf, 0x2E)
    out = []
    for i in range(shnum):
        o = shoff + i * shentsize
        name, typ, flags, addr, off, size = struct.unpack_from('<6I', elf, o)
        if typ == 1 and flags & 4 and size:
            out.append((addr, size))
    return out


def data_words(words, base):
    """Addresses of IRX import/export tables inside the code (data, never executed)."""
    data = set()
    n = len(words)
    i = 0
    while i < n:
        w = words[i]
        if w == 0x41E00000 and i + 5 < n:  # import table: magic, 0, version, name[8], stubs, 0, 0
            j = i + 5
            while j + 1 < n and not (words[j] == 0 and words[j + 1] == 0):
                j += 2
            for k in range(i, min(j + 2, n)):
                data.add(base + 4 * k)
            i = j + 2
            continue
        if w == 0x41C00000 and i + 5 < n:  # export table: magic, 0, version, name[8], pointers, 0
            j = i + 5
            while j < n and words[j] != 0:
                j += 1
            for k in range(i, min(j + 1, n)):
                data.add(base + 4 * k)
            i = j + 1
            continue
        i += 1
    return data


def h(v):
    return '0x%xu' % (v & 0xFFFFFFFF)


def simm(w):
    v = w & 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


class Ins:
    """Decoded instruction: kind is 'alu', 'load', 'store', 'branch', 'bail'."""

    def __init__(self, pc, w):
        self.pc, self.w = pc, w
        op = w >> 26
        rs, rt, rd, sa, fn = (w >> 21) & 31, (w >> 16) & 31, (w >> 11) & 31, (w >> 6) & 31, w & 63
        self.op, self.rs, self.rt, self.rd, self.sa, self.fn = op, rs, rt, rd, sa, fn
        self.imm = w & 0xFFFF
        self.si = simm(w)
        self.kind = 'bail'
        if op == 0:
            if fn in (0x00, 0x02, 0x03, 0x04, 0x06, 0x07, 0x10, 0x12, 0x21, 0x23, 0x24, 0x25, 0x26, 0x27, 0x2A, 0x2B,
                      0x11, 0x13, 0x18, 0x19, 0x1A, 0x1B, 0x20, 0x22):
                self.kind = 'alu'
            elif fn in (0x08, 0x09):
                self.kind = 'branch'
        elif op == 1:
            if rt in (0x00, 0x01, 0x10, 0x11):
                self.kind = 'branch'
        elif op in (2, 3, 4, 5, 6, 7):
            self.kind = 'branch'
        elif op in (0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F):
            self.kind = 'alu'
        elif op in (0x20, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26):
            self.kind = 'load'
        elif op in (0x28, 0x29, 0x2A, 0x2B, 0x2E):
            self.kind = 'store'

    def text(self):
        return '%08x %08x' % (self.pc, self.w)


R = lambda r: 'c.gpr[%d]' % r


def body(ins, exit_here):
    """C++ for one non-branch instruction. exit_here(pc): code leaving the run before it."""
    op, rs, rt, rd, sa, fn = ins.op, ins.rs, ins.rt, ins.rd, ins.sa, ins.fn
    imm, si = ins.imm, ins.si
    if ins.kind == 'alu':
        if op == 0:
            if fn in (0x11, 0x13):  # mthi, mtlo
                reg = 'hi' if fn == 0x11 else 'lo'
                return 'c.%s = %s; AOT_COMMIT(0);' % (reg, R(rs))
            if fn in (0x18, 0x19, 0x1A, 0x1B):
                name = {0x18: 'mult', 0x19: 'multu', 0x1A: 'div', 0x1B: 'divu'}[fn]
                return 'aot_%s(c, %s, %s); AOT_COMMIT(0);' % (name, R(rs), R(rt))
            if fn in (0x20, 0x22):  # add, sub: trap on overflow
                sign = '+' if fn == 0x20 else '-'
                s = ('{ const int64_t r = int64_t(int32_t(%s)) %s int64_t(int32_t(%s)); '
                     'if (r != int64_t(int32_t(r))) { %s } AOT_COMMIT(%d); ' % (R(rs), sign, R(rt), exit_here(ins.pc), rd))
                if rd:
                    s += '%s = uint32_t(r); ' % R(rd)
                return s + '}'
            expr = {
                0x00: '%s << %d' % (R(rt), sa),
                0x02: '%s >> %d' % (R(rt), sa),
                0x03: 'uint32_t(int32_t(%s) >> %d)' % (R(rt), sa),
                0x04: '%s << (%s & 31u)' % (R(rt), R(rs)),
                0x06: '%s >> (%s & 31u)' % (R(rt), R(rs)),
                0x07: 'uint32_t(int32_t(%s) >> (%s & 31u))' % (R(rt), R(rs)),
                0x10: 'c.hi',
                0x12: 'c.lo',
                0x21: '%s + %s' % (R(rs), R(rt)),
                0x23: '%s - %s' % (R(rs), R(rt)),
                0x24: '%s & %s' % (R(rs), R(rt)),
                0x25: '%s | %s' % (R(rs), R(rt)),
                0x26: '%s ^ %s' % (R(rs), R(rt)),
                0x27: '~(%s | %s)' % (R(rs), R(rt)),
                0x2A: '(int32_t(%s) < int32_t(%s)) ? 1u : 0u' % (R(rs), R(rt)),
                0x2B: '(%s < %s) ? 1u : 0u' % (R(rs), R(rt)),
            }[fn]
            dst = rd
        else:
            if op == 0x08:  # addi: traps on overflow
                s = ('{ const int64_t r = int64_t(int32_t(%s)) + %d; if (r != int64_t(int32_t(r))) { %s } AOT_COMMIT(%d); '
                     % (R(rs), si, exit_here(ins.pc), rt))
                if rt:
                    s += '%s = uint32_t(r); ' % R(rt)
                return s + '}'
            expr = {
                0x09: '%s + %s' % (R(rs), h(si)),
                0x0A: '(int32_t(%s) < %d) ? 1u : 0u' % (R(rs), si),
                0x0B: '(%s < %s) ? 1u : 0u' % (R(rs), h(si)),
                0x0C: '%s & %s' % (R(rs), h(imm)),
                0x0D: '%s | %s' % (R(rs), h(imm)),
                0x0E: '%s ^ %s' % (R(rs), h(imm)),
                0x0F: h(imm << 16),
            }[op]
            dst = rt
        if dst == 0:
            return 'AOT_COMMIT(0);'
        return '{ const uint32_t v = %s; AOT_COMMIT(%d); %s = v; }' % (expr, dst, R(dst))
    addr = '%s + %s' % (R(rs), h(si))
    if ins.kind == 'load':
        if op in (0x20, 0x24):
            read = 'uint32_t(int32_t(int8_t(m.read8(a))))' if op == 0x20 else 'uint32_t(m.read8(a))'
            check = ''
        elif op in (0x21, 0x25):
            read = 'uint32_t(int32_t(int16_t(m.read16(a))))' if op == 0x21 else 'uint32_t(m.read16(a))'
            check = 'if (a & 1u) { %s } ' % exit_here(ins.pc)
        elif op == 0x23:
            read = 'm.read32(a)'
            check = 'if (a & 3u) { %s } ' % exit_here(ins.pc)
        else:  # lwl, lwr: merge with the register (or the load still in flight to it)
            fnname = 'aot_lwl' if op == 0x22 else 'aot_lwr'
            return ('{ const uint32_t a = %s; const uint32_t v = %s(m.read32(a & ~3u), a, pr == %d ? pv : %s); '
                    'AOT_COMMIT(0); AOT_LOAD(%d, v); }' % (addr, fnname, rt, R(rt), rt))
        return '{ const uint32_t a = %s; %sconst uint32_t v = %s; AOT_COMMIT(0); AOT_LOAD(%d, v); }' % (addr, check, read, rt)
    if ins.kind == 'store':
        if op == 0x28:
            return 'm.write8(%s, uint8_t(%s)); AOT_COMMIT(0);' % (addr, R(rt))
        if op == 0x29:
            return ('{ const uint32_t a = %s; if (a & 1u) { %s } m.write16(a, uint16_t(%s)); AOT_COMMIT(0); }'
                    % (addr, exit_here(ins.pc), R(rt)))
        if op == 0x2B:
            return ('{ const uint32_t a = %s; if (a & 3u) { %s } m.write32(a, %s); AOT_COMMIT(0); }'
                    % (addr, exit_here(ins.pc), R(rt)))
        fnname = 'aot_swl' if op == 0x2A else 'aot_swr'
        return '%s(m, %s, %s); AOT_COMMIT(0);' % (fnname, addr, R(rt))
    raise ValueError(ins.text())


def branch_parts(ins):
    """(code before the delay slot setting `t` and `tgt`, the instruction's own commit)."""
    op, rs, rt, rd = ins.op, ins.rs, ins.rt, ins.rd
    pc = ins.pc
    target = (pc + 4 + (ins.si << 2)) & 0xFFFFFFFF
    if op == 0 and ins.fn == 0x08:  # jr
        return 'const uint32_t tgt = %s; const bool t = true; AOT_COMMIT(0);' % R(rs)
    if op == 0 and ins.fn == 0x09:  # jalr: links first, then reads the target (as the interpreter does)
        link = ('AOT_COMMIT(%d); %s = %s; ' % (rd, R(rd), h(pc + 8))) if rd else 'AOT_COMMIT(0); '
        return '%sconst uint32_t tgt = %s; const bool t = true;' % (link, R(rs))
    if op in (2, 3):
        tgt = ((pc + 4) & 0xF0000000) | ((ins.w & 0x03FFFFFF) << 2)
        link = ('AOT_COMMIT(31); c.gpr[31] = %s; ' % h(pc + 8)) if op == 3 else 'AOT_COMMIT(0); '
        return '%sconst uint32_t tgt = %s; const bool t = true;' % (link, h(tgt))
    if op == 1:
        cond = 'int32_t(%s) < 0' % R(rs) if rt in (0x00, 0x10) else 'int32_t(%s) >= 0' % R(rs)
        if rt in (0x10, 0x11):  # bltzal, bgezal: link first, then test
            return 'AOT_COMMIT(31); c.gpr[31] = %s; const bool t = %s; const uint32_t tgt = %s;' % (h(pc + 8), cond, h(target))
        return 'const bool t = %s; AOT_COMMIT(0); const uint32_t tgt = %s;' % (cond, h(target))
    cond = {4: '%s == %s' % (R(rs), R(rt)), 5: '%s != %s' % (R(rs), R(rt)),
            6: 'int32_t(%s) <= 0' % R(rs), 7: 'int32_t(%s) > 0' % R(rs)}[op]
    return 'const bool t = %s; AOT_COMMIT(0); const uint32_t tgt = %s;' % (cond, h(target))


def gen_run(start, inss):
    name = 'r_%08x' % start
    out = ['uint32_t %s(C &c, M &m, uint32_t e)' % name, '{',
           '    uint32_t pr = 0, pv = 0;',
           '    const uint32_t s = %s + e * 4u;' % h(start),
           '    switch (e)', '    {']
    for k in range(len(inss)):
        out.append('    case %d: goto i%d;' % (k, k))
    out.append('    default: return 0;')
    out.append('    }')
    normal_exit = lambda pc: 'AOT_EXIT(%s);' % h(pc)
    k = 0
    n = len(inss)
    while k < n:
        ins = inss[k]
        out.append('i%d: // %s' % (k, ins.text()))
        if ins.kind == 'branch':
            slot = inss[k + 1]
            delay_exit = lambda pc: 'AOT_EXIT_SLOT(%s);' % h(pc)
            out.append('    {')
            out.append('        ' + branch_parts(ins))
            out.append('        ' + body(slot, delay_exit))
            out.append('        c.pc = t ? tgt : %s;' % h(ins.pc + 8))
            out.append('        AOT_FLUSH(); return (%s - s) >> 2;' % h(ins.pc + 8))
            out.append('    }')
            out.append('i%d: // %s (entered without its branch)' % (k + 1, slot.text()))
            out.append('    ' + body(slot, normal_exit))
            out.append('    AOT_EXIT(%s);' % h(slot.pc + 4))
            k += 2
            continue
        out.append('    ' + body(ins, normal_exit))
        k += 1
    if not (len(inss) >= 2 and inss[-2].kind == 'branch'):
        out.append('    AOT_EXIT(%s);' % h(inss[-1].pc + 4))
    out.append('}')
    return name, out


def main():
    dump, out_path = sys.argv[1], sys.argv[2]
    modules = []
    for line in open(os.path.join(dump, 'modules.txt')):
        p = line.split()
        if len(p) >= 5:
            modules.append((p[0], int(p[1], 16), int(p[2], 16)))
    runs, code = [], []
    total = 0
    seen = set()
    for name, base, size in modules:
        if base in seen:
            continue
        seen.add(base)
        stem = os.path.join(dump, 'irx_%06x' % base)
        elf = open(stem + '.elf', 'rb').read()
        ram = open(stem + '.ram', 'rb').read()
        for off, sz in elf_code_ranges(elf):
            words = list(struct.unpack_from('<%dI' % (sz // 4), ram, off))
            data = data_words(words, base + off)
            inss = [Ins(base + off + 4 * i, w) for i, w in enumerate(words)]
            i = 0
            while i < len(inss):
                # A run: from here to a branch with its delay slot, or up to an instruction the
                # interpreter must execute (or table data).
                if inss[i].kind == 'bail' or inss[i].pc in data:
                    i += 1
                    continue
                j = i
                run = []
                while j < len(inss) and len(run) < MAX_RUN:
                    ins = inss[j]
                    if ins.kind == 'bail' or ins.pc in data:
                        break
                    if ins.kind == 'branch':
                        if j + 1 < len(inss) and inss[j + 1].kind not in ('bail', 'branch') and inss[j + 1].pc not in data:
                            run += [ins, inss[j + 1]]
                            j += 2
                        break
                    run.append(ins)
                    j += 1
                if not run:
                    i += 1
                    continue
                fname, lines = gen_run(run[0].pc, run)
                runs.append((run[0].pc, len(run), fname))
                code.append('\n'.join(lines))
                total += len(run)
                i = j
        print('%s: base %x' % (name, base))
    # Several files, so the compiler builds them in parallel: <out>_<k>.cpp hold the runs, <out>
    # registers them.
    parts = 8
    names = ', '.join(m[0].split(';')[0] for m in modules)
    stem = out_path[:-4] if out_path.endswith('.cpp') else out_path
    per = (len(runs) + parts - 1) // parts
    for k in range(parts):
        sel = range(k * per, min(len(runs), (k + 1) * per))
        with open('%s_%d.cpp' % (stem, k), 'w', newline='\n') as f:
            f.write('// Generated by scripts/iop-aot.py from the IOP modules FFX loads (%s): do not edit.\n' % names)
            f.write('// Runs of their code compiled ahead of time (see iop_aot.h), part %d of %d.\n' % (k + 1, parts))
            f.write('#include "emulator/aot/iop_aot_ops.h"\n\n')
            f.write('namespace\n{\nusing namespace ps2x::iop::aot::ops;\n\n')
            f.write('\n\n'.join(code[i] for i in sel))
            f.write('\n\nconst ps2x::iop::aot::Run kRuns[] = {\n')
            for i in sel:
                pc, n, fname = runs[i]
                f.write('    {%s, %d, %s},\n' % (h(pc), n, fname))
            if not sel:
                f.write('    {0u, 0u, nullptr},\n')
            f.write('};\n}\n\nnamespace ps2x::iop::aot\n{\nvoid registerPart%d()\n{\n' % k)
            f.write('    registerRuns(kRuns, %d);\n}\n}\n' % len(sel))
    with open(out_path, 'w', newline='\n') as f:
        f.write('// Generated by scripts/iop-aot.py from the IOP modules FFX loads (%s): do not edit.\n' % names)
        f.write('#include "emulator/aot/iop_aot_ops.h"\n\nnamespace ps2x::iop::aot\n{\n')
        for k in range(parts):
            f.write('void registerPart%d();\n' % k)
        f.write('\nvoid registerGenerated()\n{\n')
        for k in range(parts):
            f.write('    registerPart%d();\n' % k)
        f.write('}\n}\n')
    print('%d runs, %d instructions -> %s' % (len(runs), total, out_path))


if __name__ == '__main__':
    main()
