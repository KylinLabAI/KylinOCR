import { describe, it } from '@ohos/hypium';
import { abilityDelegatorRegistry } from '@kit.TestKit';
import { textRecognition } from '@kit.CoreVisionKit';
import { image } from '@kit.ImageKit';
import { fileIo } from '@kit.CoreFileKit';

interface DriverCase {
  case: string;
  status: string;
  blocks: number;
  latency_ms: number;
}

function findImage(inputDir: string, name: string): string {
  for (const suffix of ['.jpg', '.jpeg', '.png']) {
    const candidate = `${inputDir}/${name}${suffix}`;
    try {
      if (fileIo.accessSync(candidate)) {
        return candidate;
      }
    } catch (error) {
      const detail: string = (error as Error).message;
      if (detail.length === 0) {
        continue;
      }
    }
  }
  return '';
}

async function recognize(path: string): Promise<DriverCase> {
  const started = Date.now();
  let file: fileIo.File | null = null;
  let imageSource: image.ImageSource | null = null;
  let pixelMap: image.PixelMap | null = null;
  try {
    file = fileIo.openSync(path, fileIo.OpenMode.READ_ONLY);
    imageSource = image.createImageSource(file.fd);
    const imageInfo = await imageSource.getImageInfo();
    const longestSide = Math.max(imageInfo.size.width, imageInfo.size.height);
    const scale = Math.min(1, 1024 / longestSide);
    const desiredSize: image.Size = {
      width: Math.max(1, Math.round(imageInfo.size.width * scale)),
      height: Math.max(1, Math.round(imageInfo.size.height * scale))
    };
    pixelMap = await imageSource.createPixelMap({ desiredSize: desiredSize });
    const visionInfo: textRecognition.VisionInfo = { pixelMap: pixelMap };
    const textInfo = await textRecognition.recognizeText(visionInfo);
    const texts: string[] = [];
    if (textInfo && textInfo.blocks) {
      for (const block of textInfo.blocks) {
        for (const line of block.lines) {
          texts.push(line.value);
        }
      }
    }
    return {
      case: '',
      status: texts.length > 0 ? 'PASS' : 'FAIL',
      blocks: texts.length,
      latency_ms: Date.now() - started
    };
  } catch (error) {
    return {
      case: '',
      status: 'FAIL',
      blocks: 0,
      latency_ms: Date.now() - started
    };
  } finally {
    if (pixelMap !== null) {
      try { pixelMap.release(); } catch (error) { const detail: string = (error as Error).message; }
    }
    if (imageSource !== null) {
      try { imageSource.release(); } catch (error) { const detail: string = (error as Error).message; }
    }
    if (file !== null) {
      try { fileIo.closeSync(file); } catch (error) { const detail: string = (error as Error).message; }
    }
  }
}

async function runPerformanceCases(): Promise<void> {
  const args = abilityDelegatorRegistry.getArguments();
  const params = args.parameters as Record<string, string>;
  const cases = String(params['-s cases'] ?? '')
    .split(',')
    .map((name) => name.trim())
    .filter((name) => name.length > 0);
  const inputDir = String(params['-s input'] ?? '');
  const results: DriverCase[] = [];
  await textRecognition.init();

  for (const name of cases) {
    const path = findImage(inputDir, name);
    if (path.length === 0) {
      results.push({ case: name, status: 'FAIL', blocks: 0, latency_ms: 0 });
      continue;
    }
    const result = await recognize(path);
    result.case = name;
    results.push(result);
  }

  // Hypium does not forward console.log to `aa test` stdout, but it does print
  // the thrown message in OHOS_REPORT_STATUS: stream=... . The harness parses
  // that JSON object from the stream.
  throw new Error(`KYLIN_DRIVER_JSON=${JSON.stringify({ cases: results })}`);
}

export default function testsuite(): void {
  describe('KylinOcrDriverSuite', () => {
    it('ohos_core_vision_performance', 0, async () => {
      await runPerformanceCases();
    });
  });
}
