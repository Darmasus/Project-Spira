// Prints the decompiled C of the function containing each address argument,
// plus its callers, from an already-analyzed headless Ghidra project.
// @category FFX
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;

public class DecompileAt extends GhidraScript {
    @Override
    public void run() throws Exception {
        DecompInterface decompiler = new DecompInterface();
        decompiler.openProgram(currentProgram);
        for (ghidra.program.model.mem.MemoryBlock block : currentProgram.getMemory().getBlocks()) {
            println("block " + block.getName() + " " + block.getStart() + "-" + block.getEnd());
        }
        for (String arg : getScriptArgs()) {
            // "text+0x..." addresses an offset into .text (IRX modules are relocatable).
            Address address = arg.startsWith("text+")
                ? currentProgram.getMemory().getBlock(".text").getStart().add(Long.decode(arg.substring(5)))
                : toAddr(Long.decode(arg));
            Function function = getFunctionContaining(address);
            if (function == null) {
                println("== " + arg + ": no containing function");
                continue;
            }
            println("== " + arg + " in " + function.getName() + " @ " + function.getEntryPoint());
            for (Function caller : function.getCallingFunctions(monitor)) {
                println("   caller: " + caller.getName() + " @ " + caller.getEntryPoint());
            }
            DecompileResults results = decompiler.decompileFunction(function, 60, monitor);
            println(results.decompileCompleted()
                ? results.getDecompiledFunction().getC()
                : "   decompile failed: " + results.getErrorMessage());
        }
        decompiler.dispose();
    }
}
