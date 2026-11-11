# core/cloud — Cloud OCR Service

**Status:** Scoped decision (kylin-sdk-architecture refactor, 2026-09) — **option A**:
cloud OCR is an **application-level** concern. No wrapper ships a cloud provider
(TODO-013 removed the former Dart one). This `core/cloud/` directory remains a
*contract placeholder* documenting the unified HTTP request/response shape; no
C/C++ implementation is planned.

Rationale: per the architecture, cloud OCR is network-I/O bound with negligible
CPU cost, so the HTTP client belongs in the application, which already owns
credentials, user consent and its own HTTP stack. The contract below stays
provider-agnostic, so an app (or a separate product layer) can implement it in
any language.

## Purpose

Remote OCR service accessed via HTTP. Highest accuracy (server-grade models,
large context) but sends the original image to a third-party server —
privacy-sensitive. Only used when the user explicitly opts in and configures
an endpoint.

## Planned providers

| Provider | API | Strength | Status |
|----------|-----|----------|--------|
| Kylin Cloud OCR | REST `/recognize` | Self-hosted, medical-tuned | Planned |
| Azure Computer Vision | REST `/vision/v3.2/ocr` | Multi-language, mature | Planned |
| Google Cloud Vision | REST `/v1/images:annotate` | High accuracy | Planned |
| Tencent OCR | REST `/ocr/general` | Chinese-optimized | Planned |
| Baidu OCR | REST `/rest/2.0/ocr/v1/general_basic` | Chinese ID card / medical | Planned |

## Architecture

```
consumer app                 ← owns the HTTP client and vendor adapters
        │
        ▼
core/cloud/                   ← language-agnostic HTTP contract
├── api_spec.yaml             ← OpenAPI spec for /recognize endpoint
└── README.md
```

No wrapper ships a cloud client or a vendor adapter (DeepSeek, GLM-OCR, …);
the app implements the contract itself. A shared `core/cloud/providers/`
adapter layer remains an open decision gate and is NOT implemented.

## HTTP contract (canonical)

Kylin Cloud `/recognize` endpoints use the canonical shape below, so the
wrapper layer can stay provider-agnostic. Vendor APIs are mapped into it by
adapter profiles:

> This shape is canonical for **Kylin Cloud (`/recognize`) endpoints only**.
> Vendor APIs (DeepSeek, GLM-OCR, Azure, Google, Tencent, Baidu) have their own
> request/response schemas; they are mapped into this shape by adapter profiles
> (see `docs/engineering/module/cloud.md`), not assumed to conform.

```http
POST {endpoint}/recognize
Authorization: Bearer {api_key}
Content-Type: multipart/form-data

image=<binary file>
```

```json
{
  "blocks": [
    { "text": "...", "bbox": [x1, y1, x2, y2], "confidence": 0.95 }
  ],
  "latency_ms": 234,
  "provider": "azure"
}
```

## Why no C/C++ here

Cloud OCR is network I/O bound — the CPU cost is negligible compared to
latency. Implementations live directly in the consuming app (any HTTP stack)
with no shared core needed.

The only shared artifact is the `api_spec.yaml` (OpenAPI) so independent
implementations agree on the request/response contract.

## Privacy considerations

- **Default: disabled.** The SDK exposes no cloud call or cloud fallback; the
  app must make the request itself.
- **Explicit opt-in required.** The app's Settings screen must surface a
  clear "Allow cloud OCR" toggle.
- **Medical images.** For medical records, prefer system or local-AI OCR.
  Cloud OCR should warn the user before uploading.
- **Audit log.** When cloud OCR is used, record the provider + timestamp
  in a local audit log so the user can review what was sent.
