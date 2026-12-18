// Prints references to each address (or "lo:hi" range) argument with the containing function.
// @category FFX
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.symbol.Reference;

public class XrefsTo extends GhidraScript {
    @Override
    public void run() throws Exception {
        for (String arg : getScriptArgs()) {
            String[] parts = arg.split(":");
            long lo = Long.decode(parts[0]);
            long hi = parts.length > 1 ? Long.decode(parts[1]) : lo;
            println("== refs to " + arg);
            for (long a = lo; a <= hi; ++a) {
                Address to = toAddr(a);
                for (Reference ref : getReferencesTo(to)) {
                    Function f = getFunctionContaining(ref.getFromAddress());
                    println("  " + to + " <- " + ref.getFromAddress() + " " + ref.getReferenceType()
                        + " in " + (f == null ? "?" : f.getName()));
                }
            }
        }
    }
}
