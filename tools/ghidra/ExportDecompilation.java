// Names functions from tools/decompile.py's work list and decompiles the selected
// ones into one C-like file per class. Run headless with -noanalysis.
// Arguments: <work list> <output directory>
// @category FM19
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;

import ghidra.app.cmd.disassemble.DisassembleCommand;
import ghidra.app.decompiler.*;
import ghidra.app.decompiler.parallel.*;
import ghidra.app.script.GhidraScript;
import ghidra.app.util.NamespaceUtils;
import ghidra.program.model.address.*;
import ghidra.program.model.data.*;
import ghidra.program.model.listing.*;
import ghidra.program.model.symbol.*;
import ghidra.util.task.TaskMonitor;

public class ExportDecompilation extends GhidraScript {

    private record Result(long address, String file, String code) {}

    private Address at(long offset) {
        return currentProgram.getImageBase().add(offset);
    }

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        Path out = Paths.get(args[1]);
        List<long[]> functions = new ArrayList<>();      // {start, end}
        Map<Long, String[]> names = new HashMap<>();     // start -> {namespace, name, file}
        List<long[]> strings = new ArrayList<>();
        Map<Long, String> helpers = new TreeMap<>();

        for (String line : Files.readAllLines(Paths.get(args[0]), StandardCharsets.UTF_8)) {
            String[] f = line.split("\t", -1);
            long address = Long.parseLong(f[1], 16);
            switch (f[0]) {
                case "F" -> functions.add(new long[] {address, Long.parseLong(f[2], 16)});
                case "N" -> names.put(address, new String[] {f[2], f[3], f[4]});
                case "H" -> helpers.put(address, f[2]);
                case "S" -> strings.add(new long[] {address, Long.parseLong(f[2])});
                default -> throw new IOException("bad line: " + line);
            }
        }

        // Use file addresses, like the other tools (the ELF loader defaults to 0x10000).
        currentProgram.setImageBase(toAddr(0), true);

        // Strings first, so that flow disassembly cannot run into them.
        println("defining " + strings.size() + " strings");
        for (long[] s : strings) {
            try {
                currentProgram.getListing().createData(at(s[0]), new StringDataType(), (int) s[1] + 1);
            } catch (Exception overlapping) {
                // A shorter literal inside a longer one: keep the first.
            }
        }

        println("disassembling " + functions.size() + " functions");
        AddressSet starts = new AddressSet();
        for (long[] f : functions) starts.add(at(f[0]));
        new DisassembleCommand(starts, null, true).applyTo(currentProgram, monitor);

        println("creating functions");
        FunctionManager manager = currentProgram.getFunctionManager();
        for (long[] f : functions) {
            monitor.checkCancelled();
            Address entry = at(f[0]);
            if (manager.getFunctionAt(entry) != null) continue;
            try {
                manager.createFunction(null, entry, new AddressSet(entry, at(f[1] - 1)), SourceType.ANALYSIS);
            } catch (Exception overlapping) {
                // Left unnamed; calls to it show as a raw address.
            }
        }

        // Runtime helpers and PLT stubs. Typing the String constructor's argument makes
        // the decompiler print string literals instead of their addresses.
        for (Map.Entry<Long, String> helper : helpers.entrySet()) {
            Address entry = at(helper.getKey());
            if (manager.getFunctionAt(entry) == null) {
                new DisassembleCommand(entry, null, true).applyTo(currentProgram, monitor);
                try {
                    // A preceding function without unwind data may have swallowed it.
                    Function outer = manager.getFunctionContaining(entry);
                    if (outer != null) {
                        outer.setBody(new AddressSet(outer.getEntryPoint(), entry.subtract(1)));
                    }
                    manager.createFunction(null, entry, new AddressSet(entry, entry.add(11)), SourceType.ANALYSIS);
                } catch (Exception overlapping) {
                    printerr("helper " + helper.getValue() + ": " + overlapping.getMessage());
                    continue;
                }
            }
            Function function = manager.getFunctionAt(entry);
            try {
                function.setName(helper.getValue(), SourceType.USER_DEFINED);
                if (helper.getValue().equals("hx_String")) {
                    function.setReturnType(VoidDataType.dataType, SourceType.USER_DEFINED);
                    function.replaceParameters(Function.FunctionUpdateType.DYNAMIC_STORAGE_ALL_PARAMS, true,
                            SourceType.USER_DEFINED,
                            new ParameterImpl("out", new PointerDataType(VoidDataType.dataType), currentProgram),
                            new ParameterImpl("text", new PointerDataType(CharDataType.dataType), currentProgram),
                            new ParameterImpl("length", IntegerDataType.dataType, currentProgram));
                }
            } catch (Exception clash) {
                printerr("helper " + helper.getValue() + ": " + clash.getMessage());
            }
        }

        println("applying " + names.size() + " names");
        Map<String, Namespace> namespaces = new HashMap<>();
        List<Function> selected = new ArrayList<>();
        Map<Long, String> files = new HashMap<>();
        for (Map.Entry<Long, String[]> e : names.entrySet()) {
            monitor.checkCancelled();
            Function function = manager.getFunctionAt(at(e.getKey()));
            if (function == null) continue;
            String[] n = e.getValue();
            try {
                Namespace ns = currentProgram.getGlobalNamespace();
                if (!n[0].isEmpty()) {
                    ns = namespaces.get(n[0]);
                    if (ns == null) {
                        ns = NamespaceUtils.createNamespaceHierarchy(n[0], null, currentProgram, SourceType.USER_DEFINED);
                        namespaces.put(n[0], ns);
                    }
                }
                function.getSymbol().setNameAndNamespace(n[1], ns, SourceType.USER_DEFINED);
            } catch (Exception clash) {
                printerr("name " + n[0] + "::" + n[1] + ": " + clash.getMessage());
            }
            if (!n[2].isEmpty()) {
                selected.add(function);
                files.put(function.getEntryPoint().getOffset(), n[2]);
            }
        }

        println("decompiling " + selected.size() + " functions");
        DecompileConfigurer configure = decompiler -> {
            decompiler.setOptions(new DecompileOptions());
            decompiler.toggleCCode(true);
            decompiler.toggleSyntaxTree(false);
        };
        DecompilerCallback<Result> callback = new DecompilerCallback<>(currentProgram, configure) {
            @Override
            public Result process(DecompileResults results, TaskMonitor m) {
                Function function = results.getFunction();
                long offset = function.getEntryPoint().getOffset();
                long address = offset - currentProgram.getImageBase().getOffset();
                String code = results.decompileCompleted()
                        ? results.getDecompiledFunction().getC()
                        : "// decompilation failed: " + results.getErrorMessage() + "\n";
                return new Result(address, files.get(offset), code);
            }
        };
        callback.setTimeout(60);
        List<Result> results;
        try {
            results = ParallelDecompiler.decompileFunctions(callback, selected, monitor);
        } finally {
            callback.dispose();
        }

        results.sort(Comparator.comparingLong(Result::address));
        Map<String, StringBuilder> contents = new TreeMap<>();
        int failed = 0;
        for (Result r : results) {
            if (r.code().startsWith("// decompilation failed")) failed++;
            contents.computeIfAbsent(r.file(), k -> new StringBuilder())
                    .append(String.format("%n// ---- 0x%x%n", r.address()))
                    .append(r.code());
        }
        for (Map.Entry<String, StringBuilder> e : contents.entrySet()) {
            Path file = out.resolve(e.getKey());
            Files.createDirectories(file.getParent());
            Files.writeString(file, e.getValue(), StandardCharsets.UTF_8);
        }
        println("wrote " + contents.size() + " files, " + results.size() + " functions, " + failed + " failed");
    }
}
