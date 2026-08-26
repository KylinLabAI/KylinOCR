// index.d.ts — TypeScript declarations for the cls_napi NAPI module.
//
// ArkTS loads the native module via:
//   import nativeCls from 'libcls_napi.so'
// and calls the functions declared below.

import { image } from '@kit.ImageKit';

/**
 * Create a cls (direction classification) engine.
 * @param modelPath Absolute path to the ONNX cls model file.
 * @returns Engine handle as a number (pointer cast to int64). 0 on failure.
 */
export const createCls: (modelPath: string) => number;

/**
 * Classify text direction in a PixelMap.
 * @param handle Engine handle from createCls().
 * @param pixelMap Source image as an OHOS PixelMap (RGBA_8888).
 * @returns 0 = upright (0°), 1 = upside-down (180°), -1 = error.
 */
export const clsClassify: (handle: number, pixelMap: image.PixelMap) => number;

/**
 * Destroy a cls engine and free its resources.
 * @param handle Engine handle (safe to call with 0 / already-destroyed).
 */
export const destroyCls: (handle: number) => void;
