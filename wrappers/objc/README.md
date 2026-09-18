# wrappers/objc — DEPRECATED / REMOVED

This directory is intentionally **empty and deprecated**. The SSoT 9-language
binding set (`kylin-sdk-architecture.md`) uses **Swift** for Apple platforms, not
Objective-C. The real Apple binding lives at `../swift` (a SwiftPM package using
`dlopen` FFI over the staged native library).

Do not add ObjC code here. If you need an Apple binding, extend `../swift`.
This directory will be deleted once the safe-delete policy allows it.
