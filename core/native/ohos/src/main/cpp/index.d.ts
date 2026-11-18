// index.d.ts — TypeScript declarations for the four HarmonyOS NEXT NAPI
// modules built from this directory:
//
//   import nativeCls from 'libcls_napi.so'
//   import nativeDet from 'libdet_napi.so'
//   import nativeRec from 'librec_napi.so'
//   import nativeOcr from 'libocr_napi.so'
//
// Image arguments accept either a raw RGB HWC uint8 buffer (ArrayBuffer /
// Uint8Array, requires width + height) or an OHOS PixelMap (width/height are
// then ignored). Rotation is core compute: callers use `nativeOcr.rotate180`.

declare module 'libfacade_napi.so' {
  export const facadeCatalog: () => string[];
  export const facadeCreate: (type: string, implementationId: string) => bigint;
  export const facadeRecognize: (
    handle: bigint,
    rgb: Uint8Array,
    width: number,
    height: number,
    maxBlocks: number,
  ) => string[];
  export const facadeDestroy: (handle: bigint) => void;
  export const facadeLastError: () => string;
}

declare module 'libcls_napi.so' {
  import { image } from '@kit.ImageKit';

  /**
   * Create a cls (direction classification) engine.
   * @param modelPath Absolute path to the ONNX cls model file.
   * @returns Engine handle as a number (pointer cast to int64). 0 on failure.
   */
  export const createCls: (modelPath: string) => number;

  /**
   * Classify text direction.
   * @returns 0 = upright (0°), 1 = upside-down (180°), -1 = error.
   */
  export const clsClassify: (
    handle: number,
    image: ArrayBuffer | Uint8Array | image.PixelMap,
    width?: number,
    height?: number
  ) => number;

  /** Destroy a cls engine and free its resources. */
  export const destroyCls: (handle: number) => void;

  /** Last error message for this module (thread-local); "" when none. */
  export const lastError: () => string;
}

declare module 'libdet_napi.so' {
  import { image } from '@kit.ImageKit';

  export interface DetBox {
    /** x coordinates of the 4 corners (clockwise from top-left). */
    x: number[];
    /** y coordinates of the 4 corners (clockwise from top-left). */
    y: number[];
    /** Detection confidence (0.0–1.0). */
    score: number;
  }

  /**
   * Create a det (text detection) engine.
   * @returns Engine handle as a number. 0 on failure.
   */
  export const create: (modelPath: string) => number;

  /**
   * Detect text regions.
   * @param maxBoxes Caller cap on returned boxes (defaults to 1 when <= 0).
   */
  export const detect: (
    handle: number,
    image: ArrayBuffer | Uint8Array | image.PixelMap,
    width: number,
    height: number,
    maxBoxes: number
  ) => DetBox[];

  /** Destroy a det engine and free its resources. */
  export const destroy: (handle: number) => void;

  /** Last error message for this module (thread-local); "" when none. */
  export const lastError: () => string;
}

declare module 'librec_napi.so' {
  import { image } from '@kit.ImageKit';

  export interface RecResult {
    /** Recognized UTF-8 text ("" on failure). */
    text: string;
    /** Average recognition confidence (0.0–1.0). */
    confidence: number;
  }

  /**
   * Create a rec (text recognition) engine.
   * @param modelPath Absolute path to the ONNX rec model file.
   * @param dictPath Absolute path to the dictionary file (ppocr_keys_v1.txt).
   * @returns Engine handle as a number. 0 on failure.
   */
  export const create: (modelPath: string, dictPath: string) => number;

  /**
   * Recognize text in a single-line image region.
   * @param maxTextBytes Caller buffer size (default 1024, capped at 65536).
   */
  export const recognize: (
    handle: number,
    image: ArrayBuffer | Uint8Array | image.PixelMap,
    width: number,
    height: number,
    maxTextBytes?: number
  ) => RecResult;

  /** Destroy a rec engine and free its resources. */
  export const destroy: (handle: number) => void;

  /** Last error message for this module (thread-local); "" when none. */
  export const lastError: () => string;
}

declare module 'libocr_napi.so' {
  import { image } from '@kit.ImageKit';

  export interface OcrBlock {
    /** 4 corner points flattened as x0,y0,x1,y1,x2,y2,x3,y3. */
    box: number[];
    /** Recognized UTF-8 text. */
    text: string;
    /** Recognition confidence (0.0–1.0). */
    confidence: number;
  }

  /**
   * Create a combined det + rec engine.
   * @returns Engine handle as a number. 0 on failure.
   */
  export const create: (
    detModelPath: string,
    recModelPath: string,
    dictPath: string
  ) => number;

  /**
   * Run the full det + rec pipeline.
   * @param maxResults Caller cap on returned blocks (defaults to 1 when <= 0).
   */
  export const recognize: (
    handle: number,
    image: ArrayBuffer | Uint8Array | image.PixelMap,
    width: number,
    height: number,
    maxResults: number
  ) => OcrBlock[];

  /**
   * Rotate an RGB HWC image 180° in the core.
   * Returns a Uint8Array of the same byte length, or an empty one on failure.
   */
  export const rotate180: (
    image: ArrayBuffer | Uint8Array | image.PixelMap,
    width: number,
    height: number
  ) => Uint8Array;

  /** Destroy a combined engine and free its resources. */
  export const destroy: (handle: number) => void;

  /** Last error message for this module (thread-local); "" when none. */
  export const lastError: () => string;
}
