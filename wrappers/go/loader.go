//go:build cgo

// Package kylinocr is the Go binding for the KylinOCR SDK.
//
// It is a thin consumer of the published C ABI: the four module libraries
// (cls / det / rec / ocr) are resolved at run time from the per-platform core
// asset, never linked at build time, exactly like the Python / Dart / Swift /
// Java wrappers.
//
//	lib, err := kylinocr.Load("/path/to/kylinocr-v0.1.0-windows-x64/lib")
//	if err != nil { ... }
//	engine, err := lib.NewOcr(detModel, recModel, dict)
//	...
//
// cgo is required (the dynamic loader is a C shim); no third-party Go module
// is needed.
package kylinocr

/*
#cgo CFLAGS: -std=c11
// `dlopen` lives in libdl on glibc < 2.34 (newer glibc folds it into libc, but
// linking -ldl stays correct there). Without this the package fails to link on
// older Linux hosts with "undefined reference to `dlopen'".
#cgo linux LDFLAGS: -ldl
#include <stdlib.h>
#include <stdint.h>

int kylin_go_bind(const char *cls_path, const char *det_path,
                  const char *rec_path, const char *ocr_path);
void kylin_go_probe(const char *cls_path, const char *det_path,
                    const char *rec_path, const char *ocr_path,
                    int *libraries, int *symbols);

void *kylin_go_cls_create(const char *model_path);
int kylin_go_cls_classify(void *handle, const uint8_t *rgb, int width, int height);
void kylin_go_cls_destroy(void *handle);

void *kylin_go_det_create(const char *model_path);
int kylin_go_det_detect(void *handle, const uint8_t *rgb, int width, int height,
                        void *out_boxes, int max_boxes, int *out_count);
void kylin_go_det_destroy(void *handle);

void *kylin_go_rec_create(const char *model_path, const char *dict_path);
int kylin_go_rec_recognize(void *handle, const uint8_t *rgb, int width, int height,
                           char *out_text, int out_text_size, float *out_confidence);
void kylin_go_rec_destroy(void *handle);

void *kylin_go_ocr_create(const char *det_path, const char *rec_path,
                          const char *dict_path);
int kylin_go_ocr_recognize(void *handle, const uint8_t *rgb, int width, int height,
                           void *out_results, int max_results, int *out_count);
void kylin_go_ocr_destroy(void *handle);

int kylin_go_rotate180(const uint8_t *src, int width, int height, uint8_t *dst);
const char *kylin_go_last_error(int module);
*/
import "C"

import (
	"bytes"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"sync"
	"unsafe"
)

// TextBox is one detected text region: four clockwise corners + confidence.
type TextBox struct {
	X     [4]float32
	Y     [4]float32
	Score float32
}

// Block is one OCR result: the eight box coordinates, the recognised UTF-8
// text (exactly TextLen bytes) and the recognition confidence.
type Block struct {
	Box        [8]float32
	Text       string
	Confidence float32
}

// cTextBox mirrors `KylinTextBox` (kylin_det.h) byte for byte.
type cTextBox struct {
	x     [4]float32
	y     [4]float32
	score float32
}

// cOcrResult mirrors `KylinOcrResult` (kylin_ocr.h) byte for byte:
// box[8] at 0, text_len at 32, text[1024] at 36, confidence at 1060.
type cOcrResult struct {
	Box        [8]float32
	TextLen    int32
	Text       [1024]byte
	Confidence float32
}

// Library owns the resolved binding. One instance per process.
type Library struct {
	dir string
}

var (
	loadOnce sync.Once
	loadErr  error
	loaded   *Library
)

// Probe reports how many of the four module libraries load from dir and how
// many of the 17 public symbols resolve. It does not affect Load.
func Probe(dir string) (libraries int, symbols int) {
	paths := libraryPaths(dir)
	defer freePaths(paths)
	var libs, syms C.int
	C.kylin_go_probe(paths[0], paths[1], paths[2], paths[3], &libs, &syms)
	return int(libs), int(syms)
}

// Load resolves the four module libraries from dir. It is idempotent: the
// directory that wins is the one supplied to the first successful call.
func Load(dir string) (*Library, error) {
	loadOnce.Do(func() {
		paths := libraryPaths(dir)
		missing := int(C.kylin_go_bind(paths[0], paths[1], paths[2], paths[3]))
		freePaths(paths)
		if missing != 0 {
			loadErr = fmt.Errorf(
				"kylinocr: %d C-ABI symbols could not be resolved from %q "+
					"(cls/det/rec/ocr must all be present)", missing, dir)
			return
		}
		loaded = &Library{dir: dir}
	})
	if loadErr != nil {
		return nil, loadErr
	}
	return loaded, nil
}

// Dir is the directory the binding was resolved from.
func (l *Library) Dir() string { return l.dir }

// libraryPaths returns the four module paths in cls, det, rec, ocr order.
func libraryPaths(dir string) [4]*C.char {
	bases := [4]string{"kylin_cls", "kylin_det", "kylin_rec", "kylin_ocr"}
	var out [4]*C.char
	for i, base := range bases {
		out[i] = C.CString(resolveLibrary(dir, base))
	}
	return out
}

func freePaths(paths [4]*C.char) {
	for _, path := range paths {
		if path != nil {
			C.free(unsafe.Pointer(path))
		}
	}
}

func resolveLibrary(dir, base string) string {
	for _, name := range libraryCandidates(base) {
		path := filepath.Join(dir, name)
		if fileExists(path) {
			return path
		}
	}
	return filepath.Join(dir, libraryCandidates(base)[0])
}

func libraryCandidates(base string) []string {
	switch runtime.GOOS {
	case "windows":
		return []string{base + ".dll", "lib" + base + ".dll"}
	case "darwin":
		return []string{"lib" + base + ".dylib", base + ".dylib"}
	default:
		return []string{"lib" + base + ".so", base + ".so"}
	}
}

func fileExists(path string) bool {
	info, err := os.Stat(path)
	return err == nil && !info.IsDir()
}

func lastError(module int) string {
	msg := C.kylin_go_last_error(C.int(module))
	if msg == nil {
		return ""
	}
	return C.GoString(msg)
}

// ---------------------------------------------------------------- engines

// Cls classifies text direction (0 = upright, 1 = upside-down).
type Cls struct{ handle unsafe.Pointer }

// NewCls creates a direction-classification engine.
func (l *Library) NewCls(modelPath string) (*Cls, error) {
	cPath := C.CString(modelPath)
	defer C.free(unsafe.Pointer(cPath))
	handle := C.kylin_go_cls_create(cPath)
	if handle == nil {
		return nil, fmt.Errorf("kylin_cls_create failed: %s", lastError(0))
	}
	return &Cls{handle: handle}, nil
}

// Classify returns 0 (upright) or 1 (upside-down).
func (c *Cls) Classify(rgb []byte, width, height int) (int, error) {
	if err := checkImage(rgb, width, height); err != nil {
		return -1, err
	}
	rc := int(C.kylin_go_cls_classify(c.handle, bytesPtr(rgb),
		C.int(width), C.int(height)))
	runtime.KeepAlive(rgb)
	if rc < 0 {
		return -1, fmt.Errorf("kylin_cls_classify failed: %s", lastError(0))
	}
	return rc, nil
}

// Close releases the engine (safe to call twice).
func (c *Cls) Close() {
	if c != nil && c.handle != nil {
		C.kylin_go_cls_destroy(c.handle)
		c.handle = nil
	}
}

// Det detects text regions.
type Det struct{ handle unsafe.Pointer }

// NewDet creates a text-detection engine.
func (l *Library) NewDet(modelPath string) (*Det, error) {
	cPath := C.CString(modelPath)
	defer C.free(unsafe.Pointer(cPath))
	handle := C.kylin_go_det_create(cPath)
	if handle == nil {
		return nil, fmt.Errorf("kylin_det_create failed: %s", lastError(1))
	}
	return &Det{handle: handle}, nil
}

// Detect returns at most maxBoxes detected boxes.
func (d *Det) Detect(rgb []byte, width, height, maxBoxes int) ([]TextBox, error) {
	if err := checkImage(rgb, width, height); err != nil {
		return nil, err
	}
	if maxBoxes <= 0 {
		return nil, fmt.Errorf("kylinocr: maxBoxes must be > 0")
	}
	raw := make([]cTextBox, maxBoxes)
	var count C.int
	rc := int(C.kylin_go_det_detect(d.handle, bytesPtr(rgb),
		C.int(width), C.int(height), unsafe.Pointer(&raw[0]),
		C.int(maxBoxes), &count))
	runtime.KeepAlive(rgb)
	runtime.KeepAlive(raw)
	if rc != 0 {
		return nil, fmt.Errorf("kylin_det_detect failed: %s", lastError(1))
	}
	n := int(count)
	if n < 0 {
		n = 0
	}
	if n > maxBoxes {
		n = maxBoxes
	}
	boxes := make([]TextBox, n)
	for i := 0; i < n; i++ {
		boxes[i] = TextBox{X: raw[i].x, Y: raw[i].y, Score: raw[i].score}
	}
	return boxes, nil
}

// Close releases the engine (safe to call twice).
func (d *Det) Close() {
	if d != nil && d.handle != nil {
		C.kylin_go_det_destroy(d.handle)
		d.handle = nil
	}
}

// Rec recognises a single line of text.
type Rec struct{ handle unsafe.Pointer }

// NewRec creates a text-recognition engine.
func (l *Library) NewRec(modelPath, dictPath string) (*Rec, error) {
	cModel := C.CString(modelPath)
	cDict := C.CString(dictPath)
	defer C.free(unsafe.Pointer(cModel))
	defer C.free(unsafe.Pointer(cDict))
	handle := C.kylin_go_rec_create(cModel, cDict)
	if handle == nil {
		return nil, fmt.Errorf("kylin_rec_create failed: %s", lastError(2))
	}
	return &Rec{handle: handle}, nil
}

// Recognize recognises a line with the documented 1024-byte output window.
func (r *Rec) Recognize(rgb []byte, width, height int) (string, float32, error) {
	return r.RecognizeWithSize(rgb, width, height, 1024)
}

// RecognizeWithSize recognises a line into a caller-sized text window. The
// core caps the written UTF-8 text at outTextSize-1 bytes (C11).
func (r *Rec) RecognizeWithSize(rgb []byte, width, height, outTextSize int) (string, float32, error) {
	if err := checkImage(rgb, width, height); err != nil {
		return "", 0, err
	}
	if outTextSize < 1 {
		return "", 0, fmt.Errorf("kylinocr: outTextSize must be > 0")
	}
	buf := make([]byte, outTextSize)
	var confidence C.float
	rc := int(C.kylin_go_rec_recognize(r.handle, bytesPtr(rgb),
		C.int(width), C.int(height), (*C.char)(unsafe.Pointer(&buf[0])),
		C.int(outTextSize), &confidence))
	runtime.KeepAlive(rgb)
	runtime.KeepAlive(buf)
	if rc != 0 {
		return "", 0, fmt.Errorf("kylin_rec_recognize failed: %s", lastError(2))
	}
	n := bytes.IndexByte(buf, 0)
	if n < 0 {
		n = len(buf)
	}
	return string(buf[:n]), float32(confidence), nil
}

// Close releases the engine (safe to call twice).
func (r *Rec) Close() {
	if r != nil && r.handle != nil {
		C.kylin_go_rec_destroy(r.handle)
		r.handle = nil
	}
}

// Ocr is the combined det+rec pipeline.
type Ocr struct{ handle unsafe.Pointer }

// NewOcr creates a combined OCR engine.
func (l *Library) NewOcr(detModel, recModel, dictPath string) (*Ocr, error) {
	cDet := C.CString(detModel)
	cRec := C.CString(recModel)
	cDict := C.CString(dictPath)
	defer C.free(unsafe.Pointer(cDet))
	defer C.free(unsafe.Pointer(cRec))
	defer C.free(unsafe.Pointer(cDict))
	handle := C.kylin_go_ocr_create(cDet, cRec, cDict)
	if handle == nil {
		return nil, fmt.Errorf("kylin_ocr_create failed: %s", lastError(3))
	}
	return &Ocr{handle: handle}, nil
}

// Recognize returns at most maxResults OCR blocks.
func (o *Ocr) Recognize(rgb []byte, width, height, maxResults int) ([]Block, error) {
	if err := checkImage(rgb, width, height); err != nil {
		return nil, err
	}
	if maxResults <= 0 {
		return nil, fmt.Errorf("kylinocr: maxResults must be > 0")
	}
	raw := make([]cOcrResult, maxResults)
	var count C.int
	rc := int(C.kylin_go_ocr_recognize(o.handle, bytesPtr(rgb),
		C.int(width), C.int(height), unsafe.Pointer(&raw[0]),
		C.int(maxResults), &count))
	runtime.KeepAlive(rgb)
	runtime.KeepAlive(raw)
	if rc != 0 {
		return nil, fmt.Errorf("kylin_ocr_recognize failed: %s", lastError(3))
	}
	n := int(count)
	if n < 0 {
		n = 0
	}
	if n > maxResults {
		n = maxResults
	}
	blocks := make([]Block, n)
	for i := 0; i < n; i++ {
		length := raw[i].TextLen
		if length < 0 {
			length = 0
		}
		if length > 1023 {
			length = 1023
		}
		blocks[i] = Block{
			Box:        raw[i].Box,
			Text:       string(raw[i].Text[:length]),
			Confidence: raw[i].Confidence,
		}
	}
	return blocks, nil
}

// Close releases the engine (safe to call twice).
func (o *Ocr) Close() {
	if o != nil && o.handle != nil {
		C.kylin_go_ocr_destroy(o.handle)
		o.handle = nil
	}
}

// Rotate180 delegates 180° rotation to the core (C07: wrappers never
// reimplement rotation). Returns nil when the image shape is wrong OR when the
// core has not been loaded — the loader reports the latter as a non-zero code
// rather than dereferencing a NULL function pointer.
func Rotate180(rgb []byte, width, height int) []byte {
	if len(rgb) != width*height*3 {
		return nil
	}
	out := make([]byte, len(rgb))
	rc := C.kylin_go_rotate180(bytesPtr(rgb), C.int(width), C.int(height), bytesPtr(out))
	runtime.KeepAlive(rgb)
	runtime.KeepAlive(out)
	if rc != 0 {
		return nil
	}
	return out
}

// LastClsError / LastDetError / LastRecError / LastOcrError return the
// module's thread-local last error message.
func LastClsError() string { return lastError(0) }
func LastDetError() string { return lastError(1) }
func LastRecError() string { return lastError(2) }
func LastOcrError() string { return lastError(3) }

func checkImage(rgb []byte, width, height int) error {
	if width <= 0 || height <= 0 {
		return fmt.Errorf("kylinocr: invalid image size %dx%d", width, height)
	}
	if len(rgb) != width*height*3 {
		return fmt.Errorf("kylinocr: rgb buffer is %d bytes, expected %d",
			len(rgb), width*height*3)
	}
	return nil
}

func bytesPtr(b []byte) *C.uint8_t {
	if len(b) == 0 {
		return nil
	}
	return (*C.uint8_t)(unsafe.Pointer(&b[0]))
}
