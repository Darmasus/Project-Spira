// Writes the decompiled C of every function of the program to one file (argument 1),
// each headed by "== <name> @ <entry>" and its callers, for grepping offline.
// @category FFX
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.listing.Function;

import java.io.FileWriter;
import java.io.PrintWriter;

public class DecompileAll extends GhidraScript {
    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        DecompInterface decompiler = new DecompInterface();
        decompiler.openProgram(currentProgram);
        int count = 0;
        try (PrintWriter out = new PrintWriter(new FileWriter(args[0]))) {
            for (Function function : currentProgram.getFunctionManager().getFunctions(true)) {
                if (monitor.isCancelled())
                    break;
                out.println("== " + function.getName() + " @ " + function.getEntryPoint());
                StringBuilder callers = new StringBuilder();
                for (Function caller : function.getCallingFunctions(monitor))
                    callers.append(' ').append(caller.getEntryPoint());
                out.println("   callers:" + callers);
                DecompileResults results = decompiler.decompileFunction(function, 60, monitor);
                out.println(results.decompileCompleted()
                    ? results.getDecompiledFunction().getC()
                    : "   decompile failed: " + results.getErrorMessage());
                if (++count % 500 == 0)
                    println("decompiled " + count);
            }
        }
        println("done " + count);
        decompiler.dispose();
    }
}
