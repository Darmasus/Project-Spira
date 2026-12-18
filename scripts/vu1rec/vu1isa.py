"""VU1 instruction decoding for the microprogram recompiler.

Mirrors ps2xRuntime's VU1Interpreter (decodeUpperUsage, decodeLowerUsage,
decodeInstructionPair) exactly, because compiled programs are verified
against that interpreter. Lanes use the interpreter's mask convention:
x = 8, y = 4, z = 2, w = 1.
"""
import struct
from dataclasses import dataclass, field

FMAC_LATENCY = 4

# Lower pipelines
P_NONE, P_FMAC, P_LSU, P_FDIV, P_EFU, P_IALU, P_BRANCH, P_XGKICK = range(8)


def lane_for(component):
    return 1 << (3 - component)


def DEST(i): return (i >> 21) & 0xF
def FT(i): return (i >> 16) & 0x1F
def FS(i): return (i >> 11) & 0x1F
def FD(i): return (i >> 6) & 0x1F
def VIT(i): return (i >> 16) & 0xF
def VIS(i): return (i >> 11) & 0xF
def VID(i): return (i >> 6) & 0xF


def sext(value, bits):
    value &= (1 << bits) - 1
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def IMM11(i): return sext(i & 0x7FF, 11)


def IMM15(i):
    # Interpreter: (int16_t)(instr & 0x7FF) | ((instr >> 10) & 0x7800)
    return (i & 0x7FF) | ((i >> 10) & 0x7800)


@dataclass
class Usage:
    vf_read: list = field(default_factory=list)  # [(reg, lanes)] at most 2 entries
    vf_write: tuple = (0, 0)                      # (reg, lanes)
    vi_read: int = 0
    vi_write: int = 0
    acc_read: int = 0
    acc_write: int = 0
    latency: int = 0
    vf_latency: int = 0
    vi_latency: int = 0
    pipeline: int = P_NONE
    wait_q: bool = False
    wait_p: bool = False
    reads_clip: bool = False
    writes_clip: bool = False
    delays_next_branch_read: bool = False
    reserved: bool = False

    def add_vf_read(self, reg, lanes):
        if lanes == 0:
            return
        for idx, (r, l) in enumerate(self.vf_read):
            if r == reg:
                self.vf_read[idx] = (r, l | lanes)
                return
        if len(self.vf_read) < 2:
            self.vf_read.append((reg, lanes))

    def add_vf_write(self, reg, lanes):
        if reg == 0 or lanes == 0:
            return
        if self.vf_write[0] == 0:
            self.vf_write = (reg, lanes)
        elif self.vf_write[0] == reg:
            self.vf_write = (reg, self.vf_write[1] | lanes)

    def vf_read_lanes(self, reg):
        for r, l in self.vf_read:
            if r == reg:
                return l
        return 0

    def vf_lat(self):
        return self.vf_latency if self.vf_latency else self.latency

    def vi_lat(self):
        return self.vi_latency if self.vi_latency else self.latency


def upper_special(i):
    return (i & 3) | ((i >> 4) & 0x7C)


def decode_upper_usage(upper):
    u = Usage(pipeline=P_FMAC, latency=FMAC_LATENCY)
    op = upper & 0x3F
    dest, fs, ft, fd = DEST(upper), FS(upper), FT(upper), FD(upper)
    if op <= 0x2F:
        u.add_vf_read(fs, dest)
        u.add_vf_write(fd, dest)
        if op <= 0x1B:
            u.add_vf_read(ft, lane_for(op & 3))
        elif op >= 0x28:
            u.add_vf_read(ft, 0xE if op == 0x2E else dest)
        if op in (0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F,
                  0x21, 0x23, 0x25, 0x27, 0x29, 0x2D, 0x2E):
            u.acc_read = dest
        return u
    if op >= 0x3C:
        sp = upper_special(upper)
        writes_acc = (sp <= 0x0F or 0x18 <= sp <= 0x1C or sp == 0x1E or
                      0x20 <= sp <= 0x2A or 0x2C <= sp <= 0x2E)
        if writes_acc:
            u.add_vf_read(fs, dest)
            if sp <= 0x1B:
                u.add_vf_read(ft, lane_for(sp & 3))
            elif 0x28 <= sp <= 0x2E:
                u.add_vf_read(ft, 0xE if sp == 0x2E else dest)
            u.acc_write = dest
            if (0x08 <= sp <= 0x0F) or sp in (0x21, 0x23, 0x25, 0x27, 0x29, 0x2D):
                u.acc_read = dest
        elif 0x10 <= sp <= 0x17:
            u.add_vf_read(fs, dest)
            u.add_vf_write(ft, dest)
        elif sp == 0x1D:
            u.add_vf_read(fs, dest)
            u.add_vf_write(ft, dest)
        elif sp == 0x1F:
            u.add_vf_read(fs, 0xE)
            u.add_vf_read(ft, 0x1)
            u.writes_clip = True
        elif sp not in (0x2F, 0x30):
            u.reserved = True
        return u
    u.reserved = True
    return u


EFU_LATENCY = {0x70: 11, 0x71: 18, 0x72: 18, 0x77: 18, 0x73: 24, 0x74: 54, 0x75: 54, 0x7C: 54,
               0x76: 12, 0x78: 12, 0x7A: 12, 0x79: 29, 0x7D: 44}


def lower_special(i):
    return (i & 3) | ((i >> 4) & 0x7C)


def decode_lower_usage(lower):
    u = Usage()
    if lower == 0 or lower == 0x8000033C:
        return u
    op_hi = (lower >> 25) & 0x7F
    vfT, vfS = FT(lower), FS(lower)
    viT, viS, viD = VIT(lower), VIS(lower), VID(lower)
    dest = DEST(lower)

    def read_vi(r):
        if r:
            u.vi_read |= 1 << r

    def write_vi(r):
        if r:
            u.vi_write |= 1 << r

    if op_hi == 0x00:
        u.pipeline, u.latency = P_LSU, 4
        read_vi(viS); u.add_vf_write(vfT, dest)
        return u
    if op_hi == 0x01:
        u.pipeline, u.latency = P_LSU, 1
        read_vi(viT); u.add_vf_read(vfS, dest)
        return u
    if op_hi == 0x04:
        u.pipeline, u.latency = P_LSU, 4
        read_vi(viS); write_vi(viT)
        return u
    if op_hi == 0x05:
        u.pipeline, u.latency = P_LSU, 1
        read_vi(viS); read_vi(viT)
        return u
    if op_hi in (0x08, 0x09):
        u.pipeline, u.latency = P_IALU, 1
        u.delays_next_branch_read = True
        read_vi(viS); write_vi(viT)
        return u
    if op_hi in (0x10, 0x12, 0x13):
        u.pipeline, u.latency = P_IALU, 1
        u.reads_clip = True
        write_vi(1)
        return u
    if op_hi == 0x11:
        u.pipeline, u.latency = P_FMAC, FMAC_LATENCY
        u.writes_clip = True
        return u
    if op_hi in (0x14, 0x16, 0x17):
        u.pipeline, u.latency = P_IALU, 1
        write_vi(viT)
        return u
    if op_hi == 0x15:
        u.pipeline, u.latency = P_FMAC, FMAC_LATENCY
        return u
    if op_hi in (0x18, 0x1A, 0x1B):
        u.pipeline, u.latency = P_IALU, 1
        read_vi(viS); write_vi(viT)
        return u
    if op_hi == 0x1C:
        u.pipeline, u.latency = P_IALU, 1
        u.reads_clip = True
        write_vi(viT)
        return u
    if op_hi == 0x20:
        u.pipeline = P_BRANCH
        return u
    if op_hi == 0x21:
        u.pipeline, u.latency = P_BRANCH, 1
        write_vi(viT)
        return u
    if op_hi == 0x24:
        u.pipeline = P_BRANCH
        read_vi(viS)
        return u
    if op_hi == 0x25:
        u.pipeline, u.latency = P_BRANCH, 1
        read_vi(viS); write_vi(viT)
        return u
    if op_hi in (0x28, 0x29):
        u.pipeline = P_BRANCH
        read_vi(viS); read_vi(viT)
        return u
    if op_hi in (0x2C, 0x2D, 0x2E, 0x2F):
        u.pipeline = P_BRANCH
        read_vi(viS)
        return u
    if op_hi != 0x40:
        u.reserved = True
        return u

    direct = lower & 0x3F
    if direct in (0x30, 0x31, 0x34, 0x35):
        u.pipeline, u.latency = P_IALU, 1
        u.delays_next_branch_read = True
        read_vi(viS); read_vi(viT); write_vi(viD)
        return u
    if direct == 0x32:
        u.pipeline, u.latency = P_IALU, 1
        u.delays_next_branch_read = True
        read_vi(viS); write_vi(viT)
        return u
    if direct < 0x3C:
        u.reserved = True
        return u

    sp = lower_special(lower)
    fsf = (lower >> 21) & 3
    ftf = (lower >> 23) & 3
    if sp in (0x30, 0x31):
        u.pipeline, u.latency = P_FMAC, 4
        u.add_vf_read(vfS, 0xF if sp == 0x31 else dest)
        u.add_vf_write(vfT, dest)
    elif sp in (0x34, 0x36):
        u.pipeline, u.latency, u.vi_latency = P_LSU, 4, 1
        u.delays_next_branch_read = True
        read_vi(viS); write_vi(viS); u.add_vf_write(vfT, dest)
    elif sp in (0x35, 0x37):
        u.pipeline, u.latency = P_LSU, 1
        u.delays_next_branch_read = True
        read_vi(viT); write_vi(viT); u.add_vf_read(vfS, dest)
    elif sp == 0x38:
        u.pipeline, u.latency = P_FDIV, 7
        u.add_vf_read(vfS, lane_for(fsf)); u.add_vf_read(vfT, lane_for(ftf))
    elif sp == 0x39:
        u.pipeline, u.latency = P_FDIV, 7
        u.add_vf_read(vfT, lane_for(ftf))
    elif sp == 0x3A:
        u.pipeline, u.latency = P_FDIV, 13
        u.add_vf_read(vfS, lane_for(fsf)); u.add_vf_read(vfT, lane_for(ftf))
    elif sp == 0x3B:
        u.pipeline = P_FDIV
        u.wait_q = True
    elif sp == 0x3C:
        u.pipeline, u.latency = P_IALU, 1
        u.delays_next_branch_read = True
        u.add_vf_read(vfS, lane_for(fsf)); write_vi(viT)
    elif sp == 0x3D:
        u.pipeline, u.latency = P_FMAC, 4
        read_vi(viS); u.add_vf_write(vfT, dest)
    elif sp == 0x3E:
        u.pipeline, u.latency = P_LSU, 4
        read_vi(viS); write_vi(viT)
    elif sp == 0x3F:
        u.pipeline, u.latency = P_LSU, 1
        read_vi(viS); read_vi(viT)
    elif sp in (0x40, 0x41):
        u.pipeline, u.latency = P_FMAC, 4
        u.add_vf_write(vfT, dest)
    elif sp in (0x42, 0x43):
        u.pipeline, u.latency = P_IALU, 1
        u.add_vf_read(vfS, lane_for(fsf))
    elif sp == 0x64:
        u.pipeline, u.latency = P_FMAC, 4
        u.add_vf_write(vfT, dest)
    elif sp in (0x68, 0x69):
        u.pipeline, u.latency = P_IALU, 1
        write_vi(viT)
    elif sp == 0x6C:
        u.pipeline, u.latency = P_XGKICK, 2
        read_vi(viS)
    elif sp in EFU_LATENCY:
        u.pipeline = P_EFU
        u.latency = EFU_LATENCY[sp]
        if 0x70 <= sp <= 0x73:
            u.add_vf_read(vfS, 0xE)
        elif sp == 0x74:
            u.add_vf_read(vfS, 0xC)
        elif sp == 0x75:
            u.add_vf_read(vfS, 0xA)
        elif sp == 0x76:
            u.add_vf_read(vfS, 0xF)
        else:
            u.add_vf_read(vfS, lane_for(fsf))
    elif sp == 0x7B:
        u.pipeline = P_EFU
        u.wait_p = True
    else:
        u.reserved = True
    return u


BRANCH_OPS = {0x20: "B", 0x21: "BAL", 0x24: "JR", 0x25: "JALR", 0x28: "IBEQ", 0x29: "IBNE",
              0x2C: "IBLTZ", 0x2D: "IBGTZ", 0x2E: "IBLEZ", 0x2F: "IBGEZ"}


@dataclass
class Pair:
    pc: int
    lower: int
    upper: int
    i_bit: bool
    e_bit: bool
    m_bit: bool
    d_bit: bool
    t_bit: bool
    uu: Usage
    lu: Usage
    upper_shadow_reg: int = 0
    suppressed_lower_vf: int = 0

    @property
    def branch(self):
        """Branch mnemonic of the lower instruction, or None."""
        if self.i_bit:
            return None
        return BRANCH_OPS.get((self.lower >> 25) & 0x7F)

    def branch_target(self, mask=0x3FFF):
        return (self.pc + 8 + IMM11(self.lower) * 8) & mask


def decode_pair(code, pc):
    lower, upper = struct.unpack_from("<II", code, pc)
    p = Pair(pc=pc, lower=lower, upper=upper,
             i_bit=bool(upper & 0x80000000), e_bit=bool(upper & 0x40000000),
             m_bit=bool(upper & 0x20000000), d_bit=bool(upper & 0x10000000),
             t_bit=bool(upper & 0x08000000),
             uu=decode_upper_usage(upper),
             lu=Usage() if upper & 0x80000000 else decode_lower_usage(lower))
    uw = p.uu.vf_write[0]
    if uw and (p.lu.vf_read_lanes(uw) or p.lu.vf_write[0] == uw):
        p.upper_shadow_reg = uw
        if p.lu.vf_write[0] == uw:
            p.suppressed_lower_vf = uw
    return p
