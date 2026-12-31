package tech.kylinlab.kylin.ocr;

import java.lang.foreign.AddressLayout;
import java.lang.foreign.Arena;
import java.lang.foreign.FunctionDescriptor;
import java.lang.foreign.MemoryLayout;
import java.lang.foreign.MemorySegment;
import java.lang.foreign.SymbolLookup;
import java.lang.foreign.ValueLayout;
import java.lang.invoke.MethodHandle;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

/**
 * Thin Panama binding over the core generic OCR facade (TODO-021).
 * All discovery, provider selection and OCR stay in the native core.
 */
public final class Facade implements AutoCloseable {
    private static final ValueLayout.OfInt I32 = ValueLayout.JAVA_INT;
    private static final ValueLayout.OfLong I64 = ValueLayout.JAVA_LONG;
    private static final AddressLayout PTR = ValueLayout.ADDRESS;

    private final Arena arena = Arena.ofShared();
    private final MethodHandle count;
    private final MethodHandle describe;
    private final MethodHandle find;
    private final MethodHandle create;
    private final MethodHandle recognize;
    private final MethodHandle destroy;
    private final MethodHandle lastError;

    public Facade(String libraryPath) {
        SymbolLookup symbols = SymbolLookup.libraryLookup(libraryPath, arena);
        count = down(symbols, "kylin_ocr_catalog_count", FunctionDescriptor.of(I32));
        describe = down(symbols, "kylin_ocr_catalog_describe",
                FunctionDescriptor.of(I32, I32, PTR));
        find = down(symbols, "kylin_ocr_catalog_find",
                FunctionDescriptor.of(I32, PTR, PTR));
        create = down(symbols, "kylin_ocr_engine_create",
                FunctionDescriptor.of(I32, PTR, PTR, PTR, PTR));
        recognize = down(symbols, "kylin_ocr_engine_recognize",
                FunctionDescriptor.of(I32, PTR, PTR, I32, I32, PTR, PTR, I32, PTR, PTR));
        destroy = down(symbols, "kylin_ocr_engine_destroy", FunctionDescriptor.ofVoid(PTR));
        lastError = down(symbols, "kylin_ocr_engine_last_error_message",
                FunctionDescriptor.of(PTR));
    }

    private static MethodHandle down(SymbolLookup lookup, String name, FunctionDescriptor descriptor) {
        return lookup.find(name)
                .map(symbol -> java.lang.foreign.Linker.nativeLinker().downcallHandle(symbol, descriptor))
                .orElseThrow(() -> new IllegalStateException("missing facade symbol: " + name));
    }

    private void check(int code) {
        if (code != 0) {
            String message = "";
            try {
                MemorySegment pointer = (MemorySegment) lastError.invoke();
                if (!pointer.equals(MemorySegment.NULL)) {
                    message = pointer.reinterpret(Long.MAX_VALUE).getString(0, StandardCharsets.UTF_8);
                }
            } catch (Throwable ignored) {
                // Preserve the original contract code as the useful signal.
            }
            throw new IllegalStateException("OCR facade error " + code + ": " + message);
        }
    }

    public int version() {
        return 1; // KYLIN_OCR_FACADE_VERSION; queried by the C ABI in other bindings.
    }

    public List<MemorySegment> catalog() {
        List<MemorySegment> result = new ArrayList<>();
        try {
            int size = (int) count.invoke();
            for (int index = 0; index < size; index++) {
                MemorySegment descriptor = arena.allocate(1024);
                check((int) describe.invoke(index, descriptor));
                result.add(descriptor);
            }
        } catch (Throwable error) {
            throw new IllegalStateException(error);
        }
        return result;
    }

    public MemorySegment find(String id) {
        try (Arena local = Arena.ofConfined()) {
            MemorySegment descriptor = arena.allocate(1024);
            check((int) find.invoke(local.allocateFrom(id, StandardCharsets.UTF_8), descriptor));
            return descriptor;
        } catch (Throwable error) {
            throw new IllegalStateException(error);
        }
    }

    public Engine create(String type, String implementationId) {
        try (Arena local = Arena.ofConfined()) {
            MemorySegment policy = local.allocate(32);
            policy.set(ValueLayout.JAVA_INT, 0, 32); // struct_size
            MemorySegment handle = local.allocate(PTR.byteSize());
            check((int) create.invoke(local.allocateFrom(type, StandardCharsets.UTF_8),
                    local.allocateFrom(implementationId, StandardCharsets.UTF_8),
                    policy, handle));
            return new Engine(this, handle.get(PTR, 0));
        } catch (Throwable error) {
            throw new IllegalStateException(error);
        }
    }

    void recognize(MemorySegment engine, MemorySegment rgb, int width, int height,
                   MemorySegment blocks, int maxBlocks, MemorySegment countOut,
                   MemorySegment summary) {
        try {
            check((int) recognize.invoke(engine, rgb, width, height,
                    MemorySegment.NULL, blocks, maxBlocks, countOut, summary));
        } catch (Throwable error) {
            throw new IllegalStateException(error);
        }
    }

    @Override
    public void close() {
        arena.close();
    }

    public static final class Engine implements AutoCloseable {
        private final Facade facade;
        private final MemorySegment handle;

        Engine(Facade facade, MemorySegment handle) {
            this.facade = facade;
            this.handle = handle;
        }

        public int recognize(MemorySegment rgb, int width, int height, MemorySegment blocks) {
            try (Arena local = Arena.ofConfined()) {
                MemorySegment count = local.allocate(I32.byteSize());
                facade.recognize(handle, rgb, width, height, blocks,
                        (int) (blocks.byteSize() / 1048), count, MemorySegment.NULL);
                return count.get(I32, 0);
            }
        }

        @Override
        public void close() {
            try {
                facade.destroy.invoke(handle);
            } catch (Throwable error) {
                throw new IllegalStateException(error);
            }
        }
    }
}
