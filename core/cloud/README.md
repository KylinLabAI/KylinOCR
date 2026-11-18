# core/cloud — Cloud OCR Service

**Status:** Optional, additive core module. `core/cloud/` implements vendor
adapters for DeepSeek, GLM-OCR and Qwen and exports the `kylin_cloud_*` C ABI
from `libkylin_cloud`. Language wrappers bind this ABI only; they do not own
HTTP clients, prompts, vendor response parsing, limits, audit or trace. The
deferred self-hosted `/recognize` contract is still not implemented.

Rationale: cloud policy must be identical for every language. Keeping the
HTTPS transport and vendor mappings in core avoids divergent wrappers and
preserves the thin-wrapper architecture. The target is built only when a
CURL/TLS backend is available; offline-only consumers keep the four local
libraries and make no network calls.

## Purpose

Remote OCR service accessed via HTTP. Highest accuracy (server-grade models,
large context) but sends the original image to a third-party server —
privacy-sensitive. Only used when the user explicitly opts in and configures
an endpoint.

## Implemented providers

| Provider | API | Status |
|----------|-----|--------|
| DeepSeek vision | `POST /chat/completions`, model `deepseek-flash` | Implemented |
| GLM-OCR | `POST /api/paas/v4/layout_parsing`, model `glm-ocr` | Implemented |
| Qwen OCR | Regional OpenAI-compatible `POST /chat/completions` | Implemented |
| Kylin Cloud OCR | REST `/recognize` | Deferred |

## Architecture

```
consumer app / thin wrapper     ← profile JSON, image bytes, audit/trace sinks
        │  kylin_cloud_* C ABI
        ▼
core/cloud/                     ← all vendor logic and policy
├── include/kylin_cloud.h
├── src/kylin_cloud.cpp         ← profiles, limits, mapping, audit/trace
├── src/http_client.cpp         ← CURL/TLS transport
└── src/json.hpp
```

Wrappers call `kylin_cloud_*`; vendor adapters, HTTP transport, limits,
audit and trace are implemented here. No wrapper reimplements them.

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

## Why the adapter lives in core

Cloud OCR is network I/O bound, but the vendor contracts, limits, capability
declarations and privacy policy must be identical for every language. Keeping
them in `libkylin_cloud` prevents divergent wrappers; the C ABI is the only
surface each language needs to bind.

The self-hosted `/recognize` JSON shape below remains a deferred Kylin Cloud
profile. Direct vendor APIs are mapped by the implemented adapters and are not
assumed to use that shape.

## Privacy considerations

- **Default: disabled.** The SDK makes no cloud call unless the caller creates
  a cloud profile, supplies credentials and passes an allow-listed fixture.
- **Explicit opt-in required.** The app's Settings screen must surface a
  clear "Allow cloud OCR" toggle.
- **Medical images.** For medical records, prefer system or local-AI OCR.
  Cloud OCR should warn the user before uploading.
- **Audit log.** When cloud OCR is used, record the provider + timestamp
  in a local audit log so the user can review what was sent.
