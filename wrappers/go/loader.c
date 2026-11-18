// loader.c — runtime loader shim for the KylinOCR Go binding.
//
// The binding never links the native core at build time. Like every other
// KylinOCR wrapper it resolves the four module libraries (cls / det / rec /
// ocr) from a caller-supplied directory at run time, so a consumer can ship
// the per-platform core assets independently of this source package.
//
// cgo is used ONLY for that loader: Go has no cross-platform dlopen. The C
// shim below hides the platform difference (LoadLibraryA / dlopen) and exposes
// the 17 public C-ABI entry points as plain functions.

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#if defined(_WIN32)
#include <windows.h>
typedef HMODULE kylin_lib;
static kylin_lib kylin_open(const char *path) { return LoadLibraryA(path); }
static void *kylin_sym(kylin_lib lib, const char *name) {
    return (void *)GetProcAddress(lib, name);
}
#else
#include <dlfcn.h>
typedef void *kylin_lib;
static kylin_lib kylin_open(const char *path) {
    return dlopen(path, RTLD_NOW | RTLD_LOCAL);
}
static void *kylin_sym(kylin_lib lib, const char *name) { return dlsym(lib, name); }
#endif

/* Resolved entry points. One process hosts one binding instance, which matches
 * the C ABI's own per-module global state (last-error is thread-local). */
static kylin_lib g_cls_lib = NULL;
static kylin_lib g_det_lib = NULL;
static kylin_lib g_rec_lib = NULL;
static kylin_lib g_ocr_lib = NULL;

static void *g_cls_create = NULL;
static void *g_cls_classify = NULL;
static void *g_cls_destroy = NULL;
static void *g_cls_error = NULL;

static void *g_det_create = NULL;
static void *g_det_detect = NULL;
static void *g_det_destroy = NULL;
static void *g_det_error = NULL;

static void *g_rec_create = NULL;
static void *g_rec_recognize = NULL;
static void *g_rec_destroy = NULL;
static void *g_rec_error = NULL;

static void *g_ocr_create = NULL;
static void *g_ocr_recognize = NULL;
static void *g_ocr_destroy = NULL;
static void *g_ocr_rotate = NULL;
static void *g_ocr_error = NULL;

static int kylin_bind_one(kylin_lib lib, const char *name, void **slot) {
    *slot = kylin_sym(lib, name);
    return *slot ? 0 : 1;
}

/* Resolve every entry point from the four library paths.
 * Returns the number of missing symbols (0 == the binding is usable). */
int kylin_go_bind(const char *cls_path, const char *det_path,
                  const char *rec_path, const char *ocr_path) {
    int missing = 0;
    g_cls_lib = kylin_open(cls_path);
    g_det_lib = kylin_open(det_path);
    g_rec_lib = kylin_open(rec_path);
    g_ocr_lib = kylin_open(ocr_path);

    if (!g_cls_lib) {
        missing += 4;
    } else {
        missing += kylin_bind_one(g_cls_lib, "kylin_cls_create", &g_cls_create);
        missing += kylin_bind_one(g_cls_lib, "kylin_cls_classify", &g_cls_classify);
        missing += kylin_bind_one(g_cls_lib, "kylin_cls_destroy", &g_cls_destroy);
        missing += kylin_bind_one(g_cls_lib, "kylin_cls_last_error_message", &g_cls_error);
    }
    if (!g_det_lib) {
        missing += 4;
    } else {
        missing += kylin_bind_one(g_det_lib, "kylin_det_create", &g_det_create);
        missing += kylin_bind_one(g_det_lib, "kylin_det_detect", &g_det_detect);
        missing += kylin_bind_one(g_det_lib, "kylin_det_destroy", &g_det_destroy);
        missing += kylin_bind_one(g_det_lib, "kylin_det_last_error_message", &g_det_error);
    }
    if (!g_rec_lib) {
        missing += 4;
    } else {
        missing += kylin_bind_one(g_rec_lib, "kylin_rec_create", &g_rec_create);
        missing += kylin_bind_one(g_rec_lib, "kylin_rec_recognize", &g_rec_recognize);
        missing += kylin_bind_one(g_rec_lib, "kylin_rec_destroy", &g_rec_destroy);
        missing += kylin_bind_one(g_rec_lib, "kylin_rec_last_error_message", &g_rec_error);
    }
    if (!g_ocr_lib) {
        missing += 5;
    } else {
        missing += kylin_bind_one(g_ocr_lib, "kylin_ocr_create", &g_ocr_create);
        missing += kylin_bind_one(g_ocr_lib, "kylin_ocr_recognize", &g_ocr_recognize);
        missing += kylin_bind_one(g_ocr_lib, "kylin_ocr_destroy", &g_ocr_destroy);
        missing += kylin_bind_one(g_ocr_lib, "kylin_image_rotate180", &g_ocr_rotate);
        missing += kylin_bind_one(g_ocr_lib, "kylin_ocr_last_error_message", &g_ocr_error);
    }
    return missing;
}

/* Report how many of the four libraries loaded and how many of the 17 symbols
 * resolve, without disturbing the binding. Used by the E2E C01 case so the
 * sample measures the ABI instead of trusting the loader. */
void kylin_go_probe(const char *cls_path, const char *det_path,
                    const char *rec_path, const char *ocr_path,
                    int *libraries, int *symbols) {
    static const char *cls_names[] = {
        "kylin_cls_create", "kylin_cls_classify", "kylin_cls_destroy",
        "kylin_cls_last_error_message"};
    static const char *det_names[] = {
        "kylin_det_create", "kylin_det_detect", "kylin_det_destroy",
        "kylin_det_last_error_message"};
    static const char *rec_names[] = {
        "kylin_rec_create", "kylin_rec_recognize", "kylin_rec_destroy",
        "kylin_rec_last_error_message"};
    static const char *ocr_names[] = {
        "kylin_ocr_create", "kylin_ocr_recognize", "kylin_ocr_destroy",
        "kylin_image_rotate180", "kylin_ocr_last_error_message"};
    const char *paths[4] = {cls_path, det_path, rec_path, ocr_path};
    const char **groups[4] = {cls_names, det_names, rec_names, ocr_names};
    const int counts[4] = {4, 4, 4, 5};
    int found_libs = 0;
    int found_syms = 0;
    int i;
    for (i = 0; i < 4; ++i) {
        kylin_lib lib = kylin_open(paths[i]);
        if (!lib) {
            continue;
        }
        found_libs += 1;
        for (int j = 0; j < counts[i]; ++j) {
            if (kylin_sym(lib, groups[i][j])) {
                found_syms += 1;
            }
        }
    }
    if (libraries) {
        *libraries = found_libs;
    }
    if (symbols) {
        *symbols = found_syms;
    }
}

/* ---------------------------------------------------------------- calls */

void *kylin_go_cls_create(const char *model_path) {
    return ((void *(*)(const char *))g_cls_create)(model_path);
}

int kylin_go_cls_classify(void *handle, const uint8_t *rgb, int width, int height) {
    return ((int (*)(void *, const uint8_t *, int, int))g_cls_classify)(
        handle, rgb, width, height);
}

void kylin_go_cls_destroy(void *handle) {
    ((void (*)(void *))g_cls_destroy)(handle);
}

void *kylin_go_det_create(const char *model_path) {
    return ((void *(*)(const char *))g_det_create)(model_path);
}

int kylin_go_det_detect(void *handle, const uint8_t *rgb, int width, int height,
                        void *out_boxes, int max_boxes, int *out_count) {
    return ((int (*)(void *, const uint8_t *, int, int, void *, int, int *))g_det_detect)(
        handle, rgb, width, height, out_boxes, max_boxes, out_count);
}

void kylin_go_det_destroy(void *handle) {
    ((void (*)(void *))g_det_destroy)(handle);
}

void *kylin_go_rec_create(const char *model_path, const char *dict_path) {
    return ((void *(*)(const char *, const char *))g_rec_create)(model_path, dict_path);
}

int kylin_go_rec_recognize(void *handle, const uint8_t *rgb, int width, int height,
                           char *out_text, int out_text_size, float *out_confidence) {
    return ((int (*)(void *, const uint8_t *, int, int, char *, int, float *))g_rec_recognize)(
        handle, rgb, width, height, out_text, out_text_size, out_confidence);
}

void kylin_go_rec_destroy(void *handle) {
    ((void (*)(void *))g_rec_destroy)(handle);
}

void *kylin_go_ocr_create(const char *det_path, const char *rec_path,
                          const char *dict_path) {
    return ((void *(*)(const char *, const char *, const char *))g_ocr_create)(
        det_path, rec_path, dict_path);
}

int kylin_go_ocr_recognize(void *handle, const uint8_t *rgb, int width, int height,
                           void *out_results, int max_results, int *out_count) {
    return ((int (*)(void *, const uint8_t *, int, int, void *, int, int *))g_ocr_recognize)(
        handle, rgb, width, height, out_results, max_results, out_count);
}

void kylin_go_ocr_destroy(void *handle) {
    ((void (*)(void *))g_ocr_destroy)(handle);
}

int kylin_go_rotate180(const uint8_t *src, int width, int height, uint8_t *dst) {
    /* A caller that never called kylin_go_bind (or whose Load failed) has
       g_ocr_rotate == NULL; calling it would be a hard crash, so surface the
       state as an error code instead. */
    if (g_ocr_rotate == NULL) {
        return -8 /* KYLIN_ERR_NOT_LOADED, mirrored in dll_other.go */;
    }
    ((void (*)(const uint8_t *, int, int, uint8_t *))g_ocr_rotate)(src, width, height, dst);
    return 0;
}

/* module: 0 = cls, 1 = det, 2 = rec, 3 = ocr */
const char *kylin_go_last_error(int module) {
    switch (module) {
    case 0:
        return g_cls_error ? ((const char *(*)(void))g_cls_error)() : "";
    case 1:
        return g_det_error ? ((const char *(*)(void))g_det_error)() : "";
    case 2:
        return g_rec_error ? ((const char *(*)(void))g_rec_error)() : "";
    case 3:
        return g_ocr_error ? ((const char *(*)(void))g_ocr_error)() : "";
    default:
        return "";
    }
}

/* --- generic OCR facade (TODO-021) --------------------------------------- */
static kylin_lib g_facade_lib = NULL;
static void *g_facade_count = NULL;
static void *g_facade_describe = NULL;
static void *g_facade_create = NULL;
static void *g_facade_recognize = NULL;
static void *g_facade_destroy = NULL;
static void *g_facade_error = NULL;

int kylin_go_facade_bind(const char *path) {
    int missing = 0;
    g_facade_lib = kylin_open(path);
    if (!g_facade_lib) return 7;
    missing += kylin_bind_one(g_facade_lib, "kylin_ocr_catalog_count", &g_facade_count);
    missing += kylin_bind_one(g_facade_lib, "kylin_ocr_catalog_describe", &g_facade_describe);
    missing += kylin_bind_one(g_facade_lib, "kylin_ocr_engine_create", &g_facade_create);
    missing += kylin_bind_one(g_facade_lib, "kylin_ocr_engine_recognize", &g_facade_recognize);
    missing += kylin_bind_one(g_facade_lib, "kylin_ocr_engine_destroy", &g_facade_destroy);
    missing += kylin_bind_one(g_facade_lib, "kylin_ocr_engine_last_error_message", &g_facade_error);
    return missing;
}

int kylin_go_facade_count(void) {
    return g_facade_count ? ((int (*)(void))g_facade_count)() : 0;
}

int kylin_go_facade_describe(int index, char *out, int capacity) {
    if (!g_facade_describe) return 1;
    unsigned char buffer[1024];
    memset(buffer, 0, sizeof(buffer));
    int rc = ((int (*)(int, void *))g_facade_describe)(index, buffer);
    if (rc != 0) return rc;
    const char *id = (const char *)buffer;
    const char *type = (const char *)buffer + 96;
    const char *reason = (const char *)buffer + 96 + 16 + 96 + 4 + 4;
    snprintf(out, (size_t)capacity, "%s\x1f%s\x1f%s", id, type, reason);
    return 0;
}

void *kylin_go_facade_create(const char *type, const char *id) {
    if (!g_facade_create) return NULL;
    unsigned char policy[64];
    memset(policy, 0, sizeof(policy));
    *(uint32_t *)policy = (uint32_t)sizeof(policy);
    void *engine = NULL;
    int rc = ((int (*)(const char *, const char *, void *, void **))g_facade_create)(
        type, id, policy, &engine);
    return rc == 0 ? engine : NULL;
}

int kylin_go_facade_recognize(void *engine, const uint8_t *rgb, int width, int height,
                              char **out_texts, int max_blocks) {
    if (!g_facade_recognize) return 1;
    unsigned char *blocks = calloc((size_t)max_blocks, 1048);
    int count = 0;
    int rc = ((int (*)(void *, const uint8_t *, int, int, void *, void *, int, int *, void *))
                  g_facade_recognize)(engine, rgb, width, height, NULL, blocks,
                                      max_blocks, &count, NULL);
    if (rc == 0) {
        for (int i = 0; i < count; ++i) {
            unsigned char *block = blocks + (size_t)i * 1048;
            int text_len = *(int *)(block + 4 + 32 + 4 + 4);
            if (text_len > 1023) text_len = 1023;
            char *text = calloc((size_t)text_len + 1, 1);
            memcpy(text, block + 4 + 32 + 4 + 4 + 4, (size_t)text_len);
            out_texts[i] = text;
        }
    }
    free(blocks);
    return rc == 0 ? count : -rc;
}

void kylin_go_facade_destroy(void *engine) {
    if (g_facade_destroy) ((void (*)(void *))g_facade_destroy)(engine);
}

const char *kylin_go_facade_last_error(void) {
    return g_facade_error ? ((const char *(*)(void))g_facade_error)() : "";
}
