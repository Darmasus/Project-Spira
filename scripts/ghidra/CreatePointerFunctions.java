// Creates functions at code addresses that are only reachable through
// pointers stored in data sections (e.g. thunk tables called via JALR), which
// auto-analysis leaves undisassembled and the recompiler therefore never emits.
// Only targets outside every existing function body are considered.
// @category FFX
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.address.AddressIterator;
import ghidra.program.model.listing.Instruction;
import ghidra.program.model.listing.InstructionIterator;
import ghidra.program.model.symbol.ReferenceManager;
import ghidra.program.model.listing.Function;
import ghidra.program.model.mem.Memory;
import ghidra.program.model.mem.MemoryBlock;

import java.util.TreeSet;

public class CreatePointerFunctions extends GhidraScript {
    @Override
    public void run() throws Exception {
        Memory memory = currentProgram.getMemory();
        MemoryBlock text = memory.getBlock(".text");
        TreeSet<Long> candidates = new TreeSet<>();

        for (MemoryBlock block : memory.getBlocks()) {
            if (block.isExecute() || !block.isInitialized() || block == text) {
                continue;
            }
            String name = block.getName();
            if (!(name.startsWith(".data") || name.startsWith(".rodata") || name.startsWith(".sdata"))) {
                continue;
            }
            Address cursor = block.getStart();
            while (cursor.add(3).compareTo(block.getEnd()) <= 0 && !monitor.isCancelled()) {
                long value = memory.getInt(cursor) & 0xFFFFFFFFL;
                if ((value & 3L) == 0) {
                    Address target = toAddr(value);
                    if (text.contains(target) && getFunctionContaining(target) == null) {
                        candidates.add(value);
                    }
                }
                cursor = cursor.add(4);
            }
        }

        // Code-built pointers (lui/addiu pairs) show up as references recorded
        // by the constant-reference analyzer rather than as data words.
        ReferenceManager references = currentProgram.getReferenceManager();
        AddressIterator destinations = references.getReferenceDestinationIterator(text.getAddressRange().getMinAddress(), true);
        while (destinations.hasNext() && !monitor.isCancelled()) {
            Address target = destinations.next();
            if (!text.contains(target)) {
                break;
            }
            if ((target.getOffset() & 3L) == 0 && getFunctionContaining(target) == null) {
                candidates.add(target.getOffset());
            }
        }

        // Code-built pointers the analyzer did not record: scan for lui rX, hi
        // followed (within 64 instructions) by addiu/ori rY, rX, lo.
        long[] hi = new long[32];
        long[] hiAt = new long[32];
        java.util.Arrays.fill(hiAt, -1L);
        long textStart = text.getStart().getOffset();
        long textEnd = text.getEnd().getOffset();
        for (long offset = textStart; offset + 3 <= textEnd && !monitor.isCancelled(); offset += 4) {
            long word = memory.getInt(toAddr(offset)) & 0xFFFFFFFFL;
            int opcode = (int) (word >>> 26);
            int rs = (int) ((word >>> 21) & 31);
            int rt = (int) ((word >>> 16) & 31);
            long imm = word & 0xFFFFL;
            if (opcode == 0x0F) { // lui
                hi[rt] = imm << 16;
                hiAt[rt] = offset;
            } else if ((opcode == 0x09 || opcode == 0x0D) && hiAt[rs] >= 0 && offset - hiAt[rs] <= 256) {
                long value = opcode == 0x09 ? (hi[rs] + (short) imm) & 0xFFFFFFFFL : (hi[rs] | imm);
                Address target = toAddr(value);
                if ((value & 3L) == 0 && text.contains(target) && getFunctionContaining(target) == null) {
                    candidates.add(value);
                }
            }
        }

        // Branches into the delay slot of an unconditional jump (a shared nop)
        // continue at the following instruction, which flow analysis never
        // reaches. Make that continuation a function, or label it when it lies
        // inside one, so the recompiler emits an entry for it.
        int labelled = 0;
        InstructionIterator instructions = currentProgram.getListing().getInstructions(text.getStart(), true);
        while (instructions.hasNext() && !monitor.isCancelled()) {
            Instruction branch = instructions.next();
            if (!text.contains(branch.getAddress())) {
                break;
            }
            if (!branch.getFlowType().isConditional() || !branch.getFlowType().isJump()) {
                continue;
            }
            for (Address target : branch.getFlows()) {
                Instruction jump = getInstructionAt(target.subtract(4));
                if (jump == null || jump.getFlowType().isCall() || jump.getFlowType().isConditional()
                        || !(jump.getFlowType().isJump() || jump.getFlowType().isTerminal())) {
                    continue;
                }
                Address continuation = target.add(4);
                if (!text.contains(continuation)) {
                    continue;
                }
                if (getFunctionContaining(continuation) == null) {
                    candidates.add(continuation.getOffset());
                } else if (getFunctionAt(continuation) == null
                        && currentProgram.getSymbolTable().getPrimarySymbol(continuation) == null) {
                    createLabel(continuation, String.format("fallthru_%08x", continuation.getOffset()), true);
                    labelled++;
                }
            }
        }
        println("delay-slot continuations labelled inside functions: " + labelled);

        int created = 0;
        for (long value : candidates) {
            Address target = toAddr(value);
            if (getFunctionContaining(target) != null) {
                continue; // absorbed by a function created earlier in this pass
            }
            if (getInstructionAt(target) == null) {
                disassemble(target);
            }
            if (getInstructionAt(target) == null) {
                continue;
            }
            Function function = createFunction(target, null);
            if (function != null) {
                created++;
                println("created " + function.getName() + " @ " + target + " size=" + function.getBody().getNumAddresses());
            }
        }
        println("pointer targets outside functions: " + candidates.size() + ", functions created: " + created);
    }
}
