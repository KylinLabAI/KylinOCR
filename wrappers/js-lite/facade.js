'use strict';

/**
 * JS-lite facade surface. The wasm32 core is still blocked, so this module
 * declares the same catalog/create/recognize/close shape without pretending a
 * browser runtime exists. No OCR logic is implemented in JavaScript.
 */
class WasmCoreUnavailable extends Error {
  constructor() {
    super('KylinOCR wasm32 core is blocked; facade runtime is unavailable');
  }
}

function createFacade() {
  throw new WasmCoreUnavailable();
}

module.exports = { createFacade, WasmCoreUnavailable };
