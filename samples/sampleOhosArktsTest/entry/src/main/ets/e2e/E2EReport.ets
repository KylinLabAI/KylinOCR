// E2EReport.ets — ArkTS E2E report writer (kylinocr-e2e/v1).
//
// The report shape is the cross-language contract (test/e2e): schema, lang,
// sample, artifact, platform, cases, summary. It is written with
// @ohos.file.fs to <filesDir>/kylinocr-e2e/arkts.json.

import { common } from '@kit.AbilityKit';
import { fileIo as fs } from '@kit.CoreFileKit';
import { cryptoFramework } from '@kit.CryptoArchitectureKit';

export interface E2ECaseResult {
  id: string;
  name: string;
  status: string;  // "pass" | "fail" | "na"
  detail: Object;
  error: string;
}

export interface E2ESummary {
  total: number;
  passed: number;
  failed: number;
  skipped: number;
}

export interface E2EArtifact {
  core: string;
  sha256: string;
}

export interface E2EReportDocument {
  schema: string;
  lang: string;
  sample: string;
  artifact: E2EArtifact;
  platform: string;
  cases: E2ECaseResult[];
  summary: E2ESummary;
}

export class E2EReport {
  static readonly SCHEMA: string = 'kylinocr-e2e/v1';
  static readonly LANG: string = 'arkts';
  static readonly SAMPLE: string = 'sampleOhosArktsTest';
  static readonly PLATFORM: string = 'ohos-arm64';
  static readonly CORE_LIB: string = 'libkylin_ocr.so';
  static readonly REPORT_DIR: string = 'kylinocr-e2e';
  static readonly REPORT_FILE: string = 'arkts.json';

  /// Build the report document, write it into the app sandbox and return it.
  static async write(context: common.Context,
                     cases: E2ECaseResult[]): Promise<E2EReportDocument> {
    let passed: number = 0;
    let failed: number = 0;
    let skipped: number = 0;
    for (const item of cases) {
      if (item.status === 'pass') {
        passed++;
      } else if (item.status === 'fail') {
        failed++;
      } else {
        skipped++;
      }
    }
    const artifact: E2EArtifact = {
      core: E2EReport.CORE_LIB,
      sha256: await E2EReport.coreSha256(context)
    };
    const document: E2EReportDocument = {
      schema: E2EReport.SCHEMA,
      lang: E2EReport.LANG,
      sample: E2EReport.SAMPLE,
      artifact: artifact,
      platform: E2EReport.PLATFORM,
      cases: cases,
      summary: {
        total: cases.length,
        passed: passed,
        failed: failed,
        skipped: skipped
      }
    };

    const directory: string = `${context.filesDir}/${E2EReport.REPORT_DIR}`;
    if (!E2EReport.exists(directory)) {
      fs.mkdirSync(directory, true);
    }
    const path: string = `${directory}/${E2EReport.REPORT_FILE}`;
    const file = fs.openSync(path,
      fs.OpenMode.CREATE | fs.OpenMode.READ_WRITE | fs.OpenMode.TRUNC);
    try {
      fs.writeSync(file.fd, JSON.stringify(document, null, 2) + '\n');
    } finally {
      fs.closeSync(file);
    }
    return document;
  }

  /// sha256 of the staged core library, or "" when it was not packaged.
  private static async coreSha256(context: common.Context): Promise<string> {
    const base: string = context.bundleCodeDir;
    const candidates: string[] = [
      `${base}/libs/arm64/libkylin_ocr.so`,
      `${base}/libs/arm64-v8a/libkylin_ocr.so`
    ];
    for (const path of candidates) {
      if (!E2EReport.exists(path)) {
        continue;
      }
      try {
        return await E2EReport.sha256File(path);
      } catch (error) {
        return '';
      }
    }
    return '';
  }

  private static exists(path: string): boolean {
    try {
      return fs.accessSync(path);
    } catch (error) {
      return false;
    }
  }

  private static async sha256File(path: string): Promise<string> {
    const stat = fs.statSync(path);
    const buffer = new ArrayBuffer(stat.size);
    const file = fs.openSync(path, fs.OpenMode.READ_ONLY);
    let readLength: number = 0;
    try {
      readLength = fs.readSync(file.fd, buffer);
    } finally {
      fs.closeSync(file);
    }
    const md = cryptoFramework.createMd('SHA256');
    await md.update({ data: new Uint8Array(buffer, 0, readLength) });
    const digest = await md.digest();
    let hex: string = '';
    for (let i = 0; i < digest.data.length; i++) {
      const value: string = digest.data[i].toString(16);
      hex += value.length === 1 ? `0${value}` : value;
    }
    return hex;
  }
}
