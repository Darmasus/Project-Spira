// Decompiles every function of an IRX module's export table (magic 0x41C00000),
// printing "export <ordinal> @ <address>" before each function's C.
// @category FFX
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.mem.Memory;
import ghidra.program.model.mem.MemoryBlock;

public class DecompileIrxExports extends GhidraScript {
    @Override
    public void run() throws Exception {
        Memory memory = currentProgram.getMemory();
        DecompInterface decompiler = new DecompInterface();
        decompiler.openProgram(currentProgram);
        for (MemoryBlock block : memory.getBlocks()) {
            if (!block.isInitialized())
                continue;
            for (Address a = block.getStart(); a.compareTo(block.getEnd().subtract(4)) < 0; a = a.add(4)) {
                if (memory.getInt(a) != 0x41C00000)
                    continue;
                byte[] name = new byte[8];
                memory.getBytes(a.add(12), name);
                println("export table at " + a + " name " + new String(name).trim());
                Address cursor = a.add(20);
                for (int ordinal = 0; ordinal < 64; ++ordinal, cursor = cursor.add(4)) {
                    long target = memory.getInt(cursor) & 0xFFFFFFFFL;
                    if (target == 0)
                        break;
                    Address entry = toAddr(target);
                    Function function = getFunctionAt(entry);
                    if (function == null) {
                        disassemble(entry);
                        function = createFunction(entry, null);
                    }
                    println("==== export " + ordinal + " @ " + entry);
                    if (function == null)
                        continue;
                    DecompileResults results = decompiler.decompileFunction(function, 60, monitor);
                    if (results.decompileCompleted())
                        println(results.getDecompiledFunction().getC());
                }
            }
        }
    }
}
