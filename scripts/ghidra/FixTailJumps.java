// Marks tail jumps out of a run-time-loaded module ("j" to an address with no memory in the
// program, i.e. into the boot executable) as CALL_RETURN, so the decompiler shows a call and a
// return instead of flowing into missing memory ("bad instruction data"), then redoes the
// disassembly and function bodies that stopped there.
// @category FFX
import ghidra.app.cmd.disassemble.DisassembleCommand;
import ghidra.app.cmd.function.CreateFunctionCmd;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.FlowOverride;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.Instruction;
import ghidra.program.model.listing.InstructionIterator;
import ghidra.program.model.mem.Memory;

import java.util.ArrayList;
import java.util.List;

public class FixTailJumps extends GhidraScript {
    @Override
    public void run() throws Exception {
        Memory memory = currentProgram.getMemory();
        List<Instruction> jumps = new ArrayList<>();
        InstructionIterator it = currentProgram.getListing().getInstructions(true);
        while (it.hasNext()) {
            Instruction insn = it.next();
            String m = insn.getMnemonicString();
            if (!m.equals("j") && !m.equals("_j"))
                continue;
            Address[] flows = insn.getFlows();
            if (flows.length == 1 && !memory.contains(flows[0]))
                jumps.add(insn);
        }
        for (Instruction insn : jumps) {
            insn.setFlowOverride(FlowOverride.CALL_RETURN);
            // code after the delay slot may have been left undecoded
            Address next = insn.getAddress().add(8);
            if (memory.contains(next) && getInstructionAt(next) == null)
                new DisassembleCommand(next, null, true).applyTo(currentProgram, monitor);
        }
        int fixed = 0;
        for (Function f : currentProgram.getFunctionManager().getFunctions(true)) {
            if (CreateFunctionCmd.fixupFunctionBody(currentProgram, f, monitor))
                ++fixed;
        }
        println("tail jumps " + jumps.size() + ", function bodies redone " + fixed);
    }
}
