// kylin_cloud.h — additive optional cloud OCR C ABI.
//
// This module is deliberately separate from the frozen local OCR ABI
// (kylin_cls_* / kylin_det_* / kylin_rec_* / kylin_ocr_*). Adding it does not
// change KYLIN_ABI_VERSION_MAJOR or any existing POD layout. Language wrappers
// MUST bind these functions directly and MUST NOT reimplement vendor requests,
// response parsing, limits, audit or trace.
#pragma once

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/// One canonical cloud text block.
///
/// Vendors that do not publish geometry/confidence keep the sentinel values
/// bbox=[0,0,0,0] and confidence=0.0 and set the matching flag to 0. Consumers
/// MUST check the flags before using those fields.
typedef struct {
    float bbox[4];
    float confidence;
    int has_bbox;
    int has_confidence;
    int text_len;       // UTF-8 byte length of `text`, authoritative, <= 1023
    char text[1024];    // NUL is a convenience only; slice at `text_len`
} KylinCloudBlock;

/// Normalised token usage. A vendor that omits a field reports -1.
typedef struct {
    long long prompt_tokens;
    long long completion_tokens;
    long long total_tokens;
} KylinCloudUsage;

/// Local audit entry emitted BEFORE an image leaves the device.
typedef struct {
    const char* provider;     // vendor id
    const char* timestamp;    // UTC ISO-8601
    const char* source_path;  // caller-supplied source path
    const char* trace_id;     // 32 hex chars
} KylinCloudAuditEntry;

typedef void (*KylinCloudAuditSink)(const KylinCloudAuditEntry* entry,
                                    void* user_data);

/// Structured trace checkpoint. String pointers are valid only for the
/// duration of the callback; sinks must copy them. No secret or image bytes
/// are ever passed to a sink.
typedef struct {
    const char* step;
    const char* action;
    const char* result;
    const char* trace_id;
    const char* url;        // endpoint only, never credentials
    const char* error_type; // NULL on success
    int duration_ms;
    int status_code;        // -1 when not applicable
} KylinCloudTraceEntry;

typedef void (*KylinCloudTraceSink)(const KylinCloudTraceEntry* entry,
                                    void* user_data);

typedef struct KylinCloud KylinCloud;

/// Creates a cloud profile from UTF-8 JSON of length `profile_json_len`.
///
/// Accepted fields (all non-secret): vendor, endpoint, model, authScheme,
/// credentialEnvVar, minPixels, maxPixels, allowList and allowLoopbackHttp
/// (explicit loopback-only recorded fixtures). Credentials are read
/// from the process environment at recognize time and are never stored here.
/// `allowList` must contain at least one path; symlinked entries are rejected.
/// Returns NULL and sets the last error on any invalid field.
KylinCloud* kylin_cloud_create(const char* profile_json, int profile_json_len);

/// Installs the mandatory local audit sink. Returns 0 on success, -1 if the
/// handle or callback is NULL. Must be set before `kylin_cloud_recognize`.
int kylin_cloud_set_audit_sink(KylinCloud* handle,
                               KylinCloudAuditSink sink, void* user_data);

/// Installs an optional trace sink. Returns 0 on success, -1 on NULL handle.
int kylin_cloud_set_trace_sink(KylinCloud* handle,
                               KylinCloudTraceSink sink, void* user_data);

/// Recognises one image through the configured vendor.
///
/// `source_path` must match the profile allow-list after canonicalisation.
/// Credentials are resolved from `credentialEnvVar` at call time. `out_usage`
/// may be NULL. `out_count` is written as 0 on failure when non-NULL.
/// Returns 0 on success, -1 on error; details are in the thread-local error.
int kylin_cloud_recognize(KylinCloud* handle,
                          const uint8_t* image_bytes, int image_len,
                          const char* mime, int mime_len,
                          const char* source_path, int source_path_len,
                          int pdf_page_count,
                          KylinCloudBlock* out_blocks, int max_blocks,
                          int* out_count, KylinCloudUsage* out_usage);

/// Destroys a profile handle. NULL is a safe no-op.
void kylin_cloud_destroy(KylinCloud* handle);

/// Thread-local UTF-8 error message for the last failed call, valid until the
/// next cloud call on this thread or an explicit reset.
const char* kylin_cloud_last_error_message(void);

/// Frozen ABI major shared with the local modules (currently 1).
int kylin_cloud_abi_version(void);

/// Clears the thread-local error buffer.
void kylin_cloud_reset_last_error(void);

#ifdef __cplusplus
}
#endif
