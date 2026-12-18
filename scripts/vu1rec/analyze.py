"""Reachability and instruction-mix analysis of captured VU1 programs.

Usage: python analyze.py <capture dir>
Reads entries.txt and img_*.bin written by PS2X_VU1_CAPTURE.
"""
import collections
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vu1isa  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import vudis  # noqa: E402

CODE_SIZE = 0x4000


def mnemonic_upper(p):
    text = vudis.upper(p.upper)
    return text.split(".")[0].split(" ")[0].split("[")[0]


def mnemonic_lower(p):
    if p.i_bit:
        return "LOI"
    text = vudis.lower(p.lower, p.pc)
    return text.split(".")[0].split(" ")[0]


def reachable(code, entry):
    """Walk control flow from entry. Returns (pairs, notes)."""
    seen = set()
    pairs = {}
    notes = []
    # Work items: (pc, mode) where mode is 'n' (normal), 'e' (E-bit delay slot),
    # ('b', target_or_None) (branch delay slot).
    work = [(entry, "n")]
    link_returns = set()
    jr_sites = []
    while work:
        item = work.pop()
        if item in seen:
            continue
        seen.add(item)
        pc, mode = item
        p = vu1isa.decode_pair(code, pc)
        pairs[pc] = p
        nxt = (pc + 8) % CODE_SIZE
        br = p.branch
        if isinstance(mode, tuple):  # this pair is a branch delay slot
            if br and br not in ("IBEQ", "IBNE", "IBLTZ", "IBGTZ", "IBLEZ", "IBGEZ"):
                notes.append(f"{pc:04x}: unconditional branch {br} in delay slot")
            elif br:
                notes.append(f"{pc:04x}: conditional branch {br} in delay slot")
            if p.e_bit:
                notes.append(f"{pc:04x}: E bit in branch delay slot")
            targets = [mode[1]] if mode[1] is not None else ["JR"]
            for t in targets:
                if t == "JR":
                    continue
                work.append((t, "n"))
            continue
        if mode == "e":
            if br:
                notes.append(f"{pc:04x}: branch {br} in E-bit delay slot")
            continue  # program ends after this pair
        if br:
            if br in ("B", "BAL"):
                work.append((nxt, ("b", p.branch_target())))
                if br == "BAL" and vu1isa.VIT(p.lower):
                    link_returns.add((pc + 16) % CODE_SIZE)
            elif br in ("JR", "JALR"):
                jr_sites.append(pc)
                work.append((nxt, ("b", None)))
                if br == "JALR" and vu1isa.VIT(p.lower):
                    link_returns.add((pc + 16) % CODE_SIZE)
            else:
                work.append((nxt, ("b", p.branch_target())))
                work.append((nxt, ("b", (pc + 16) % CODE_SIZE)))
            if p.e_bit:
                notes.append(f"{pc:04x}: E bit on branch")
            continue
        if p.e_bit:
            work.append((nxt, "e"))
            continue
        work.append((nxt, "n"))
        # Assume JR may return to any link address seen so far.
        for r in list(link_returns):
            if (r, "n") not in seen and jr_sites:
                work.append((r, "n"))
    # Second pass for link returns discovered late.
    return pairs, notes, link_returns, jr_sites


def main():
    cap = sys.argv[1]
    entries = []
    for line in open(os.path.join(cap, "entries.txt")):
        h, pc, kind, calls, cycles = line.split()
        entries.append((h, int(pc, 16), kind, int(calls), int(cycles)))
    images = {}
    for h, *_ in entries:
        if h not in images:
            images[h] = open(os.path.join(cap, f"img_{h}.bin"), "rb").read()
    for h, code in images.items():
        print(f"=== image {h}")
        all_pairs = {}
        for eh, pc, kind, calls, cycles in entries:
            if eh != h:
                continue
            pairs, notes, links, jrs = reachable(code, pc)
            all_pairs.update(pairs)
            print(f"  entry {pc:04x} {kind}: {len(pairs)} pairs, calls={calls} cycles={cycles} "
                  f"avg={cycles / max(calls, 1):.0f} jr={[hex(x) for x in jrs]} links={[hex(x) for x in sorted(links)]}")
            for n in notes:
                print("    note:", n)
        hist_u = collections.Counter()
        hist_l = collections.Counter()
        flags = collections.Counter()
        for p in all_pairs.values():
            hist_u[mnemonic_upper(p)] += 1
            m = mnemonic_lower(p)
            hist_l[m] += 1
            if p.d_bit or p.t_bit:
                flags["D/T bit"] += 1
            if p.m_bit:
                flags["M bit"] += 1
            if p.uu.reserved or p.lu.reserved:
                flags["reserved"] += 1
            if p.upper_shadow_reg:
                flags["upper/lower same-reg"] += 1
            if p.suppressed_lower_vf:
                flags["suppressed lower write"] += 1
            op = p.upper & 0x3F
            if (op == 0x2E or (op >= 0x3C and vu1isa.upper_special(p.upper) == 0x2E)) and vu1isa.DEST(p.upper) != 0xE:
                flags["OPMULA/OPMSUB dest!=xyz"] += 1
            # upper writes vf00 (non-NOP) while lower reads vf00
            if vu1isa.FD(p.upper) == 0 and op <= 0x2F and vu1isa.DEST(p.upper) and p.lu.vf_read_lanes(0):
                flags["upper writes vf0, lower reads vf0"] += 1
        print("  pairs total:", len(all_pairs))
        print("  upper:", dict(hist_u.most_common()))
        print("  lower:", dict(hist_l.most_common()))
        print("  flags:", dict(flags))


if __name__ == "__main__":
    main()
