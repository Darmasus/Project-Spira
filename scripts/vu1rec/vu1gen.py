"""VU1 microprogram -> C++ generator.

Usage: python vu1gen.py <capture dir> <output .cpp>

For every captured code image, explores the (pc, pipeline state) graph of
all its entry points (vu1graph.py) and emits one C++ function per basic
block of that graph. Instruction semantics mirror ps2xRuntime's
VU1Interpreter expression for expression (operand normalisation, round
toward zero, exact-result flag rules) so compiled and interpreted runs are
bit-identical; ps2_vu1_jit.cpp checks that with PS2X_VU1_JIT_VERIFY.
"""
import collections
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
import vu1isa as isa  # noqa: E402
import vu1graph as G  # noqa: E402
import vudis  # noqa: E402

LANE = "xyzw"
CROSS_LEFT = (1, 2, 0, 3)
CROSS_RIGHT = (2, 0, 1, 3)


def lanes_of(mask):
    return [c for c in range(4) if mask & isa.lane_for(c)]


def f32_literal(bits):
    return f"bitsf(0x{bits:08X}u)"


class Emitter:
    """Emits the C++ for one code image."""

    def __init__(self, name, code, entries, exact=False):
        self.name = name
        self.code = code
        self.entries = entries
        # exact: compute every MAC/status flag like the interpreter. Otherwise
        # status flags are not tracked (no FSxxx reads them) and MAC flags are
        # computed only where an FMAND/FMEQ/FMOR, program end or deopt can
        # observe them.
        self.exact = exact
        self.state_ids = {}
        self.state_list = []

    def state_id(self, st):
        if st not in self.state_ids:
            self.state_ids[st] = len(self.state_list)
            self.state_list.append(st)
        return self.state_ids[st]

    # ------------------------------------------------------------------ graph
    def build(self):
        jr_regs, cands, _ = G.collect_jr_info(self.code, self.entries)
        self.jr_regs, self.jr_candidates = jr_regs, cands
        self.nodes = {}
        for e in self.entries:
            nodes, _ = G.build(self.code, e, jr_regs, cands)
            self.nodes.update(nodes)
        preds = collections.Counter()
        for n in self.nodes.values():
            for _, s in n.succ:
                if s is not None:
                    preds[s] += 1
        leaders = set((e, G.EMPTY) for e in self.entries)
        for n in self.nodes.values():
            real = [s for _, s in n.succ if s is not None]
            if len(n.succ) != 1:
                leaders.update(real)
        for key in self.nodes:
            if preds[key] != 1:
                leaders.add(key)
        # Chains of nodes starting at each leader.
        self.blocks = []
        self.block_of = {}
        # repr() keeps the order independent of string hash randomisation.
        for key in sorted(leaders, key=lambda k: (k[0], repr(k[1]))):
            if key not in self.nodes:
                continue
            chain = [key]
            cur = key
            while True:
                n = self.nodes[cur]
                if len(n.succ) != 1 or n.succ[0][1] is None:
                    break
                nxt = n.succ[0][1]
                if nxt in leaders:
                    break
                chain.append(nxt)
                cur = nxt
            self.block_of[key] = len(self.blocks)
            self.blocks.append(chain)
        if not self.exact:
            self.compute_mac_liveness()

    # ------------------------------------------------------- MAC liveness
    # Variables: bit 0 = S.mac, bit k+1 = c.flags[k].mac.
    ALL_MAC = 0x1FF

    @staticmethod
    def mac_commit_back(live, ev):
        if ev[0] == "flag" and ev[1][2] and (live & 1):
            live = (live & ~1) | (1 << (ev[1][0] + 1))
        return live

    def mac_walk(self, n, out):
        """Backward walk of one node. Returns (live_in, needs) where needs
        holds per-event MAC-commit decisions and the issue decision."""
        live = out
        end_need = []
        if n.end is not None:
            live = 1  # the final MAC is part of the program's result
            events, _ = G.advance(n.end_state, 255)
            for _, ev in reversed(events):
                end_need.append(bool(live & 1))
                live = self.mac_commit_back(live, ev)
            end_need.reverse()
        if n.jr_dynamic:
            live |= self.ALL_MAC  # unmatched target: deopt hands everything over
        post_need = []
        for _, ev in reversed(n.post_events):
            post_need.append(bool(live & 1))
            live = self.mac_commit_back(live, ev)
        post_need.reverse()
        slot = n.flag_slots.get("upper")
        issue_need = True
        if slot is not None and G.upper_flag_kind(n.pair) == "fmac":
            issue_need = bool(live & (1 << (slot + 1)))
            live &= ~(1 << (slot + 1))
        if G.lower_kind(n.pair) in ("FMAND", "FMEQ", "FMOR"):
            live |= 1
        pre_need = []
        for _, ev in reversed(n.pre_events):
            pre_need.append(bool(live & 1))
            live = self.mac_commit_back(live, ev)
        pre_need.reverse()
        if G.lower_kind(n.pair) == "XGKICK":
            live |= self.ALL_MAC  # possible deopt before the pair
        return live, (pre_need, issue_need, post_need, end_need)

    def compute_mac_liveness(self):
        preds = collections.defaultdict(list)
        for key, n in self.nodes.items():
            for _, succ in n.succ:
                if succ is not None:
                    preds[succ].append(key)
        live_in = {key: 0 for key in self.nodes}
        work = list(self.nodes)
        queued = set(work)
        while work:
            key = work.pop()
            queued.discard(key)
            n = self.nodes[key]
            out = 0
            for _, succ in n.succ:
                if succ is not None:
                    out |= live_in[succ]
            new, _ = self.mac_walk(n, out)
            if new != live_in[key]:
                live_in[key] = new
                for pk in preds[key]:
                    if pk not in queued:
                        queued.add(pk)
                        work.append(pk)
        self.mac_live_in = live_in

    def mac_needs(self, key):
        n = self.nodes[key]
        if self.exact:
            return ([True] * len(n.pre_events), True, [True] * len(n.post_events), None)
        out = 0
        for _, succ in n.succ:
            if succ is not None:
                out |= self.mac_live_in[succ]
        return self.mac_walk(n, out)[1]

    # ------------------------------------------------------------ emission
    def emit(self, out):
        w = out.append
        w(f"// ---- image {self.name}: {len(self.nodes)} nodes, {len(self.blocks)} blocks")
        w(f"namespace img_{self.name}")
        w("{")
        for b in range(len(self.blocks)):
            w(f"    static int b{b}(Ctx &c);")
        for b, chain in enumerate(self.blocks):
            self.emit_block(out, b, chain)
        w(f"    static const BlockFn kBlocks[] = {{")
        for b in range(len(self.blocks)):
            w(f"        b{b},")
        w("    };")
        # Block entry (pc, state) for budget deopt.
        w(f"    static const BlockInfo kBlockInfo[] = {{")
        for chain in self.blocks:
            pc, st = chain[0]
            w(f"        {{0x{pc:04x}u, {self.state_id(st)}}},")
        w("    };")
        self.emit_states(out)
        w(f"    static const Image kImage = {{kBlocks, kBlockInfo, kStatePool, kStateOffsets, \"{self.name}\"}};")
        for e in self.entries:
            w(f"    static int entry_{e:04x}(Ctx &c) {{ return runBlocks(kImage, c, {self.block_of[(e, G.EMPTY)]}); }}")
        w("}")

    def emit_states(self, out):
        pool = []
        offsets = []
        for st in self.state_list:
            offsets.append(len(pool))
            pool.append(len(st.vf))
            for r, c, rem in st.vf:
                pool += [r, c, rem]
            pool.append(len(st.vi))
            for r, rem in st.vi:
                pool += [r, rem]
            pool.append(st.tail)
            pool.append(len(st.flags))
            for f in st.flags:
                bits = (1 if f[2] else 0) | (2 if f[3] else 0) | (4 if f[4] else 0) | (8 if f[5] else 0)
                pool += [f[0], f[1], bits]
            pool.append(st.fdiv)
            pool.append(len(st.efu))
            for slot, rem in st.efu:
                pool += [slot, rem]
            pool.append(st.efu_res)
            pool.append(st.backup[0] if st.backup else 0)
            pool.append(1 if st.ebit else 0)
            if not st.br:
                pool += [0, 0, 0]
            elif st.br[0] == "s":
                pool += [1, st.br[1] & 0xFF, st.br[1] >> 8]
            else:
                pool += [2, 0, 0]
            pool.append(1 if st.xg else 0)
        out.append("    static const uint8_t kStatePool[] = {")
        for i in range(0, len(pool), 32):
            out.append("        " + ", ".join(str(v) for v in pool[i:i + 32]) + ",")
        out.append("    };")
        out.append("    static const uint32_t kStateOffsets[] = {")
        for i in range(0, len(offsets), 16):
            out.append("        " + ", ".join(str(v) for v in offsets[i:i + 16]) + ",")
        out.append("    };")

    def emit_block(self, out, b, chain):
        w = out.append
        w(f"    static int b{b}(Ctx &c)")
        w("    {")
        w("        VU1State &S = *c.s;")
        w("        uint8_t *const M = c.mem;")
        w("        (void)S; (void)M;")
        self.cyc = 0
        body = []
        last = self.nodes[chain[-1]]
        if len(last.succ) == 2:
            body.append("bool taken = false;")
        for key in chain:
            self.emit_node(body, key)
        for line in body:
            w("        " + line if line else "")
        w("    }")

    def flush_cyc(self, body):
        if self.cyc:
            body.append(f"c.cyc += {self.cyc};")
            self.cyc = 0

    def goto(self, body, key):
        """Transfer to the block that starts at key."""
        self.flush_cyc(body)
        body.append(f"return {self.block_of[key]};")

    def emit_commit(self, body, ev, mac_needed=True):
        kind = ev[0]
        if kind == "flag":
            slot, _, w_mac, w_status, w_sticky, w_clip = ev[1]
            if w_mac and mac_needed:
                body.append(f"S.mac = c.flags[{slot}].mac;")
            if w_status and self.exact:
                body.append(f"S.status = commitStatus(S.status, c.flags[{slot}].status, c.flags[{slot}].sticky);")
            if w_sticky and self.exact:
                body.append(f"S.status = (S.status & 0x03Fu) | (c.flags[{slot}].status & 0xFC0u);")
            if w_clip:
                body.append(f"S.clip = c.flags[{slot}].clip;")
        elif kind == "q":
            body.append("commitQ(S, c);")
        elif kind == "p":
            body.append(f"S.p = c.pPend[{ev[1]}];")

    def emit_flush_end(self, body, st, needs=None):
        """Commit everything pending at program end, in commit order."""
        events, _ = G.advance(st, 255)
        for i, (_, ev) in enumerate(events):
            self.emit_commit(body, ev, needs[i] if needs else True)
        self.cyc += st.max_pending()

    def emit_node(self, body, key):
        pc, st = key
        n = self.nodes[key]
        p = n.pair
        lo_text = ("LOI " + repr(struct.unpack('<f', struct.pack('<I', p.lower))[0])) if p.i_bit else vudis.lower(p.lower, pc)
        body.append(f"// {pc:04x}: {vudis.upper(p.upper)} | {lo_text}" + (f"  [stall {n.stall}]" if n.stall else ""))
        kind = G.lower_kind(p)

        if kind == "XGKICK":
            self.flush_cyc(body)
            vis = isa.VIS(p.lower)
            body.append(f"if (!xgkickReady(c, {n.stall}, S.vi[{vis}])) return deopt(c, 0x{pc:04x}u, {self.state_id(st)});")

        pre_need, issue_need, post_need, end_need = self.mac_needs(key)
        for i, (_, ev) in enumerate(n.pre_events):
            self.emit_commit(body, ev, pre_need[i])
        self.cyc += n.stall

        body.append("{")
        self.emit_pair(body, n, issue_need)
        body.append("}")

        self.cyc += 1
        for i, (_, ev) in enumerate(n.post_events):
            self.emit_commit(body, ev, post_need[i])

        # Control flow
        if n.end is not None:
            self.emit_flush_end(body, n.end_state, end_need)
            self.flush_cyc(body)
            if n.end == "dyn":
                body.append("return endProgram(c, c.jrTarget);")
            else:
                body.append(f"return endProgram(c, 0x{n.end:04x}u);")
            return
        if n.jr_dynamic:
            self.flush_cyc(body)
            body.append("switch (c.jrTarget)")
            body.append("{")
            base = None
            for label, s in n.succ:
                if s is None:
                    continue
                base = s[1]
                body.append(f"case 0x{s[0]:04x}u: return {self.block_of[s]};")
            body.append(f"default: return deopt(c, c.jrTarget, {self.state_id(n.jr_base)});")
            body.append("}")
            return
        if len(n.succ) == 2:
            (_, taken), (_, fall) = n.succ
            self.flush_cyc(body)
            body.append(f"if (taken) return {self.block_of[taken]};")
            body.append(f"return {self.block_of[fall]};")
            return
        succ = n.succ[0][1]
        if succ in self.block_of:
            self.goto(body, succ)
        # otherwise the next node of the chain follows inline

    # ----------------------------------------------------------- pair body
    def emit_pair(self, body, n, mac_needed=True):
        p = n.pair
        up = UpperEmitter(p, n.flag_slots.get("upper"), mac_needed, self.exact)
        up.compute(body)
        if p.i_bit:
            body.append(f"S.i = N({f32_literal(p.lower)});")
        elif up.writes_vf0:
            # The interpreter writes vf00 directly, so the lower op sees it.
            up.store(body)
        lo = LowerEmitter(self, n)
        lo.emit(body)
        if not up.writes_vf0:
            up.store(body)
        if up.writes_vf0:
            body.append("S.vf[0][0] = 0.0f; S.vf[0][1] = 0.0f; S.vf[0][2] = 0.0f; S.vf[0][3] = 1.0f;")


class UpperEmitter:
    def __init__(self, p, flag_slot, mac_needed=True, status_needed=True):
        self.p = p
        self.slot = flag_slot
        self.mac_needed = mac_needed
        self.status_needed = status_needed
        self.lines = []
        self.target = None      # ('vf', reg) | ('acc',)
        self.dest = 0
        self.writes_vf0 = False
        self.simd = False       # result held in the __m128 ur4

    def compute(self, body):
        u = self.p.upper
        op = u & 0x3F
        dest, fs, ft, fd = isa.DEST(u), isa.FS(u), isa.FT(u), isa.FD(u)
        self.dest = dest
        if op <= 0x2F:
            if op <= 0x1B:
                bc = op & 3
                kinds = {0: "ADD", 1: "SUB", 2: "MADD", 3: "MSUB", 4: "MAX", 5: "MINI", 6: "MUL"}
                k = kinds[op >> 2]
                self.arith(body, k, fs, ("bc", ft, bc), ("vf", fd), op)
            elif op in (0x1C, 0x1D, 0x1E, 0x1F, 0x20, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27):
                table = {0x1C: ("MUL", "q"), 0x1D: ("MAX", "i"), 0x1E: ("MUL", "i"), 0x1F: ("MINI", "i"),
                         0x20: ("ADD", "q"), 0x21: ("MADD", "q"), 0x22: ("ADD", "i"), 0x23: ("MADD", "i"),
                         0x24: ("SUB", "q"), 0x25: ("MSUB", "q"), 0x26: ("SUB", "i"), 0x27: ("MSUB", "i")}
                k, src = table[op]
                self.arith(body, k, fs, (src,), ("vf", fd), op)
            else:
                table = {0x28: "ADD", 0x29: "MADD", 0x2A: "MUL", 0x2B: "MAX", 0x2C: "SUB", 0x2D: "MSUB",
                         0x2E: "OPMSUB", 0x2F: "MINI"}
                self.arith(body, table[op], fs, ("vec", ft), ("vf", fd), op)
            return
        if op < 0x3C:
            raise G.GraphError("reserved upper")
        sp = isa.upper_special(u)
        if sp <= 0x0F or 0x18 <= sp <= 0x1B:
            kinds = {0: "ADD", 1: "SUB", 2: "MADD", 3: "MSUB", 6: "MUL"}
            self.arith(body, kinds[sp >> 2], fs, ("bc", ft, sp & 3), ("acc",), op, sp)
        elif 0x10 <= sp <= 0x13:
            div = {0x10: None, 0x11: "16.0f", 0x12: "4096.0f", 0x13: "32768.0f"}[sp]
            self.convert(body, fs, ft, dest, "itof", div)
        elif 0x14 <= sp <= 0x17:
            scale = {0x14: "1.0f", 0x15: "16.0f", 0x16: "4096.0f", 0x17: "32768.0f"}[sp]
            self.convert(body, fs, ft, dest, "ftoi", scale)
        elif sp == 0x1D:
            self.convert(body, fs, ft, dest, "abs", None)
        elif sp == 0x1F:
            body.append(f"clip(c, S.vf[{fs}], S.vf[{ft}][3]); c.flags[{self.slot}].clip = c.workingClip;")
        elif sp in (0x1C, 0x1E, 0x20, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27):
            table = {0x1C: ("MUL", "q"), 0x1E: ("MUL", "i"), 0x20: ("ADD", "q"), 0x21: ("MADD", "q"),
                     0x22: ("ADD", "i"), 0x23: ("MADD", "i"), 0x24: ("SUB", "q"), 0x25: ("MSUB", "q"),
                     0x26: ("SUB", "i"), 0x27: ("MSUB", "i")}
            k, src = table[sp]
            self.arith(body, k, fs, (src,), ("acc",), op, sp)
        elif sp in (0x28, 0x29, 0x2A, 0x2C, 0x2D, 0x2E):
            table = {0x28: "ADD", 0x29: "MADD", 0x2A: "MUL", 0x2C: "SUB", 0x2D: "MSUB", 0x2E: "OPMULA"}
            self.arith(body, table[sp], fs, ("vec", ft), ("acc",), op, sp)
        elif sp in (0x2F, 0x30):
            return
        else:
            raise G.GraphError("reserved upper special")

    def set_target(self, target):
        self.target = target
        if target[0] == "vf" and target[1] == 0 and self.dest:
            self.writes_vf0 = True

    def arith(self, body, kind, fs, src, target, op, sp=None):
        dest = self.dest
        if dest == 0:
            return  # applyDest with dest 0 writes nothing and queues no flags
        self.set_target(target)
        lanes = lanes_of(dest)
        cross = kind in ("OPMULA", "OPMSUB")
        if not cross:
            self.arith_simd(body, kind, fs, src)
            return
        # operand B per lane
        if src[0] == "bc":
            body.append(f"const float ub = N(S.vf[{src[1]}][{src[2]}]);")

            def B(c):
                return "ub"
        elif src[0] == "q":
            body.append("const float ub = N(S.q);")

            def B(c):
                return "ub"
        elif src[0] == "i":
            body.append("const float ub = N(S.i);")

            def B(c):
                return "ub"
        else:
            def B(c):
                return f"N(S.vf[{src[1]}][{CROSS_RIGHT[c] if cross else c}])"
        has_flags = kind not in ("MAX", "MINI")
        flags = has_flags and (self.mac_needed or self.status_needed)
        product_sum = kind in ("MADD", "MSUB", "OPMSUB") and self.status_needed
        for c in lanes:
            a = f"N(S.vf[{fs}][{CROSS_LEFT[c] if cross else c}])"
            if cross and c == 3:
                body.append(f"float ur{c} = 0.0f;")
                if flags:
                    body.append(f"const uint32_t uf{c} = FIN(ur{c}, 0.0);")
                if flags and product_sum:
                    body.append(f"const uint32_t up{c} = PFLAGS(N(S.vf[{fs}][3]), N(S.vf[{src[1]}][3]));")
                continue
            body.append(f"const float ua{c} = {a}; const float ubb{c} = {B(c)};")
            if kind in ("MADD", "MSUB", "OPMSUB"):
                body.append(f"const float uc{c} = N(S.acc[{c}]);")
            if kind == "ADD":
                expr, exact = f"ua{c} + ubb{c}", f"(double)ua{c} + (double)ubb{c}"
            elif kind == "SUB":
                expr, exact = f"ua{c} - ubb{c}", f"(double)ua{c} - (double)ubb{c}"
            elif kind in ("MUL", "OPMULA"):
                expr, exact = f"ua{c} * ubb{c}", f"(double)ua{c} * (double)ubb{c}"
            elif kind == "MADD":
                expr, exact = f"uc{c} + ua{c} * ubb{c}", f"(double)uc{c} + (double)ua{c} * (double)ubb{c}"
            elif kind in ("MSUB", "OPMSUB"):
                expr, exact = f"uc{c} - ua{c} * ubb{c}", f"(double)uc{c} - (double)ua{c} * (double)ubb{c}"
            elif kind == "MAX":
                expr, exact = f"(ua{c} > ubb{c}) ? ua{c} : ubb{c}", None
            elif kind == "MINI":
                expr, exact = f"(ua{c} < ubb{c}) ? ua{c} : ubb{c}", None
            else:
                raise AssertionError(kind)
            if flags:
                body.append(f"float ur{c} = {expr}; const uint32_t uf{c} = FIN(ur{c}, {exact});")
                if product_sum:
                    body.append(f"const uint32_t up{c} = PFLAGS(ua{c}, ubb{c});")
            elif has_flags and kind in ("MADD", "MSUB", "OPMSUB"):
                # The exact result still decides zero/underflow/overflow clamping.
                body.append(f"float ur{c} = {expr}; (void)FIN(ur{c}, {exact});")
            elif has_flags:
                # A single rounding: the float result alone decides the clamp.
                body.append(f"const float ur{c} = FLUSH({expr});")
            else:
                body.append(f"const float ur{c} = {expr};")
        if flags:
            mac = " | ".join(f"MACBITS(uf{c}, {isa.lane_for(c)}u)" for c in lanes)
            body.append(f"c.flags[{self.slot}].mac = {mac};")
            if self.status_needed:
                status = " | ".join(f"uf{c}" for c in lanes)
                sticky = " | ".join(f"up{c}" for c in lanes) if product_sum else "0u"
                body.append(f"c.flags[{self.slot}].status = {status};")
                body.append(f"c.flags[{self.slot}].sticky = {sticky};")

    def arith_simd(self, body, kind, fs, src):
        """All four lanes at once; the same IEEE operations per lane as the
        scalar form (see the *4 helpers in ps2_vu1_jit_ops.h)."""
        dest = self.dest
        fmac_kind = {"ADD": "kFmacAdd", "SUB": "kFmacSub", "MUL": "kFmacMul",
                     "MADD": "kFmacMadd", "MSUB": "kFmacMsub"}.get(kind)
        body.append(f"const __m128 ua4 = N4(LOAD4(S.vf[{fs}]));")
        if src[0] == "bc":
            body.append(f"const __m128 ub4 = _mm_set1_ps(N(S.vf[{src[1]}][{src[2]}]));")
        elif src[0] == "q":
            body.append("const __m128 ub4 = _mm_set1_ps(N(S.q));")
        elif src[0] == "i":
            body.append("const __m128 ub4 = _mm_set1_ps(N(S.i));")
        else:
            body.append(f"const __m128 ub4 = N4(LOAD4(S.vf[{src[1]}]));")
        product_sum = kind in ("MADD", "MSUB")
        if product_sum:
            body.append("const __m128 uc4 = N4(LOAD4(S.acc));")
        acc = "uc4" if product_sum else "ua4"
        flags = fmac_kind is not None and (self.mac_needed or self.status_needed)
        if kind == "MAX":
            body.append("const __m128 ur4 = _mm_max_ps(ua4, ub4);")
        elif kind == "MINI":
            body.append("const __m128 ur4 = _mm_min_ps(ua4, ub4);")
        elif flags or product_sum:
            # Fused-looking ops still need the exact result for the clamp.
            body.append(f"const Fmac4 uq = fmacExact4<{fmac_kind}>(ua4, ub4, {acc});")
            body.append("const __m128 ur4 = uq.value;")
            if flags:
                body.append(f"c.flags[{self.slot}].mac = MAC4<{dest}u>(uq);")
                if self.status_needed:
                    body.append(f"c.flags[{self.slot}].status = STATUS4<{dest}u>(uq);")
                    sticky = f"PSTICKY4<{dest}u>(ua4, ub4)" if product_sum else "0u"
                    body.append(f"c.flags[{self.slot}].sticky = {sticky};")
        else:
            body.append(f"const __m128 ur4 = FLUSH4(roundedOp<{fmac_kind}>(ua4, ub4, ua4));")
        self.simd = True

    def convert(self, body, fs, ft, dest, kind, arg):
        if dest == 0:
            return
        self.set_target(("vf", ft))
        if kind == "itof":
            body.append(f"const __m128 ur4 = ITOF4(S.vf[{fs}], {arg if arg else '1.0f'});")
        elif kind == "ftoi":
            scale = arg.replace("f", "")
            body.append(f"const __m128 ur4 = F2I4(N4(LOAD4(S.vf[{fs}])), {scale});")
        else:
            body.append(f"const __m128 ur4 = ABS4(N4(LOAD4(S.vf[{fs}])));")
        self.simd = True
        return
        for c in lanes_of(dest):
            if kind == "itof":
                conv = f"(float)fbitsi(S.vf[{fs}][{c}])"
                body.append(f"const float ur{c} = {conv}" + (f" / {arg};" if arg else ";"))
            elif kind == "ftoi":
                body.append(f"const float ur{c} = ibitsf(F2I(N(S.vf[{fs}][{c}]), {arg}));")
            else:
                body.append(f"const float ur{c} = std::fabs(N(S.vf[{fs}][{c}]));")

    def store(self, body):
        if self.target is None:
            return
        if self.simd:
            where = "S.acc" if self.target[0] == "acc" else f"S.vf[{self.target[1]}]"
            body.append(f"STORE4<{self.dest}u>({where}, ur4);")
            return
        lanes = lanes_of(self.dest)
        if self.target[0] == "acc":
            body.append(" ".join(f"S.acc[{c}] = ur{c};" for c in lanes))
        else:
            reg = self.target[1]
            body.append(" ".join(f"S.vf[{reg}][{c}] = ur{c};" for c in lanes))


class LowerEmitter:
    def __init__(self, em, n):
        self.em = em
        self.n = n
        self.p = n.pair

    def vi_read(self, reg, for_branch=False):
        if reg == 0:
            return "0"
        st = self.n.mid
        if for_branch and st.backup and st.backup[0] == reg:
            return "c.viBackup"
        return f"S.vi[{reg}]"

    def vi_write(self, body, reg, expr):
        if reg == 0:
            return
        if self.p.lu.delays_next_branch_read:
            body.append(f"c.viBackup = S.vi[{reg}];")
        body.append(f"S.vi[{reg}] = (int32_t)(int16_t)({expr});")

    def vf_write_ok(self, reg):
        return reg != 0 and self.p.suppressed_lower_vf != reg

    def store_lanes(self, body, addr_expr, words, dest):
        """words: list of 4 C++ uint32 expressions."""
        body.append(f"{{ const uint32_t sa = {addr_expr};")
        for c in lanes_of(dest):
            body.append(f"  st32(M + sa + {4 * c}, {words[c]});")
        if self.n.mid.xg:
            self.em.flush_cyc(body)
            body.append(f"  if (c.xgActive) xgkickPatch(c, sa);")
        body.append("}")

    def emit(self, body):
        p = self.p
        if p.i_bit:
            return
        k = G.lower_kind(p)
        lo = p.lower
        dest = isa.DEST(lo)
        vfT, vfS = isa.FT(lo), isa.FS(lo)
        viT, viS, viD = isa.VIT(lo), isa.VIS(lo), isa.VID(lo)
        imm11 = isa.IMM11(lo)
        fsf, ftf = (lo >> 21) & 3, (lo >> 23) & 3
        pc = p.pc
        if k == "":
            return
        if k == "LQ":
            if self.vf_write_ok(vfT) and dest:
                body.append(f"{{ const uint32_t la = ((uint32_t)(S.vi[{viS}] + ({imm11})) << 4) & 0x3FF0u;")
                body.append("  " + " ".join(f"S.vf[{vfT}][{c}] = ld32f(M + la + {4 * c});" for c in lanes_of(dest)) + " }")
        elif k == "SQ":
            if dest:
                self.store_lanes(body, f"((uint32_t)(S.vi[{viT}] + ({imm11})) << 4) & 0x3FF0u",
                                 [f"fbits(S.vf[{vfS}][{c}])" for c in range(4)], dest)
        elif k == "ILW":
            comp = 0 if dest & 8 else 1 if dest & 4 else 2 if dest & 2 else 3
            if viT:
                body.append(f"{{ const uint32_t la = ((uint32_t)(S.vi[{viS}] + ({imm11})) << 4) & 0x3FF0u;")
                self.vi_write(body, viT, f"ld32(M + la + {4 * comp}) & 0xFFFFu")
                body.append("}")
        elif k == "ISW":
            if dest:
                body.append(f"{{ const uint32_t iv = (uint32_t)(uint16_t)S.vi[{viT}];")
                self.store_lanes(body, f"((uint32_t)(S.vi[{viS}] + ({imm11})) << 4) & 0x3FF0u", ["iv"] * 4, dest)
                body.append("}")
        elif k == "IADDIU":
            self.vi_write(body, viT, f"S.vi[{viS}] + {isa.IMM15(lo)}")
        elif k == "ISUBIU":
            self.vi_write(body, viT, f"S.vi[{viS}] - {isa.IMM15(lo)}")
        elif k == "FCEQ":
            self.vi_write(body, 1, f"((S.clip & 0xFFFFFFu) == 0x{lo & 0xFFFFFF:06x}u) ? 1 : 0")
        elif k == "FCSET":
            body.append(f"c.workingClip = 0x{lo & 0xFFFFFF:06x}u; c.flags[{self.n.flag_slots['lower']}].clip = c.workingClip;")
        elif k == "FCAND":
            self.vi_write(body, 1, f"((S.clip & 0x{lo & 0xFFFFFF:06x}u) != 0u) ? 1 : 0")
        elif k == "FCOR":
            self.vi_write(body, 1, f"((S.clip | 0x{lo & 0xFFFFFF:06x}u) == 0xFFFFFFu) ? 1 : 0")
        elif k in ("FSEQ", "FSSET", "FSAND", "FSOR"):
            imm12 = (((lo >> 21) & 1) << 11) | (lo & 0x7FF)
            if k == "FSEQ":
                self.vi_write(body, viT, f"((S.status & 0xFFFu) == 0x{imm12:03x}u) ? 1 : 0")
            elif k == "FSSET":
                if self.em.exact:
                    body.append(f"c.flags[{self.n.flag_slots['lower']}].status = 0x{imm12 & 0xFC0:03x}u;")
            elif k == "FSAND":
                self.vi_write(body, viT, f"(int32_t)((S.status & 0xFFFu) & 0x{imm12:03x}u)")
            else:
                self.vi_write(body, viT, f"(int32_t)((S.status & 0xFFFu) | 0x{imm12:03x}u)")
        elif k == "FMEQ":
            self.vi_write(body, viT, f"((S.mac & 0xFFFFu) == (uint32_t)(uint16_t){self.vi_read(viS)}) ? 1 : 0")
        elif k == "FMAND":
            self.vi_write(body, viT, f"(int32_t)(S.mac & (uint32_t)(uint16_t){self.vi_read(viS)})")
        elif k == "FMOR":
            self.vi_write(body, viT, f"(int32_t)(S.mac | (uint32_t)(uint16_t){self.vi_read(viS)})")
        elif k == "FCGET":
            self.vi_write(body, viT, "(int32_t)(S.clip & 0x0FFFu)")
        elif k == "B":
            pass
        elif k == "BAL":
            self.vi_write(body, viT, f"{(pc + 16) // 8}")
        elif k == "JR":
            if self.n.succ and self.n.succ[0][1][1].br == ("d",):
                body.append(f"c.jrTarget = ((uint32_t)(uint16_t){self.vi_read(viS, True)} * 8u) & 0x3FFFu;")
        elif k == "JALR":
            if self.n.succ and self.n.succ[0][1][1].br == ("d",):
                body.append(f"c.jrTarget = ((uint32_t)(uint16_t){self.vi_read(viS, True)} * 8u) & 0x3FFFu;")
            self.vi_write(body, viT, f"{(pc + 16) // 8}")
        elif k in G.CONDITIONAL:
            a = f"(int16_t){self.vi_read(viS, True)}"
            if k == "IBEQ":
                cond = f"{a} == (int16_t){self.vi_read(viT, True)}"
            elif k == "IBNE":
                cond = f"{a} != (int16_t){self.vi_read(viT, True)}"
            else:
                cond = a + {"IBLTZ": " < 0", "IBGTZ": " > 0", "IBLEZ": " <= 0", "IBGEZ": " >= 0"}[k]
            body.append(f"taken = {cond};")
        elif k == "IADD":
            self.vi_write(body, viD, f"S.vi[{viS}] + S.vi[{viT}]")
        elif k == "ISUB":
            self.vi_write(body, viD, f"S.vi[{viS}] - S.vi[{viT}]")
        elif k == "IADDI":
            self.vi_write(body, viT, f"S.vi[{viS}] + ({isa.sext((lo >> 6) & 0x1F, 5)})")
        elif k == "IAND":
            self.vi_write(body, viD, f"S.vi[{viS}] & S.vi[{viT}]")
        elif k == "IOR":
            self.vi_write(body, viD, f"S.vi[{viS}] | S.vi[{viT}]")
        elif k in ("MOVE", "MR32"):
            if self.vf_write_ok(vfT) and dest:
                if k == "MOVE":
                    srcs = [f"S.vf[{vfS}][{c}]" for c in range(4)]
                else:
                    srcs = [f"S.vf[{vfS}][{(c + 1) & 3}]" for c in range(4)]
                lanes = lanes_of(dest)
                body.append("{ " + " ".join(f"const float lm{c} = {srcs[c]};" for c in lanes))
                body.append("  " + " ".join(f"S.vf[{vfT}][{c}] = lm{c};" for c in lanes) + " }")
        elif k in ("LQI", "LQD"):
            body.append("{")
            if k == "LQD" and viS:
                self.vi_write(body, viS, f"S.vi[{viS}] - 1")
            body.append(f"  const uint32_t la = ((uint32_t)(uint16_t)S.vi[{viS}] << 4) & 0x3FF0u;")
            if self.vf_write_ok(vfT) and dest:
                body.append("  " + " ".join(f"S.vf[{vfT}][{c}] = ld32f(M + la + {4 * c});" for c in lanes_of(dest)))
            if k == "LQI" and viS:
                self.vi_write(body, viS, f"S.vi[{viS}] + 1")
            body.append("}")
        elif k in ("SQI", "SQD"):
            body.append("{")
            if k == "SQD" and viT:
                self.vi_write(body, viT, f"S.vi[{viT}] - 1")
            if dest:
                self.store_lanes(body, f"((uint32_t)(uint16_t)S.vi[{viT}] << 4) & 0x3FF0u",
                                 [f"fbits(S.vf[{vfS}][{c}])" for c in range(4)], dest)
            if k == "SQI" and viT:
                self.vi_write(body, viT, f"S.vi[{viT}] + 1")
            body.append("}")
        elif k == "DIV":
            body.append(f"opDiv(c, S.vf[{vfS}][{fsf}], S.vf[{vfT}][{ftf}]);")
        elif k == "SQRT":
            body.append(f"opSqrt(c, S.vf[{vfT}][{ftf}]);")
        elif k == "RSQRT":
            body.append(f"opRsqrt(c, S.vf[{vfS}][{fsf}], S.vf[{vfT}][{ftf}]);")
        elif k in ("WAITQ", "WAITP"):
            pass
        elif k == "MTIR":
            self.vi_write(body, viT, f"fbits(S.vf[{vfS}][{fsf}]) & 0xFFFFu")
        elif k == "MFIR":
            if self.vf_write_ok(vfT) and dest:
                body.append(f"{{ const float mv = ibitsf((int32_t)(int16_t)(S.vi[{viS}] & 0xFFFF)); " +
                            " ".join(f"S.vf[{vfT}][{c}] = mv;" for c in lanes_of(dest)) + " }")
        elif k in ("ILWR", "ISWR"):
            addr = f"((uint32_t)(uint16_t)S.vi[{viS}] << 4) & 0x3FF0u"
            if k == "ILWR":
                comp = 0 if dest & 8 else 1 if dest & 4 else 2 if dest & 2 else 3
                if viT:
                    body.append(f"{{ const uint32_t la = {addr};")
                    self.vi_write(body, viT, f"ld32(M + la + {4 * comp}) & 0xFFFFu")
                    body.append("}")
            elif dest:
                body.append(f"{{ const uint32_t iv = (uint32_t)(uint16_t)S.vi[{viT}];")
                self.store_lanes(body, addr, ["iv"] * 4, dest)
                body.append("}")
        elif k in ("RNEXT", "RGET"):
            if k == "RNEXT":
                body.append("S.r = rnext(S.r);")
            if self.vf_write_ok(vfT) and dest:
                body.append("{ const float rv = bitsf(S.r); " + " ".join(f"S.vf[{vfT}][{c}] = rv;" for c in lanes_of(dest)) + " }")
        elif k == "RINIT":
            body.append(f"S.r = 0x3F800000u | (fbits(S.vf[{vfS}][{fsf}]) & 0x007FFFFFu);")
        elif k == "RXOR":
            body.append(f"S.r = 0x3F800000u | ((S.r ^ fbits(S.vf[{vfS}][{fsf}])) & 0x007FFFFFu);")
        elif k == "MFP":
            if self.vf_write_ok(vfT) and dest:
                body.append("{ const float pv = S.p; " + " ".join(f"S.vf[{vfT}][{c}] = pv;" for c in lanes_of(dest)) + " }")
        elif k == "XTOP":
            self.vi_write(body, viT, "(int32_t)(S.top & 0x3FFu)")
        elif k == "XITOP":
            self.vi_write(body, viT, "(int32_t)(S.itop & 0x3FFu)")
        elif k == "XGKICK":
            self.em.flush_cyc(body)
            body.append("xgkickStart(c);")
        elif k in ("ESADD", "ERSADD", "ELENG", "ERLENG", "EATANxy", "EATANxz", "ESUM",
                   "ERSQRT", "ESQRT", "ESIN", "ERCPR", "EATAN", "EEXP"):
            slot = self.n.efu_slot
            v = f"S.vf[{vfS}]"
            expr = {
                "ESADD": f"efuSadd({v})", "ERSADD": f"efuRsadd({v})", "ELENG": f"efuLeng({v})",
                "ERLENG": f"efuRleng({v})", "EATANxy": f"efuAtan2({v}[0], {v}[1])",
                "EATANxz": f"efuAtan2({v}[0], {v}[2])", "ESUM": f"efuSum({v})",
                "ERSQRT": f"efuRsqrt({v}[{fsf}])", "ESQRT": f"efuSqrt({v}[{fsf}])",
                "ESIN": f"efuSin({v}[{fsf}])", "ERCPR": f"efuRcpr({v}[{fsf}])",
                "EATAN": f"efuAtan({v}[{fsf}])", "EEXP": f"efuExp({v}[{fsf}])"}[k]
            body.append(f"c.pPend[{slot}] = NR({expr});")
        else:
            raise G.GraphError(f"unhandled lower {k} at {pc:04x}")


def load_capture(cap):
    entries = collections.defaultdict(set)
    for line in open(os.path.join(cap, "entries.txt")):
        h, pc, kind, calls, cycles = line.split()
        entries[h].add(int(pc, 16))
    images = {}
    for h in entries:
        images[h] = open(os.path.join(cap, f"img_{h}.bin"), "rb").read()
    return images, entries


def region_hash(code, pcs):
    """FNV-1a 64 over the reachable pairs, in address order; must match
    ps2_vu1_jit.cpp's regionHash."""
    h = 1469598103934665603
    for start, end in pcs:
        for b in code[start:end]:
            h = ((h ^ b) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return h


def ranges_of(pcs):
    out = []
    for pc in sorted(pcs):
        if out and out[-1][1] == pc:
            out[-1][1] = pc + 8
        else:
            out.append([pc, pc + 8])
    return out


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    exact = "--exact-flags" in sys.argv
    cap, out_path = args[0], args[1]
    images, entries = load_capture(cap)
    out = ["// Generated by scripts/vu1rec/vu1gen.py from a PS2X_VU1_CAPTURE run. Do not edit.",
           "// FFX VU1 microprograms compiled to C++ (see ps2_vu1_jit.h).",
           '#include "runtime/ps2_vu1_jit_ops.h"',
           "",
           "namespace",
           "{",
           "using namespace ps2_vu1_jit;",
           "using namespace ps2_vu1_jit::ops;"]
    programs = []
    for h in sorted(images):
        code = images[h]
        em = Emitter(h[:8], code, sorted(entries[h]), exact)
        em.build()
        em.emit(out)
        pcs_all = {k[0] for k in em.nodes}
        rng = ranges_of(pcs_all)
        programs.append((h[:8], code, em, rng))
        print(f"image {h}: {len(em.nodes)} nodes, {len(em.blocks)} blocks, {len(em.state_list)} states, "
              f"{len(rng)} ranges", file=sys.stderr)
    for name, code, em, rng in programs:
        out.append(f"const uint32_t kRanges_{name}[] = {{" +
                   ", ".join(f"0x{a:04x}u, 0x{b:04x}u" for a, b in rng) + "};")
    out.append("const Program kPrograms[] = {")
    for name, code, em, rng in programs:
        hsh = region_hash(code, rng)
        for e in em.entries:
            out.append(f"    {{0x{hsh:016x}ull, 0x{e:04x}u, kRanges_{name}, {len(rng)}u, img_{name}::entry_{e:04x}, \"{name}:{e:04x}\"}},")
    out.append("};")
    out.append("const bool kRegistered = registerPrograms(kPrograms, sizeof(kPrograms) / sizeof(kPrograms[0]));")
    out.append("}")
    out.append("")
    out.append("// Referenced from ffx_overrides.cpp so the linker keeps this translation unit.")
    out.append("bool ffxVu1ProgramsRegistered() { return kRegistered; }")
    with open(out_path, "w", newline="\n") as f:
        f.write("\n".join(out) + "\n")


if __name__ == "__main__":
    main()
