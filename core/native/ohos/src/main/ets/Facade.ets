// Thin ArkTS binding over the core generic OCR facade (TODO-021).
// Discovery, provider selection and OCR stay in the native core.
import facadeNative from 'libfacade_napi.so';

export interface Descriptor {
  id: string;
  type: string;
  available: boolean;
  skipReason: string;
}

export interface Block {
  text: string;
}

export class FacadeEngine {
  private handle: bigint;

  constructor(handle: bigint) {
    this.handle = handle;
  }

  recognize(rgb: Uint8Array, width: number, height: number, maxBlocks: number = 256): Block[] {
    return (facadeNative.facadeRecognize(this.handle, rgb, width, height, maxBlocks) as string[])
      .map((text: string) => ({ text }));
  }

  close(): void {
    facadeNative.facadeDestroy(this.handle);
  }
}

export class Facade {
  catalog(): Descriptor[] {
    return (facadeNative.facadeCatalog() as string[]).map((row: string) => {
      const parts: string[] = row.split('\u001f', 4);
      return {
        id: parts[0],
        type: parts[1],
        available: parts[2] === '1',
        skipReason: parts.length > 3 ? parts[3] : '',
      };
    });
  }

  find(id: string): Descriptor | undefined {
    return this.catalog().find((descriptor: Descriptor) => descriptor.id === id);
  }

  create(type: string, implementationId: string): FacadeEngine {
    const handle: bigint = facadeNative.facadeCreate(type, implementationId) as bigint;
    if (handle === 0n) {
      throw new Error(facadeNative.facadeLastError() as string);
    }
    return new FacadeEngine(handle);
  }
}
