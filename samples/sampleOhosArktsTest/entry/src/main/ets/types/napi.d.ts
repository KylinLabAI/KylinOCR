// napi.d.ts — local typings for the four KylinOCR NAPI modules.
// Mirrors core/native/ohos/src/main/cpp/index.d.ts so the sample resolves
// `import ... from 'lib*_napi.so'` without an installed type package.

declare module 'libcls_napi.so' {
  import { image } from '@kit.ImageKit';

  export const createCls: (modelPath: string) => number;
  export const clsClassify: (
    handle: number,
    image: ArrayBuffer | Uint8Array | image.PixelMap,
    width?: number,
    height?: number
  ) => number;
  export const destroyCls: (handle: number) => void;
  export const lastError: () => string;
}

declare module 'libdet_napi.so' {
  import { image } from '@kit.ImageKit';

  export interface DetBox {
    x: number[];
    y: number[];
    score: number;
  }

  export const create: (modelPath: string) => number;
  export const detect: (
    handle: number,
    image: ArrayBuffer | Uint8Array | image.PixelMap,
    width: number,
    height: number,
    maxBoxes: number
  ) => DetBox[];
  export const destroy: (handle: number) => void;
  export const lastError: () => string;
}

declare module 'librec_napi.so' {
  import { image } from '@kit.ImageKit';

  export interface RecResult {
    text: string;
    confidence: number;
  }

  export const create: (modelPath: string, dictPath: string) => number;
  export const recognize: (
    handle: number,
    image: ArrayBuffer | Uint8Array | image.PixelMap,
    width: number,
    height: number,
    maxTextBytes?: number
  ) => RecResult;
  export const destroy: (handle: number) => void;
  export const lastError: () => string;
}

declare module 'libocr_napi.so' {
  import { image } from '@kit.ImageKit';

  export interface OcrBlock {
    box: number[];
    text: string;
    confidence: number;
  }

  export const create: (
    detModelPath: string,
    recModelPath: string,
    dictPath: string
  ) => number;
  export const recognize: (
    handle: number,
    image: ArrayBuffer | Uint8Array | image.PixelMap,
    width: number,
    height: number,
    maxResults: number
  ) => OcrBlock[];
  export const rotate180: (
    image: ArrayBuffer | Uint8Array | image.PixelMap,
    width: number,
    height: number
  ) => Uint8Array;
  export const destroy: (handle: number) => void;
  export const lastError: () => string;
}
