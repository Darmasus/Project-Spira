"""Minimal PS2 VU microcode disassembler (upper + lower pairs).

Usage: python vudis.py vu1_code.bin [start_byte_addr] [end_byte_addr]
Each 64-bit pair is lower (low word) then upper (high word).
"""
import struct
import sys

BC = "xyzw"


def dest(i):
    d = (i >> 21) & 0xF
    return "".join(c for c, bit in zip("xyzw", (8, 4, 2, 1)) if d & bit) or "-"


UPPER = {
    **{0x00 + k: f"ADD{BC[k]}" for k in range(4)},
    **{0x04 + k: f"SUB{BC[k]}" for k in range(4)},
    **{0x08 + k: f"MADD{BC[k]}" for k in range(4)},
    **{0x0C + k: f"MSUB{BC[k]}" for k in range(4)},
    **{0x10 + k: f"MAX{BC[k]}" for k in range(4)},
    **{0x14 + k: f"MINI{BC[k]}" for k in range(4)},
    **{0x18 + k: f"MUL{BC[k]}" for k in range(4)},
    0x1C: "MULq", 0x1D: "MAXi", 0x1E: "MULi", 0x1F: "MINIi", 0x20: "ADDq", 0x21: "MADDq",
    0x22: "ADDi", 0x23: "MADDi", 0x24: "SUBq", 0x25: "MSUBq", 0x26: "SUBi", 0x27: "MSUBi",
    0x28: "ADD", 0x29: "MADD", 0x2A: "MUL", 0x2B: "MAX", 0x2C: "SUB", 0x2D: "MSUB",
    0x2E: "OPMSUB", 0x2F: "MINI",
}
UPPER_SPECIAL = {
    **{0x00 + k: f"ADDA{BC[k]}" for k in range(4)},
    **{0x04 + k: f"SUBA{BC[k]}" for k in range(4)},
    **{0x08 + k: f"MADDA{BC[k]}" for k in range(4)},
    **{0x0C + k: f"MSUBA{BC[k]}" for k in range(4)},
    0x10: "ITOF0", 0x11: "ITOF4", 0x12: "ITOF12", 0x13: "ITOF15",
    0x14: "FTOI0", 0x15: "FTOI4", 0x16: "FTOI12", 0x17: "FTOI15",
    **{0x18 + k: f"MULA{BC[k]}" for k in range(4)},
    0x1C: "MULAq", 0x1D: "ABS", 0x1E: "MULAi", 0x1F: "CLIP", 0x20: "ADDAq", 0x21: "MADDAq",
    0x22: "ADDAi", 0x23: "MADDAi", 0x24: "SUBAq", 0x25: "MSUBAq", 0x26: "SUBAi", 0x27: "MSUBAi",
    0x28: "ADDA", 0x29: "MADDA", 0x2A: "MULA", 0x2C: "SUBA", 0x2D: "MSUBA", 0x2E: "OPMULA",
    0x2F: "NOP",
}

LOWER = {
    0x00: "LQ", 0x01: "SQ", 0x04: "ILW", 0x05: "ISW", 0x08: "IADDIU", 0x09: "ISUBIU",
    0x10: "FCEQ", 0x11: "FCSET", 0x12: "FCAND", 0x13: "FCOR", 0x14: "FSEQ", 0x15: "FSSET",
    0x16: "FSAND", 0x17: "FSOR", 0x18: "FMEQ", 0x1A: "FMAND", 0x1B: "FMOR", 0x1C: "FCGET",
    0x20: "B", 0x21: "BAL", 0x24: "JR", 0x25: "JALR", 0x28: "IBEQ", 0x29: "IBNE",
    0x2C: "IBLTZ", 0x2D: "IBGTZ", 0x2E: "IBLEZ", 0x2F: "IBGEZ",
}
LOWER_OP = {0x30: "IADD", 0x31: "ISUB", 0x32: "IADDI", 0x34: "IAND", 0x35: "IOR"}
LOWER_SPECIAL = {
    0x30: "MOVE", 0x31: "MR32", 0x34: "LQI", 0x35: "SQI", 0x36: "LQD", 0x37: "SQD",
    0x38: "DIV", 0x39: "SQRT", 0x3A: "RSQRT", 0x3B: "WAITQ", 0x3C: "MTIR", 0x3D: "MFIR",
    0x3E: "ILWR", 0x3F: "ISWR", 0x40: "RNEXT", 0x41: "RGET", 0x42: "RINIT", 0x43: "RXOR",
    0x64: "MFP", 0x68: "XTOP", 0x69: "XITOP", 0x6C: "XGKICK", 0x70: "ESADD", 0x71: "ERSADD",
    0x72: "ELENG", 0x73: "ERLENG", 0x74: "EATANxy", 0x75: "EATANxz", 0x76: "ESUM",
    0x78: "ESQRT", 0x79: "ERSQRT", 0x7A: "ERCPR", 0x7B: "WAITP", 0x7C: "ESIN", 0x7D: "EATAN",
    0x7E: "EEXP",
}


def upper(i):
    flags = "".join(f for f, b in (("[I]", 31), ("[E]", 30), ("[M]", 29), ("[D]", 28), ("[T]", 27)) if (i >> b) & 1)
    op = i & 0x3F
    ft, fs, fd = (i >> 16) & 31, (i >> 11) & 31, (i >> 6) & 31
    if op >= 0x3C:
        sop = (((i >> 6) & 0x1F) << 2) | (i & 3)
        name = UPPER_SPECIAL.get(sop, f"?u{sop:02x}")
        if name == "NOP":
            return "NOP" + flags
        if name == "CLIP":
            return f"CLIPw.xyz vf{fs:02d}, vf{ft:02d}w{flags}"
        if name.startswith(("ITOF", "FTOI", "ABS")):
            return f"{name}.{dest(i)} vf{ft:02d}, vf{fs:02d}{flags}"
        if name.endswith(("q", "i")) or name[-1] in BC:
            return f"{name}.{dest(i)} ACC, vf{fs:02d}" + ("" if name.endswith(("q", "i")) else f", vf{ft:02d}") + flags
        return f"{name}.{dest(i)} ACC, vf{fs:02d}, vf{ft:02d}{flags}"
    name = UPPER.get(op, f"?u{op:02x}")
    if name.endswith(("q", "i")):
        return f"{name}.{dest(i)} vf{fd:02d}, vf{fs:02d}{flags}"
    return f"{name}.{dest(i)} vf{fd:02d}, vf{fs:02d}, vf{ft:02d}{flags}"


def sext(value, bits):
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def lower(i, addr):
    top = (i >> 25) & 0x7F
    it, is_, id_ = (i >> 16) & 31, (i >> 11) & 31, (i >> 6) & 31
    imm11 = sext(i & 0x7FF, 11)
    if top == 0x40:
        op = i & 0x3F
        if op >= 0x3C:
            sop = (((i >> 6) & 0x1F) << 2) | (i & 3)
            name = LOWER_SPECIAL.get(sop, f"?l{sop:02x}")
            fsf, ftf = BC[(i >> 21) & 3], BC[(i >> 23) & 3]
            if name in ("DIV", "RSQRT"):
                return f"{name} Q, vf{is_:02d}{fsf}, vf{it:02d}{ftf}"
            if name == "SQRT":
                return f"SQRT Q, vf{it:02d}{ftf}"
            if name in ("LQI", "LQD"):
                return f"{name}.{dest(i)} vf{it:02d}, (vi{is_:02d}{'++' if name == 'LQI' else '--'})"
            if name in ("SQI", "SQD"):
                return f"{name}.{dest(i)} vf{is_:02d}, (vi{it:02d}{'++' if name == 'SQI' else '--'})"
            if name in ("MOVE", "MR32"):
                return f"{name}.{dest(i)} vf{it:02d}, vf{is_:02d}"
            if name == "MTIR":
                return f"MTIR vi{it:02d}, vf{is_:02d}{fsf}"
            if name == "MFIR":
                return f"MFIR.{dest(i)} vf{it:02d}, vi{is_:02d}"
            if name in ("ILWR", "ISWR"):
                return f"{name}.{dest(i)} vi{it:02d}, (vi{is_:02d})"
            if name in ("XTOP", "XITOP"):
                return f"{name} vi{it:02d}"
            if name == "XGKICK":
                return f"XGKICK vi{is_:02d}"
            if name in ("MFP", "RGET", "RNEXT"):
                return f"{name}.{dest(i)} vf{it:02d}"
            if name.startswith("E") or name in ("RINIT", "RXOR"):
                return f"{name} P, vf{is_:02d}{fsf}"
            return name
        name = LOWER_OP.get(op, f"?l{op:02x}")
        if name == "IADDI":
            return f"IADDI vi{it:02d}, vi{is_:02d}, {sext((i >> 6) & 31, 5)}"
        return f"{name} vi{id_:02d}, vi{is_:02d}, vi{it:02d}"
    name = LOWER.get(top, f"?L{top:02x}")
    if name in ("LQ", "SQ"):
        if name == "LQ":
            return f"LQ.{dest(i)} vf{it:02d}, {imm11}(vi{is_:02d})"
        return f"SQ.{dest(i)} vf{is_:02d}, {imm11}(vi{it:02d})"
    if name in ("ILW", "ISW"):
        return f"{name}.{dest(i)} vi{it:02d}, {imm11}(vi{is_:02d})"
    if name in ("IADDIU", "ISUBIU"):
        imm15 = ((i >> 10) & 0x7800) | (i & 0x7FF)
        return f"{name} vi{it:02d}, vi{is_:02d}, 0x{imm15:x}"
    if name.startswith(("FC", "FM", "FS")):
        if name in ("FCSET",):
            return f"FCSET 0x{i & 0xFFFFFF:06x}"
        if name == "FCGET":
            return f"FCGET vi{it:02d}"
        if name.startswith("FC"):
            return f"{name} vi01, 0x{i & 0xFFFFFF:06x}"
        return f"{name} vi{it:02d}, vi{is_:02d}"
    if name in ("B", "BAL"):
        target = addr + 8 + imm11 * 8
        return f"{name} vi{it:02d}, 0x{target:04x}" if name == "BAL" else f"B 0x{target:04x}"
    if name in ("JR", "JALR"):
        return f"{name} vi{is_:02d}" if name == "JR" else f"JALR vi{it:02d}, vi{is_:02d}"
    if name.startswith("IB"):
        target = addr + 8 + imm11 * 8
        if name in ("IBEQ", "IBNE"):
            return f"{name} vi{it:02d}, vi{is_:02d}, 0x{target:04x}"
        return f"{name} vi{is_:02d}, 0x{target:04x}"
    return name


def main():
    code = open(sys.argv[1], "rb").read()
    start = int(sys.argv[2], 0) if len(sys.argv) > 2 else 0
    end = int(sys.argv[3], 0) if len(sys.argv) > 3 else len(code)
    for addr in range(start & ~7, min(end, len(code)), 8):
        lo, hi = struct.unpack_from("<II", code, addr)
        if hi & 0x80000000:  # I bit: lower word is a float loaded into I
            low_text = f"LOI {struct.unpack('<f', struct.pack('<I', lo))[0]:g}"
        else:
            low_text = lower(lo, addr)
        print(f"{addr:04x}: {upper(hi):44s} {low_text}")


if __name__ == "__main__":
    main()
