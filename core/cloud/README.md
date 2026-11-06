# core/cloud — Cloud OCR Service

**Status:** Scoped decision (kylin-sdk-architecture refactor, 2026-09) — **option A**:
cloud is a **Dart-only provider** (`wrappers/dart/.../cloud_ocr_provider.dart`).
This `core/cloud/` directory remains a *contract placeholder* documenting the
unified HTTP request/response shape; no C/C++ implementation is planned.

Rationale: per the architecture, cloud OCR is network-I/O bound with negligible
CPU cost, so the HTTP client can live directly in each language wrapper
(Dart `http`, Java `OkHttp`, Swift `URLSession`) with no shared native core. The
Dart provider is the reference implementation; other languages may add their own
HTTP binding later (provider-agnostic against the contract below).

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
wrappers/{dart,java,swift}/  ← language bindings (HTTP client)
        │
        ▼
core/cloud/                   ← language-agnostic HTTP contract
├── api_spec.yaml             ← OpenAPI spec for /recognize endpoint
└── README.md

Vendor adapters (DeepSeek, GLM-OCR, …) first ship in the language wrapper
layer (Dart today). A shared `core/cloud/providers/` adapter layer
(e.g. Go programs) remains an open decision gate and is NOT implemented.
```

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
latency. Implementations can live directly in each language wrapper (Dart
`http`, Java `OkHttp`, Swift `URLSession`) with no shared core needed.

The only shared artifact is the `api_spec.yaml` (OpenAPI) so all wrappers
agree on the request/response contract.

## Privacy considerations

- **Default: disabled.** The OCR engine config (`OcrConfig`) defaults to
  `OcrEngineType.system` with no cloud fallback.
- **Explicit opt-in required.** The app's Settings screen must surface a
  clear "Allow cloud OCR" toggle.
- **Medical images.** For medical records, prefer system or local-AI OCR.
  Cloud OCR should warn the user before uploading.
- **Audit log.** When cloud OCR is used, record the provider + timestamp
  in a local audit log so the user can review what was sent.
