// Creates functions at the given addresses (hex, one per argument): code that
// only run-time-loaded modules call, so the boot executable's analysis never
// reaches it. An argument "@path" reads more addresses from a file (one per line).
// @category FFX
import ghidra.app.cmd.disassemble.DisassembleCommand;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;

import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.List;

public class CreateFunctionsAt extends GhidraScript {
    @Override
    public void run() throws Exception {
        List<String> addresses = new ArrayList<>();
        for (String arg : getScriptArgs()) {
            if (arg.startsWith("@")) {
                for (String line : Files.readAllLines(Paths.get(arg.substring(1))))
                    if (!line.isBlank())
                        addresses.add(line.trim());
            } else {
                addresses.add(arg);
            }
        }
        int created = 0, existing = 0, failed = 0;
        for (String arg : addresses) {
            Address target = toAddr(Long.parseLong(arg.replaceFirst("^0[xX]", ""), 16));
            if (getFunctionAt(target) != null) {
                ++existing;
                continue;
            }
            new DisassembleCommand(target, null, true).applyTo(currentProgram, monitor);
            if (createFunction(target, null) != null) {
                ++created;
            } else {
                ++failed;
                println("FAILED " + target);
            }
        }
        println("created " + created + ", existing " + existing + ", failed " + failed);
    }
}
