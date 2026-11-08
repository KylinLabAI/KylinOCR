//go:build cgo && windows

package kylinocr

/*
#cgo CFLAGS: -std=c11
#include <stdlib.h>
#include <windows.h>

// Add dir to the Windows loader's user search path. The search mode is switched
// to LOAD_LIBRARY_SEARCH_DEFAULT_DIRS once so user directories are consulted
// BEFORE System32: Windows 11 ships its own onnxruntime.dll (Windows ML, ORT
// 1.17) in System32 and the legacy PATH ordering would bind the 1.28-built
// core to that ABI-incompatible runtime.
static int kylin_add_dll_dir(const char *path) {
    static int initialized = 0;
    if (!initialized) {
        SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
        initialized = 1;
    }
    wchar_t wide[32768];
    int written = MultiByteToWideChar(CP_UTF8, 0, path, -1, wide, 32768);
    if (written <= 0) {
        return 0;
    }
    return AddDllDirectory(wide) ? 1 : 0;
}
*/
import "C"

import (
	"fmt"
	"unsafe"
)

// AddDllDirectory puts dir ahead of the system directories in the Windows
// loader search order. Windows 11 ships its own onnxruntime.dll under
// System32 (Windows ML) and the loader prefers it over PATH, which would bind
// a 1.28-built core to the wrong runtime. Call this for the directory that
// holds the ONNX Runtime the core targets, before loading the core.
//
// It is a no-op on non-Windows hosts (see dll_other.go).
func AddDllDirectory(dir string) error {
	cDir := C.CString(dir)
	defer C.free(unsafe.Pointer(cDir))
	if C.kylin_add_dll_dir(cDir) == 0 {
		return fmt.Errorf("kylinocr: AddDllDirectory(%q) failed", dir)
	}
	return nil
}
