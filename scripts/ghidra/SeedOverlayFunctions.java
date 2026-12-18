// Seeds functions in a run-time-loaded code module (an EE overlay wrapped as
// an ELF by make-overlay-elf.py), where code and data share one block:
//  - every word of the module's leading entry table (argument: table size in
//    words, default 32) that points into the module;
//  - every aligned word anywhere in the module that points into the module
//    at an "addiu sp, sp, -N" prologue (function pointer tables).
// @category FFX
import ghidra.app.cmd.disassemble.DisassembleCommand;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.mem.Memory;
import ghidra.program.model.mem.MemoryBlock;

import java.util.TreeSet;

public class SeedOverlayFunctions extends GhidraScript {
    @Override
    public void run() throws Exception {
        Memory memory = currentProgram.getMemory();
        MemoryBlock text = memory.getBlock(".text");
        String[] args = getScriptArgs();
        int tableWords = args.length > 0 ? Integer.parseInt(args[0]) : 32;
        long start = text.getStart().getOffset();
        long end = text.getEnd().getOffset();
        TreeSet<Long> seeds = new TreeSet<>();

        for (int i = 0; i < tableWords; ++i) {
            long value = memory.getInt(toAddr(start + 4L * i)) & 0xFFFFFFFFL;
            if (value >= start && value <= end && (value & 3L) == 0)
                seeds.add(value);
        }
        for (long cursor = start; cursor + 3 <= end && !monitor.isCancelled(); cursor += 4) {
            long value = memory.getInt(toAddr(cursor)) & 0xFFFFFFFFL;
            if (value < start || value > end || (value & 3L) != 0)
                continue;
            if (isPrologue(memory, value))
                seeds.add(value);
        }
        // lui rX, hi ; ... ; addiu/ori rY, rX, lo  within 16 instructions
        for (long cursor = start; cursor + 3 <= end && !monitor.isCancelled(); cursor += 4) {
            long lui = memory.getInt(toAddr(cursor)) & 0xFFFFFFFFL;
            if ((lui >>> 26) != 0x0F)
                continue;
            long reg = (lui >>> 16) & 31;
            long hi = (lui & 0xFFFF) << 16;
            for (int k = 1; k <= 16 && cursor + 4L * k + 3 <= end; ++k) {
                long next = memory.getInt(toAddr(cursor + 4L * k)) & 0xFFFFFFFFL;
                long op = next >>> 26;
                if ((op == 0x09 || op == 0x0D) && ((next >>> 21) & 31) == reg) {
                    long lo = next & 0xFFFF;
                    long value = op == 0x09 ? (hi + (short) lo) & 0xFFFFFFFFL : (hi | lo);
                    if (value >= start && value <= end && (value & 3L) == 0 && isPrologue(memory, value))
                        seeds.add(value);
                    break;
                }
            }
        }

        int created = 0;
        for (long value : seeds) {
            Address target = toAddr(value);
            if (getFunctionAt(target) != null)
                continue;
            new DisassembleCommand(target, null, true).applyTo(currentProgram, monitor);
            if (createFunction(target, null) != null)
                ++created;
        }
        println("seeds " + seeds.size() + " created " + created);
    }

    // addiu $sp, $sp, -imm (0x27BDxxxx with a negative immediate)
    private static boolean isPrologue(Memory memory, long address) throws Exception {
        long word = memory.getInt(memory.getProgram().getAddressFactory().getDefaultAddressSpace().getAddress(address)) & 0xFFFFFFFFL;
        return (word & 0xFFFF0000L) == 0x27BD0000L && (word & 0x8000L) != 0;
    }
}
