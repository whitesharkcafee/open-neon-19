// Answers questions about the analysed arm64 engine (project work/ghidra64), by
// file address (the library's own addresses, as in tools/build_apk.py).
// Run headless with -process and -noanalysis. Arguments: <commands file> <output file>
// Commands, one per line:
//   D <hex>          decompile the function containing the address
//   X <hex>          the code that refers to the address, with its function
//   S <text>         strings containing the text, with the functions that use them
//   C <hex>          functions that call the function containing the address
//   N <hex> <name>   name the function containing the address
// @category FM19
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;

import ghidra.app.decompiler.*;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.*;
import ghidra.program.model.data.*;
import ghidra.program.model.listing.*;
import ghidra.program.model.symbol.*;

public class Query64 extends GhidraScript {

    private PrintWriter out;

    private Address at(long offset) {
        return currentProgram.getImageBase().add(offset);
    }

    private long off(Address a) {
        return a.subtract(currentProgram.getImageBase());
    }

    private String where(Address a) {
        Function f = currentProgram.getFunctionManager().getFunctionContaining(a);
        if (f == null) return String.format("%x (no function)", off(a));
        return String.format("%x in %s@%x", off(a), f.getName(), off(f.getEntryPoint()));
    }

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        out = new PrintWriter(Files.newBufferedWriter(Paths.get(args[1]), StandardCharsets.UTF_8));
        DecompInterface decompiler = new DecompInterface();
        decompiler.openProgram(currentProgram);
        for (String line : Files.readAllLines(Paths.get(args[0]), StandardCharsets.UTF_8)) {
            line = line.trim();
            if (line.isEmpty()) continue;
            String[] f = line.split("\\s+", 3);
            out.println("=== " + line);
            try {
                switch (f[0]) {
                    case "D" -> decompile(decompiler, at(Long.parseLong(f[1], 16)));
                    case "X" -> references(at(Long.parseLong(f[1], 16)));
                    case "C" -> callers(at(Long.parseLong(f[1], 16)));
                    case "S" -> strings(line.substring(2));
                    case "N" -> {
                        Function fn = currentProgram.getFunctionManager().getFunctionContaining(at(Long.parseLong(f[1], 16)));
                        if (fn != null) fn.setName(f[2], SourceType.USER_DEFINED);
                    }
                    default -> out.println("unknown command");
                }
            } catch (Exception e) {
                out.println("failed: " + e);
            }
            out.flush();
        }
        out.close();
    }

    private void decompile(DecompInterface decompiler, Address address) {
        Function f = currentProgram.getFunctionManager().getFunctionContaining(address);
        if (f == null) {
            out.println("no function at " + address);
            return;
        }
        DecompileResults r = decompiler.decompileFunction(f, 120, monitor);
        out.println("// " + f.getName() + " at " + String.format("%x", off(f.getEntryPoint())));
        out.println(r.decompileCompleted() ? r.getDecompiledFunction().getC() : "decompile failed: " + r.getErrorMessage());
    }

    private void references(Address address) {
        for (Reference r : getReferencesTo(address)) out.println("  from " + where(r.getFromAddress()));
    }

    private void callers(Address address) {
        Function f = currentProgram.getFunctionManager().getFunctionContaining(address);
        if (f == null) return;
        for (Reference r : getReferencesTo(f.getEntryPoint()))
            out.println("  from " + where(r.getFromAddress()) + " " + r.getReferenceType());
    }

    private void strings(String text) {
        DataIterator it = currentProgram.getListing().getDefinedData(true);
        while (it.hasNext()) {
            Data d = it.next();
            if (!(d.getValue() instanceof String s) || !s.contains(text)) continue;
            out.println(String.format("%x \"%s\"", off(d.getAddress()), s.replace("\n", "\\n")));
            for (Reference r : getReferencesTo(d.getAddress())) out.println("    used at " + where(r.getFromAddress()));
        }
    }
}
