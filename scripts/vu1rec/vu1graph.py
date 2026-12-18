"""Specialisation graph for VU1 microprogram recompilation.

The VU1 interpreter models the VU pipeline cycle by cycle. Everything that
pipeline makes observable is a static function of the instruction stream
and the pipeline state at a pair boundary, so the recompiler explores
(pc, AState) nodes instead of pcs: each node knows, at compile time, how
many cycles the pair stalls and which pending Q/P/flag results commit
before and after it. Register writes become immediate (readers always
stall until the producer's latency has elapsed), so the generated code
needs no scoreboard. Dynamic inputs are only branch conditions, JR targets
and XGKICK transfer lengths.
"""
from dataclasses import dataclass, replace, field

import vu1isa as isa

CODE_SIZE = 0x4000
PC_MASK = 0x3FFF
MAX_FLAG_SLOTS = 8
CONDITIONAL = ("IBEQ", "IBNE", "IBLTZ", "IBGTZ", "IBLEZ", "IBGEZ")


@dataclass(frozen=True)
class AState:
    vf: tuple = ()        # sorted (reg, component, remaining) of pending VF lane writes
    vi: tuple = ()        # sorted (reg, remaining) of pending VI readiness
    tail: int = 0         # remaining cycles of the latest short-latency queued write
    flags: tuple = ()     # sorted (slot, remaining, wMac, wStatus, wSticky, wClip)
    fdiv: int = 0         # remaining cycles of the pending Q result (0 = none)
    efu: tuple = ()       # sorted (slot, remaining) of pending P results
    efu_res: int = 0      # remaining cycles until the EFU accepts a new op
    backup: tuple = ()    # (reg, known old value or -1): next branch reads the old VI
    links: tuple = ()     # sorted (reg, value): statically known JR registers
    xg: bool = False      # an XGKICK transfer may still be in flight
    ebit: bool = False    # this pair is the E-bit delay slot
    br: tuple = ()        # () | ('s', target) | ('d',): this pair is a branch delay slot

    def vf_rem(self, reg, comp):
        for r, c, rem in self.vf:
            if r == reg and c == comp:
                return rem
        return 0

    def vi_rem(self, reg):
        for r, rem in self.vi:
            if r == reg:
                return rem
        return 0

    def link(self, reg):
        if reg == 0:
            return 0
        for r, v in self.links:
            if r == reg:
                return v
        return None

    def max_pending(self):
        m = self.tail
        for f in self.flags:
            m = max(m, f[1])
        m = max(m, self.fdiv)
        for _, rem in self.efu:
            m = max(m, rem)
        return m


EMPTY = AState()


def advance(st, n):
    """Advance n cycles. Returns (events, state). Events are (cycle offset,
    kind, slot) in interpreter commit order: flags by slot, then Q, then P."""
    if n <= 0:
        return [], st
    events = []
    flags = []
    for f in st.flags:
        slot, rem = f[0], f[1]
        if rem <= n:
            events.append((rem, 0, slot, ("flag", f)))
        else:
            flags.append((slot, rem - n) + f[2:])
    fdiv = st.fdiv
    if fdiv:
        if fdiv <= n:
            events.append((fdiv, 1, 0, ("q",)))
            fdiv = 0
        else:
            fdiv -= n
    efu = []
    for slot, rem in st.efu:
        if rem <= n:
            events.append((rem, 2, slot, ("p", slot)))
        else:
            efu.append((slot, rem - n))
    events.sort()
    st = replace(st,
                 vf=tuple((r, c, rem - n) for r, c, rem in st.vf if rem > n),
                 vi=tuple((r, rem - n) for r, rem in st.vi if rem > n),
                 tail=max(0, st.tail - n),
                 flags=tuple(flags), fdiv=fdiv, efu=tuple(efu),
                 efu_res=max(0, st.efu_res - n))
    return [(e[0], e[3]) for e in events], st


def stall_cycles(p, st):
    s = 0
    for usage in (p.uu, p.lu):
        for reg, lanes in usage.vf_read:
            for comp in range(4):
                if lanes & isa.lane_for(comp):
                    s = max(s, st.vf_rem(reg, comp))
        bits = usage.vi_read & ~1
        reg = 0
        while bits:
            if bits & 1:
                s = max(s, st.vi_rem(reg))
            bits >>= 1
            reg += 1
    lu = p.lu
    if lu.pipeline == isa.P_FDIV and st.fdiv:
        s = max(s, st.fdiv)
    if lu.pipeline == isa.P_EFU:
        s = max(s, st.efu_res)
    if lu.wait_p:
        for _, rem in st.efu:
            s = max(s, rem)
    return s


def upper_flag_kind(p):
    """'fmac' if the upper op queues MAC/status flags, 'clip' for CLIP, else None."""
    u = p.upper
    op = u & 0x3F
    dest = isa.DEST(u)
    if op <= 0x2F:
        if op in (0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x1D, 0x1F, 0x2B, 0x2F):
            return None  # MAX/MINI family: no flags
        return "fmac" if dest else None
    if op >= 0x3C:
        sp = isa.upper_special(u)
        if sp == 0x1F:
            return "clip"
        if sp <= 0x0F or 0x18 <= sp <= 0x1C or sp == 0x1E or 0x20 <= sp <= 0x2A or 0x2C <= sp <= 0x2E:
            return "fmac" if dest else None
    return None


def lower_kind(p):
    """Mnemonic-ish identifier of the lower op ('' for NOP or I-bit)."""
    if p.i_bit:
        return ""
    lo = p.lower
    if lo == 0 or lo == 0x8000033C:
        return ""
    op_hi = (lo >> 25) & 0x7F
    names = {0x00: "LQ", 0x01: "SQ", 0x04: "ILW", 0x05: "ISW", 0x08: "IADDIU", 0x09: "ISUBIU",
             0x10: "FCEQ", 0x11: "FCSET", 0x12: "FCAND", 0x13: "FCOR", 0x14: "FSEQ", 0x15: "FSSET",
             0x16: "FSAND", 0x17: "FSOR", 0x18: "FMEQ", 0x1A: "FMAND", 0x1B: "FMOR", 0x1C: "FCGET",
             0x20: "B", 0x21: "BAL", 0x24: "JR", 0x25: "JALR", 0x28: "IBEQ", 0x29: "IBNE",
             0x2C: "IBLTZ", 0x2D: "IBGTZ", 0x2E: "IBLEZ", 0x2F: "IBGEZ"}
    if op_hi != 0x40:
        return names.get(op_hi, "?")
    direct = lo & 0x3F
    if direct < 0x3C:
        return {0x30: "IADD", 0x31: "ISUB", 0x32: "IADDI", 0x34: "IAND", 0x35: "IOR"}.get(direct, "?")
    sp = isa.lower_special(lo)
    return {0x30: "MOVE", 0x31: "MR32", 0x34: "LQI", 0x35: "SQI", 0x36: "LQD", 0x37: "SQD",
            0x38: "DIV", 0x39: "SQRT", 0x3A: "RSQRT", 0x3B: "WAITQ", 0x3C: "MTIR", 0x3D: "MFIR",
            0x3E: "ILWR", 0x3F: "ISWR", 0x40: "RNEXT", 0x41: "RGET", 0x42: "RINIT", 0x43: "RXOR",
            0x64: "MFP", 0x68: "XTOP", 0x69: "XITOP", 0x6C: "XGKICK", 0x70: "ESADD", 0x71: "ERSADD",
            0x72: "ELENG", 0x73: "ERLENG", 0x74: "EATANxy", 0x75: "EATANxz", 0x76: "ESUM",
            0x77: "ERSQRT", 0x78: "ESQRT", 0x79: "ESIN", 0x7A: "ERCPR", 0x7B: "WAITP",
            0x7C: "EATAN", 0x7D: "EEXP"}.get(sp, "?")


def written_vi(p):
    bits = p.lu.vi_write
    for reg in range(1, 16):
        if bits & (1 << reg):
            return reg
    return 0


def to_i16(v):
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


def new_link_value(p, st, jr_regs):
    """Statically known value written to the pair's VI destination, or None."""
    k = lower_kind(p)
    lo = p.lower
    if k in ("BAL", "JALR"):
        return to_i16((p.pc + 16) // 8)
    if k == "IADDIU" and isa.VIS(lo) == 0:
        return to_i16(isa.IMM15(lo))
    if k == "ISUBIU" and isa.VIS(lo) == 0:
        return to_i16(-isa.IMM15(lo))
    if k == "IADDI" and isa.VIS(lo) == 0:
        return to_i16(isa.sext((lo >> 6) & 0x1F, 5))
    if k in ("IADD", "IOR") and (isa.VIS(lo) == 0 or isa.VIT(lo) == 0):
        other = isa.VIT(lo) if isa.VIS(lo) == 0 else isa.VIS(lo)
        v = st.link(other)
        if v is not None:
            return to_i16(v)
    return None


@dataclass
class Node:
    key: tuple                  # (pc, AState)
    pair: object
    stall: int
    pre_events: list            # [(offset, event)] committed during the stall
    mid: AState                 # state after the stall, before execution
    flag_slots: dict            # 'upper' / 'lower' -> allocated flag slot
    efu_slot: int
    post_events: list           # committed at the cycle boundary after the pair
    succ: list = field(default_factory=list)  # [(label, key)] or [('end', final_pc)]
    end: object = None          # final pc (int) or 'dyn' when the program ends here
    end_state: AState = None    # pending state left for the end-of-program flush
    jr_dynamic: bool = False
    jr_reg: int = 0
    jr_uses_backup: bool = False
    jr_base: object = None      # state after a dynamic JR's delay slot
    backup_save: int = 0        # VI register whose old value must be saved for the next branch
    deopt_reason: str = ""


class GraphError(Exception):
    pass


def alloc_flag_slot(flags_used):
    for s in range(MAX_FLAG_SLOTS):
        if s not in flags_used:
            return s
    raise GraphError("flag pipeline overflow")


def build(code, entry, jr_regs, jr_candidates, max_nodes=60000):
    nodes = {}
    order = []
    work = [(entry, EMPTY)]
    while work:
        key = work.pop()
        if key in nodes:
            continue
        if len(nodes) >= max_nodes:
            raise GraphError(f"node limit exceeded at entry {entry:04x}")
        pc, st = key
        p = isa.decode_pair(code, pc)
        node = step(code, p, st, jr_regs, jr_candidates)
        node.key = key
        nodes[key] = node
        order.append(key)
        for _, succ in node.succ:
            if succ is not None and succ not in nodes:
                work.append(succ)
    return nodes, order


def step(code, p, st, jr_regs, jr_candidates):
    if p.uu.reserved or p.lu.reserved:
        raise GraphError(f"reserved instruction at {p.pc:04x}")
    if p.d_bit or p.t_bit:
        raise GraphError(f"D/T bit at {p.pc:04x} not supported")

    s = stall_cycles(p, st)
    pre, mid = advance(st, s)
    if s > 0 and mid.backup:
        # A pair that stalls reads VI after the previous IALU write has landed
        # (PCSX2 analyzeBranchVI: no VI backup when the branch stalls).
        mid = replace(mid, backup=())

    kind = lower_kind(p)
    br_kind = p.branch
    if st.br and br_kind:
        raise GraphError(f"branch in delay slot at {p.pc:04x}")

    # --- issue -------------------------------------------------------------
    flags = list(mid.flags)
    used = {f[0] for f in flags}
    slots = {}
    fk = upper_flag_kind(p)
    if fk == "fmac":
        sl = alloc_flag_slot(used)
        used.add(sl)
        slots["upper"] = sl
        flags.append((sl, 4, True, True, False, False))
    elif fk == "clip":
        sl = alloc_flag_slot(used)
        used.add(sl)
        slots["upper"] = sl
        flags.append((sl, 4, False, False, False, True))
    if kind == "FSSET":
        flags = [(f[0], f[1], f[2], False if f[1] == 4 else f[3], f[4], f[5]) for f in flags]
        sl = alloc_flag_slot(used)
        used.add(sl)
        slots["lower"] = sl
        flags.append((sl, 4, False, False, True, False))
    elif kind == "FCSET":
        flags = [(f[0], f[1], f[2], f[3], f[4], False if f[1] == 4 else f[5]) for f in flags]
        sl = alloc_flag_slot(used)
        used.add(sl)
        slots["lower"] = sl
        flags.append((sl, 4, False, False, False, True))
    flags.sort()

    vf = {(r, c): rem for r, c, rem in mid.vf}
    tail = mid.tail
    uw_reg, uw_lanes = p.uu.vf_write
    if uw_reg:
        for comp in range(4):
            if uw_lanes & isa.lane_for(comp):
                vf[(uw_reg, comp)] = p.uu.vf_lat()
        tail = max(tail, p.uu.vf_lat())
    lw_reg, lw_lanes = p.lu.vf_write
    if lw_reg and p.suppressed_lower_vf != lw_reg:
        for comp in range(4):
            if lw_lanes & isa.lane_for(comp):
                vf[(lw_reg, comp)] = p.lu.vf_lat()
        tail = max(tail, p.lu.vf_lat())
    if p.uu.acc_write:
        tail = max(tail, 1)

    vi = dict(mid.vi)
    wvi = written_vi(p)
    if wvi:
        vi[wvi] = p.lu.vi_lat()
        tail = max(tail, p.lu.vi_lat())
    if kind in ("SQ", "SQI", "SQD", "ISW", "ISWR"):
        tail = max(tail, 1)

    fdiv = mid.fdiv
    if kind in ("DIV", "SQRT"):
        fdiv = 7
    elif kind == "RSQRT":
        fdiv = 13

    efu = list(mid.efu)
    efu_res = mid.efu_res
    efu_slot = -1
    if p.lu.pipeline == isa.P_EFU and not p.lu.wait_p:
        free = [sl for sl in (0, 1) if sl not in {e[0] for e in efu}]
        if not free:
            raise GraphError(f"EFU pipeline overflow at {p.pc:04x}")
        efu_slot = free[0]
        efu.append((efu_slot, p.lu.latency))
        efu.sort()
        efu_res = p.lu.latency - 1 if p.lu.latency > 0 else 0

    # Known JR-register values.
    links = dict(mid.links)
    if wvi and wvi in jr_regs:
        v = new_link_value(p, mid, jr_regs)
        if v is None:
            links.pop(wvi, None)
        else:
            links[wvi] = v

    backup = ()
    if wvi and p.lu.delays_next_branch_read:
        old = mid.link(wvi)
        backup = (wvi, -1 if old is None else old)

    xg = mid.xg or kind == "XGKICK"

    issued = AState(vf=tuple(sorted((r, c, rem) for (r, c), rem in vf.items())),
                    vi=tuple(sorted(vi.items())), tail=tail, flags=tuple(flags), fdiv=fdiv,
                    efu=tuple(efu), efu_res=efu_res, backup=backup,
                    links=tuple(sorted(links.items())), xg=xg)
    post, after = advance(issued, 1)

    node = Node(key=None, pair=p, stall=s, pre_events=pre, mid=mid, flag_slots=slots,
                efu_slot=efu_slot, post_events=post)

    # --- control flow ---------------------------------------------------------
    nxt = (p.pc + 8) % CODE_SIZE

    def branch_value(reg):
        """Static VI value read by a branch, honouring the IALU backup."""
        if reg == 0:
            return 0
        if mid.backup and mid.backup[0] == reg:
            return None if mid.backup[1] == -1 else mid.backup[1]
        return mid.link(reg)

    if st.ebit:
        # E-bit delay slot: the program ends after this pair.
        if st.br:
            node.end = st.br[1] if st.br[0] == "s" else "dyn"
        else:
            node.end = nxt
        node.end_state = after
        node.succ = []
        return node

    new_ebit = p.e_bit
    if st.br:
        target = st.br[1] if st.br[0] == "s" else None
        base = replace(after, ebit=new_ebit, br=())
        if target is not None:
            node.succ = [("goto", (target, base))]
        else:
            node.jr_dynamic = True
            node.jr_base = base
            node.succ = [(f"jr{t:04x}", (t, base)) for t in sorted(jr_candidates)]
            node.succ.append(("jrdeopt", None))
        return node

    base = replace(after, ebit=new_ebit)
    if br_kind in ("B", "BAL"):
        node.succ = [("goto", (nxt, replace(base, br=("s", p.branch_target()))))]
    elif br_kind in ("JR", "JALR"):
        reg = isa.VIS(p.lower)
        node.jr_reg = reg
        node.jr_uses_backup = bool(mid.backup and mid.backup[0] == reg)
        v = branch_value(reg)
        if v is not None:
            node.succ = [("goto", (nxt, replace(base, br=("s", ((v & 0xFFFF) * 8) & PC_MASK))))]
        else:
            node.succ = [("goto", (nxt, replace(base, br=("d",))))]
    elif br_kind in CONDITIONAL:
        node.succ = [("taken", (nxt, replace(base, br=("s", p.branch_target())))),
                     ("fallthrough", (nxt, base))]
    else:
        node.succ = [("goto", (nxt, base))]
    return node


def collect_jr_info(code, entries):
    """JR/JALR source registers, and every static value written to them by
    reachable code (link addresses and vi00-relative constants)."""
    from analyze import reachable  # noqa: E402
    jr_regs = set()
    pairs = {}
    for e in entries:
        ps, _, _, _ = reachable(code, e)
        pairs.update(ps)
    for p in pairs.values():
        if p.branch in ("JR", "JALR"):
            jr_regs.add(isa.VIS(p.lower))
    jr_regs.discard(0)
    candidates = set()
    for p in pairs.values():
        reg = written_vi(p)
        if reg in jr_regs:
            v = new_link_value(p, AState(), jr_regs)
            if v is not None:
                candidates.add(((v & 0xFFFF) * 8) & PC_MASK)
    return jr_regs, candidates, pairs
