'use strict';

// C10 worker: one real OS thread per worker, each with its own engine handles.
//
// The core is documented as safe to use concurrently, so the concurrency case
// has to exercise actual threads. worker_threads is the Node way to get them;
// all workers load the same on-disk libraries and compare against the result
// the main thread captured single-threaded.

const fs = require('fs');
const { parentPort, workerData } = require('worker_threads');

const kylin = require('../../wrappers/node');
const { aggregate, aggregateDetail } = require('./metrics');

function run() {
  const library = kylin.loadLibrary(workerData.libDir);
  const ocr = library.openOcr(
    workerData.models.det,
    workerData.models.rec,
    workerData.models.dict
  );
  try {
    const label = fs.existsSync(workerData.labelPath)
      ? fs.readFileSync(workerData.labelPath, 'utf8')
      : null;
    const rgb = Buffer.from(workerData.rgb);
    const samples = [];
    for (let index = 0; index < workerData.iterations; index += 1) {
      const blocks = ocr.recognize(rgb, workerData.width, workerData.height, 256);
      samples.push(aggregateDetail(aggregate(blocks, label)));
    }
    return samples;
  } finally {
    ocr.close();
  }
}

try {
  parentPort.postMessage({ ok: true, samples: run() });
} catch (error) {
  parentPort.postMessage({ ok: false, error: String((error && error.message) || error) });
}
