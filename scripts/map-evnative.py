#!/usr/bin/env python3
"""Step 3 of the code map: FFX's event script VM and its native function table.

The VM (FUN_00140a00) calls game code by a 16-bit id: group = id >> 12, index = id & 0xfff.
Group tables are installed by FUN_0014b738(group, table) from FUN_00145808; each entry is
16 bytes: start, poll, finish returning a float, finish returning an int (any may be 0).
Reads the tables from the ELF and writes map/event-native.csv (id, role, function), and
adds the VM core and every table function to map/names.csv. Rerun map-inventory.py after.
"""
from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[1]).replace("\\", "/")  # the repository root
import csv
import os
import struct

ROOT = _FFX_ROOT + r""
ELF = f"{ROOT}/extracted/SLUS_203.12"
NAMES = f"{ROOT}/map/names.csv"
FIELDS = ["address", "name", "system", "note", "source", "confidence"]
CODE_LO, CODE_HI = 0x100000, 0x2d6950

# group -> table address, from FUN_00145808 (calls FUN_0014b738(group, table)).
GROUP_TABLES = {0x0: 0x305c40, 0x1: 0x305a48, 0x4: 0x308e48, 0x5: 0x3092b8, 0x6: 0x309ba8,
                0x7: 0x31ceb8, 0x8: 0x30ff40, 0x9: 0x31e128, 0xb: 0x30a508, 0xc: 0x308358,
                0xd: 0x323e38}
DEFAULT_TABLE = 0x308a40
ROLES = ("start", "poll", "finishf", "finish")

# The VM core, as read from the decompile (see map/event-vm.md).
VM_CORE = {
    0x00140a00: ("ev_RunThread", "event script VM: runs one script thread (fetch, 118-opcode switch, waits, runaway guard 0x10000 -> error 6)", "high"),
    0x0013cbd0: ("ev_Fetch", "fetch next instruction as opcode<<24 | 24-bit operand", "high"),
    0x0013cd90: ("ev_PopInt", "pop an integer from the thread's operand stack", "high"),
    0x0013ce58: ("ev_PopFloat", "pop a float from the operand stack", "high"),
    0x0013cd28: ("ev_TopIsInt", "nonzero when the stack top operands are integers (else float math)", "high"),
    0x0013cd58: ("ev_PushInt", "push an integer", "high"),
    0x0013ccc8: ("ev_PushFloat", "push a float", "high"),
    0x0013ca18: ("ev_Jump", "set the thread's script position to a jump target (operand)", "high"),
    0x0013a9f0: ("ev_Error", "script error: 4 call stack full, 5 return with empty stack, 6 runaway (0x10000 ops), 7 bad opcode", "high"),
    0x0014b710: ("ev_NativeEntry", "native function id -> its 16-byte table entry (group id>>12, index id&0xfff)", "high"),
    0x0014b880: ("ev_NativeStart", "native call, stage 1: entry->start (group 6 also flags the worker)", "high"),
    0x0014b830: ("ev_NativePoll", "native call, stage 2: entry->poll -> flags (1 done; none = 5)", "high"),
    0x0014b770: ("ev_NativeFinish", "native call, stage 3: entry->finish (float or int) pushed as the result", "high"),
    0x0014b738: ("ev_SetNativeGroup", "install a native function group table (0 = default table 0x308a40)", "high"),
    0x00145808: ("ev_InitNativeGroups", "installs the native function group tables (0,1,4-9,b,c,d) among other setup", "medium"),
    0x00142498: ("ev_Request", "request: target worker runs an entry (args self, target, mode 0/1/2 = no wait/wait start/wait end, priority, entry); refused if a request of that priority is queued", "high"),
    0x001423e8: ("ev_RequestForce", "request as ev_Request, always queued", "high"),
    0x00142540: ("ev_RequestOnce", "request as ev_Request, refused if the same entry is already queued", "high"),
    0x00142418: ("ev_RequestUnlessSamePriority", "queue unless the target has a request of this priority (node nibble +0xe)", "high"),
    0x001423b8: ("ev_RequestAlways", "queue the request", "high"),
    0x001424c8: ("ev_RequestUnlessSameEntry", "queue unless the target has a request for this entry (node +8)", "high"),
    0x00142158: ("ev_QueueRequest", "put a request node on the target worker's queue (+0x80; free nodes +0x88, none -> error 3): entry +8, requester +0xa, target +0xc, priority +0xe, mode +0xf", "high"),
    0x001408b8: ("ev_OpRequestNoWait", "ops 0x36, 0x45-0x49: pop entry, target, priority; request without waiting; 0x47-0x49 gated by context+0x60", "high"),
    0x001405a8: ("ev_OpRequestWaitStart", "ops 0x37, 0x4a-0x4e: request and wait until it starts (thread state 1)", "high"),
    0x00140730: ("ev_OpRequestWaitEnd", "ops 0x38, 0x4f-0x53: request and wait until it ends (thread state 1)", "high"),
    0x0013aac8: ("ev_Worker", "worker index -> worker (event object) pointer", "medium"),
    0x0013aec0: ("ev_TargetWorker", "script target operand -> worker index (negative = none)", "medium"),
    0x00142600: ("ev_EntryBusy", "ops 0x77/0x78 and thread state 2: is a worker's entry still running", "medium"),
    0x00142c18: ("ev_EndThread", "ops 0x3c-0x3f, 0x54: end the current script thread", "medium"),
    0x0013d078: ("ev_StoreVarInt", "store an integer into a script variable (ops 0x20/0x21/0x23/0x24)", "medium"),
    0x0013d1a0: ("ev_StoreVarFloat", "store a float into a script variable", "medium"),
    0x0013cb38: ("ev_VarDescriptor", "script variable operand -> descriptor (type in bits 28-31, 6 = float)", "medium"),
    0x0013d540: ("ev_PushVar", "op 0x22: push a script variable's value", "medium"),
}


def load():
    rows = {}
    if os.path.exists(NAMES):
        with open(NAMES, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                rows[int(r["address"], 16)] = r
    return rows


def save(rows):
    with open(NAMES, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for a in sorted(rows):
            r = dict(rows[a])
            r["address"] = f"0x{a:08x}"
            w.writerow({k: r.get(k, "") for k in FIELDS})


# Native id groups (id >> 12); group names from FFXDataParser's ScriptConstants (Karifean, MIT).
# Group 0 ("Common") mixes field, text, sound and save natives, so it keeps the catch-all tag.
GROUP_SYSTEMS = {0x0: "event:native", 0x1: "event:math", 0x4: "event:sg", 0x5: "event:chr",
                 0x6: "event:camera", 0x7: "event:battle", 0x8: "event:map", 0x9: "event:mount",
                 0xB: "event:movie", 0xC: "event:debug", 0xD: "event:spheregrid"}


def group_system(uses):
    """system of a native function from the groups of the ids using it"""
    groups = {int(u.split(".")[0], 16) >> 12 for u in uses}
    return GROUP_SYSTEMS.get(groups.pop(), "event:native") if len(groups) == 1 else "event:native"


def main():
    data = open(ELF, "rb").read()
    # Program header 0 maps file offset -> VA 0x100000.
    phoff = struct.unpack_from("<I", data, 0x1c)[0]
    _, off, va, _, filesz, _, _, _ = struct.unpack_from("<8I", data, phoff)

    def word(addr):
        return struct.unpack_from("<I", data, off + addr - va)[0] if va <= addr < va + filesz - 3 else None

    starts = sorted(set(GROUP_TABLES.values()) | {DEFAULT_TABLE})
    entries = []
    for group, table in sorted(GROUP_TABLES.items()):
        limit = min([s for s in starts if s > table] or [table + 0x1000 * 16])
        index = 0
        while table + index * 16 + 16 <= limit and index < 0x1000:
            ptrs = [word(table + index * 16 + 4 * k) for k in range(4)]
            if any(p is None for p in ptrs) or any(p and not (CODE_LO <= p < CODE_HI) for p in ptrs):
                break
            for role, p in zip(ROLES, ptrs):
                if p:
                    entries.append(((group << 12) | index, role, p))
            index += 1
    os.makedirs(f"{ROOT}/map", exist_ok=True)
    with open(f"{ROOT}/map/event-native.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "role", "function"])
        for fid, role, p in entries:
            w.writerow([f"0x{fid:04x}", role, f"0x{p:08x}"])

    rows = load()
    by_func = {}
    for fid, role, p in entries:
        by_func.setdefault(p, []).append(f"{fid:04x}.{role}")
    named = 0
    for p, uses in by_func.items():
        row = rows.get(p, {"name": "", "system": "", "note": "", "source": "", "confidence": ""})
        if row.get("source") in ("", "event-native", "native-names"):
            if len(uses) == 1:
                fid, role = uses[0].split(".")
                row["name"] = f"evfn_{fid.upper()}_{role}"
            else:
                row["name"] = row.get("name") or ""
            row["system"] = group_system(uses)
            row["note"] = "script native function " + ", ".join(uses[:8]) + (f" (+{len(uses) - 8} more)" if len(uses) > 8 else "")
            row["source"] = "event-native"
            row["confidence"] = "high"
            rows[p] = row
            named += 1
    # Meanings worked out per id (map/native-names.csv): functions used by one id only get
    # <name>_<role>.
    curated_ids = {}
    path = f"{ROOT}/map/native-names.csv"
    if os.path.exists(path):
        for r in csv.DictReader(open(path, encoding="utf-8")):
            curated_ids[int(r["id"], 16)] = r
    for fid, role, p in entries:
        c = curated_ids.get(fid)
        if not c or len(by_func.get(p, [])) != 1:
            continue
        row = rows[p]
        if row.get("source") not in ("", "event-native", "native-names"):
            continue
        row.update({"name": f"{c['name']}_{role}", "system": group_system(by_func[p]),
                    "note": f"script native {fid:04x} ({role}): {c['meaning']}", "source": "native-names",
                    "confidence": c["confidence"]})
    for addr, (name, note, conf) in VM_CORE.items():
        rows[addr] = {"name": name, "system": "event:vm", "note": note, "source": "read:decompile", "confidence": conf}
    save(rows)
    groups = sorted({fid >> 12 for fid, _, _ in entries})
    print(f"{len(entries)} table slots, {len({e[0] for e in entries})} native ids in groups {[hex(g) for g in groups]}, "
          f"{len(by_func)} distinct functions ({named} recorded); VM core {len(VM_CORE)}")


if __name__ == "__main__":
    main()
