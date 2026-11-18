//go:build cgo

package kylinocr

/*
#include <stdlib.h>
#include <stdint.h>

int kylin_go_facade_bind(const char *path);
int kylin_go_facade_count(void);
int kylin_go_facade_describe(int index, char *out, int capacity);
void *kylin_go_facade_create(const char *type, const char *id);
int kylin_go_facade_recognize(void *engine, const uint8_t *rgb, int width, int height,
                              char **out_texts, int max_blocks);
void kylin_go_facade_destroy(void *engine);
const char *kylin_go_facade_last_error(void);
*/
import "C"

import (
	"fmt"
	"path/filepath"
	"runtime"
	"strings"
	"unsafe"
)

// Facade is a thin handle over the core generic OCR facade. All discovery,
// provider selection and recognition stay in the native core.
type Facade struct {
	bound bool
}

// LoadFacade resolves libkylin_ocr_facade from a staged core directory.
func LoadFacade(libDir string) (*Facade, error) {
	name := "libkylin_ocr_facade.so"
	if runtime.GOOS == "windows" {
		name = "kylin_ocr_facade.dll"
	} else if runtime.GOOS == "darwin" {
		name = "libkylin_ocr_facade.dylib"
	}
	path := C.CString(filepath.Join(libDir, name))
	defer C.free(unsafe.Pointer(path))
	if missing := C.kylin_go_facade_bind(path); missing != 0 {
		return nil, fmt.Errorf("facade binding missing %d symbols", int(missing))
	}
	return &Facade{bound: true}, nil
}

// Descriptor is the catalog row resolved by the core.
type Descriptor struct {
	ID, Type, SkipReason string
	Available            bool
}

func (f *Facade) Catalog() ([]Descriptor, error) {
	if !f.bound {
		return nil, fmt.Errorf("facade is not loaded")
	}
	count := int(C.kylin_go_facade_count())
	result := make([]Descriptor, 0, count)
	for index := 0; index < count; index++ {
		buffer := C.malloc(1024)
		rc := C.kylin_go_facade_describe(C.int(index), (*C.char)(buffer), C.int(1024))
		if rc != 0 {
			C.free(buffer)
			return nil, f.lastError()
		}
		parts := strings.Split(C.GoString((*C.char)(buffer)), "\x1f")
		row := Descriptor{SkipReason: ""}
		if len(parts) > 0 {
			row.ID = parts[0]
		}
		if len(parts) > 1 {
			row.Type = parts[1]
		}
		if len(parts) > 2 {
			row.Available = parts[2] == "1"
		}
		if len(parts) > 3 {
			row.SkipReason = parts[3]
		}
		result = append(result, row)
		C.free(buffer)
	}
	return result, nil
}

func (f *Facade) lastError() error {
	return fmt.Errorf("facade: %s", C.GoString(C.kylin_go_facade_last_error()))
}

// Create binds one engine to one descriptor id.
func (f *Facade) Create(kind, id string) (*FacadeEngine, error) {
	cKind, cID := C.CString(kind), C.CString(id)
	defer C.free(unsafe.Pointer(cKind))
	defer C.free(unsafe.Pointer(cID))
	handle := C.kylin_go_facade_create(cKind, cID)
	if handle == nil {
		return nil, f.lastError()
	}
	return &FacadeEngine{handle: handle}, nil
}

// FacadeEngine owns one native engine handle.
type FacadeEngine struct {
	handle unsafe.Pointer
}

// Recognize returns the core-written UTF-8 text of each block.
func (e *FacadeEngine) Recognize(rgb []byte, width, height, maxBlocks int) ([]string, error) {
	if len(rgb) < width*height*3 {
		return nil, fmt.Errorf("RGB buffer is smaller than width*height*3")
	}
	texts := make([]*C.char, maxBlocks)
	defer func() {
		for _, text := range texts[:cap(texts)] {
			if text != nil {
				C.free(unsafe.Pointer(text))
			}
		}
	}()
	count := int(C.kylin_go_facade_recognize(e.handle,
		(*C.uint8_t)(unsafe.Pointer(&rgb[0])), C.int(width), C.int(height),
		&texts[0], C.int(maxBlocks)))
	if count < 0 {
		return nil, fmt.Errorf("facade recognize failed")
	}
	result := make([]string, 0, count)
	for index := 0; index < count; index++ {
		result = append(result, C.GoString(texts[index]))
	}
	return result, nil
}

// Close releases the native engine deterministically.
func (e *FacadeEngine) Close() {
	if e.handle != nil {
		C.kylin_go_facade_destroy(e.handle)
		e.handle = nil
	}
}
