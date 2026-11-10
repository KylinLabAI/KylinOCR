// kylin_abi.h — the frozen KylinOCR C ABI contract (shared across modules).
//
// This header is the single source of the contract that all four public
// libraries (libkylin_cls, libkylin_det, libkylin_rec, libkylin_ocr) honour:
// the ABI version, its breaking-change rule, threading and handle semantics,
// NULL-handle behaviour, and the string/byte-length rules. The per-module
// headers declare their own entry points; the rules below apply to every one
// of them. The rendered reference is docs/engineering/api.md; the normative
// standard is kylin-sdk-architecture.md §2.2.
//
// Every library exports two contract functions per module
// (`kylin_<mod>_abi_version` and `kylin_<mod>_reset_last_error`) so a
// consumer can verify the core at runtime and bracket a call to test whether
// it failed, without a shared symbol surface across the four libraries.
#pragma once

/// The ABI major version, returned by every module's `kylin_<mod>_abi_version()`.
///
/// Breaking-change rule (kylin-sdk-architecture.md §2.2): removing an exported
/// function, changing its signature, changing a POD struct layout
/// (`KylinTextBox`, `KylinOcrResult`), or changing documented behaviour in a
/// way that breaks an existing correct caller is a BREAKING change and MUST
/// bump KYLIN_ABI_VERSION_MAJOR (plus the product version per
/// docs/engineering/binary-distribution.md and `engineering/api.md`).
/// Purely additive changes (a new exported function, a new documented
/// guarantee) do NOT bump the ABI major.
#define KYLIN_ABI_VERSION_MAJOR 1

/*
 * THE CONTRACT — applies to every exported function of the four libraries.
 *
 * Threading:
 *   * `kylin_<mod>_abi_version`, `kylin_<mod>_last_error_message` and
 *     `kylin_<mod>_reset_last_error` touch no shared mutable state and may be
 *     called from any thread at any time.
 *   * `*_create`, `*_destroy` and `kylin_image_rotate180` may run
 *     concurrently with each other and with the operate calls of any
 *     DIFFERENT handle; they share no mutable state.
 *   * Operate functions (`*_classify`, `*_detect`, `*_recognize`) on the SAME
 *     handle must be serialized by the caller: one thread at a time per
 *     handle. Independent handles are fully concurrent — this is exactly what
 *     the E2E case C10 pins.
 *   * Destroying a handle while another thread is operating it is undefined.
 *   * The last-error buffer is thread-local: a failure observed on one thread
 *     is never visible to another thread's `*_last_error_message()`.
 *
 * NULL handles and invalid arguments:
 *   * `*_destroy(NULL)` is a safe no-op.
 *   * `*_create` with a NULL path returns NULL and sets the last error.
 *   * An operate call with a NULL handle (or other invalid arguments — NULL
 *     buffers, non-positive dimensions) returns the module's error code
 *     (`-1`) and sets a non-empty `*_last_error_message()`; an `out_count`
 *     parameter is written as 0 when it is not NULL itself.
 *   * `kylin_image_rotate180` with invalid arguments is a documented silent
 *     no-op: it writes nothing rather than reporting an error.
 *
 * Strings and byte lengths:
 *   * Path inputs (`*_create`) are NUL-terminated UTF-8 `const char*`. This
 *     is the one documented deviation from the architecture's "UTF-8 +
 *     length" rule (paths only; changing it would be a breaking change).
 *   * Text outputs are UTF-8. `KylinOcrResult.text` is a fixed 1024-byte
 *     field whose authoritative byte length is `text_len` (capped at 1023);
 *     the trailing NUL is a convenience only and consumers MUST slice at
 *     `text_len`. `kylin_rec_recognize` writes at most `out_text_size - 1`
 *     bytes plus a NUL into the caller's buffer and leaves the rest of it
 *     untouched.
 *   * `*_last_error_message()` returns a NUL-terminated UTF-8 string that
 *     stays valid until the next core call in that module on the same thread.
 *
 * Error model:
 *   * No exception crosses the boundary. Operate functions return an `int`
 *     code (0 / 1 / -1 per module convention) and detailed text is retrieved
 *     via the module's `*_last_error_message()`. `*_reset_last_error()`
 *     clears that text so a caller can bracket a call and test whether it
 *     failed on this thread.
 */
