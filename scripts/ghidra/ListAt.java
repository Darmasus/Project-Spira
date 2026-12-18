// Prints the instruction listing starting at each "address:count" argument.
// "text+0x..." addresses an offset into .text (IRX modules are relocatable).
// @category FFX
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Instruction;

public class ListAt extends GhidraScript {
    @Override
    public void run() throws Exception {
        for (String arg : getScriptArgs()) {
            String[] parts = arg.split(":");
            Address address = parts[0].startsWith("text+")
                ? currentProgram.getMemory().getBlock(".text").getStart().add(Long.decode(parts[0].substring(5)))
                : toAddr(Long.decode(parts[0]));
            int count = parts.length > 1 ? Integer.parseInt(parts[1]) : 32;
            println("== " + arg);
            for (int i = 0; i < count; i++) {
                Instruction insn = getInstructionAt(address);
                if (insn == null) {
                    disassemble(address);
                    insn = getInstructionAt(address);
                }
                if (insn == null) {
                    println(address + ": <no instruction>");
                    break;
                }
                println(address + ": " + insn);
                address = insn.getMaxAddress().add(1);
            }
        }
    }
}
