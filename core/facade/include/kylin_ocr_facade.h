/* kylin_ocr_facade.h — planned contract v1 of the generic OCR capability facade.
 *
 * Additive to the frozen low-level C ABI. This header is the machine-readable
 * form of docs/engineering/api.md ("Generic OCR capability facade").
 */
#ifndef KYLIN_OCR_FACADE_H
#define KYLIN_OCR_FACADE_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define KYLIN_OCR_FACADE_VERSION 1
#define KYLIN_OCR_PROVIDER_SPI_VERSION 1

#define KYLIN_OCR_ID_MAX 96
#define KYLIN_OCR_TYPE_MAX 16
#define KYLIN_OCR_NAME_MAX 96
#define KYLIN_OCR_REASON_MAX 256
#define KYLIN_OCR_VENDOR_MODEL_ID_MAX 64
#define KYLIN_OCR_LANGUAGE_MAX 128

#define KYLIN_OCR_PLATFORM_IOS      (1u << 0)
#define KYLIN_OCR_PLATFORM_MACOS    (1u << 1)
#define KYLIN_OCR_PLATFORM_ANDROID  (1u << 2)
#define KYLIN_OCR_PLATFORM_WINDOWS  (1u << 3)
#define KYLIN_OCR_PLATFORM_OHOS     (1u << 4)
#define KYLIN_OCR_PLATFORM_LINUX    (1u << 5)

#define KYLIN_OCR_ORIENT_90         (1u << 0)
#define KYLIN_OCR_ORIENT_180        (1u << 1)
#define KYLIN_OCR_ORIENT_270        (1u << 2)

/* TODO-037: both flags are ADVISORY ONLY since the channel-policy gating was
 * removed — the SDK supports all three channels (localAi / system / cloud) and
 * the end user configures which OCR to use at init. The constants and the
 * `flags` field stay for frozen-ABI (v1) struct compatibility; engines ignore
 * them. */
#define KYLIN_OCR_POLICY_ALLOW_CLOUD     (1u << 0)
#define KYLIN_OCR_POLICY_REQUIRE_OFFLINE (1u << 1)

#define KYLIN_OCR_FIELD_BBOX          (1u << 0)
#define KYLIN_OCR_FIELD_CONFIDENCE    (1u << 1)
#define KYLIN_OCR_FIELD_READING_ORDER (1u << 2)
#define KYLIN_OCR_SUMMARY_FIELD_USAGE (1u << 0)

typedef enum {
    KYLIN_OCR_OK = 0,
    KYLIN_OCR_ERR_INVALID_ARGUMENT = 1,
    KYLIN_OCR_ERR_NOT_FOUND = 2,
    KYLIN_OCR_ERR_UNAVAILABLE = 3,
    KYLIN_OCR_ERR_POLICY_DENIED = 4,
    KYLIN_OCR_ERR_UNSUPPORTED = 5,
    KYLIN_OCR_ERR_LIMIT_EXCEEDED = 6,
    KYLIN_OCR_ERR_BUFFER_TOO_SMALL = 7,
    KYLIN_OCR_ERR_AUTH = 8,
    KYLIN_OCR_ERR_NETWORK = 9,
    KYLIN_OCR_ERR_IO = 10,
    KYLIN_OCR_ERR_INTERNAL = 11
} KylinOcrError;

typedef struct {
    int has_bbox;
    int has_confidence;
    int has_reading_order;
    int supports_tables;
    int supports_pdf;
    int has_usage;
    int max_image_bytes;
    int max_image_side_px;
    uint32_t orientation_modes;
    int is_offline;
    char vendor_model_id[KYLIN_OCR_VENDOR_MODEL_ID_MAX];
    char language_coverage[KYLIN_OCR_LANGUAGE_MAX];
} KylinOcrCapabilities;

typedef struct {
    char id[KYLIN_OCR_ID_MAX];
    char type[KYLIN_OCR_TYPE_MAX];
    char display_name[KYLIN_OCR_NAME_MAX];
    uint32_t platforms;
    int available;
    char skip_reason[KYLIN_OCR_REASON_MAX];
    int payload_bytes;
    KylinOcrCapabilities capabilities;
} KylinOcrDescriptor;

typedef struct {
    uint32_t struct_size;
    uint32_t flags;
    int max_image_bytes;
    int max_image_side_px;
} KylinOcrPolicy;

typedef struct {
    uint32_t struct_size;
    const char* language_hint;
    int orientation_hint;
} KylinOcrRecognizeOptions;

typedef struct {
    uint32_t fields;
    float box[8];
    float confidence;
    int reading_order;
    int text_len;
    char text[1024];
} KylinOcrBlock;

typedef struct {
    uint32_t struct_size;
    uint32_t fields;
    int64_t usage_tokens;
} KylinOcrSummary;

typedef struct KylinOcrEngine KylinOcrEngine;

typedef struct {
    uint32_t struct_size;
    uint32_t spi_version;
    int (*create)(void* user_data, const KylinOcrPolicy* policy, void** out_state);
    int (*recognize)(void* state, const uint8_t* rgb_data, int width, int height,
                     const KylinOcrRecognizeOptions* options,
                     KylinOcrBlock* out_blocks, int max_blocks, int* out_count,
                     KylinOcrSummary* out_summary);
    void (*destroy)(void* state);
    const char* (*last_error)(void* state);
} KylinOcrProviderVtable;

int kylin_ocr_catalog_count(void);
int kylin_ocr_catalog_describe(int index, KylinOcrDescriptor* out_descriptor);
int kylin_ocr_catalog_find(const char* descriptor_id, KylinOcrDescriptor* out_descriptor);
int kylin_ocr_facade_version(void);

int kylin_ocr_engine_create(const char* type, const char* implementation_id,
                            const KylinOcrPolicy* policy,
                            KylinOcrEngine** out_engine);
int kylin_ocr_engine_recognize(KylinOcrEngine* engine,
                               const uint8_t* rgb_data, int width, int height,
                               const KylinOcrRecognizeOptions* options,
                               KylinOcrBlock* out_blocks, int max_blocks,
                               int* out_count, KylinOcrSummary* out_summary);
const KylinOcrCapabilities* kylin_ocr_engine_capabilities(
                               const KylinOcrEngine* engine);
void kylin_ocr_engine_destroy(KylinOcrEngine* engine);

int kylin_ocr_engine_last_error_code(void);
const char* kylin_ocr_engine_last_error_message(void);
void kylin_ocr_engine_reset_last_error(void);

int kylin_ocr_register_provider(const KylinOcrDescriptor* descriptor,
                                const KylinOcrProviderVtable* vtable,
                                void* user_data);

#ifdef __cplusplus
}
#endif

#endif
