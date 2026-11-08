// Index.ets — KylinOCR cross-language E2E runner UI (HarmonyOS NEXT).

import { common } from '@kit.AbilityKit';
import { E2ECaseResult, E2EReportDocument } from '../e2e/E2EReport';
import { runAllCases } from '../e2e/E2ECases';

@Entry
@Component
struct Index {
  @State running: boolean = false;
  @State summary: string = 'Not run';
  @State reportPath: string = '';
  @State results: E2ECaseResult[] = [];

  private async run(): Promise<void> {
    this.running = true;
    this.summary = 'Running...';
    this.results = [];
    this.reportPath = '';
    try {
      const context =
        this.getUIContext().getHostContext() as common.UIAbilityContext;
      const report: E2EReportDocument = await runAllCases(context);
      this.results = report.cases;
      this.summary = `${report.summary.passed}/${report.summary.total} passed, ` +
        `${report.summary.failed} failed, ${report.summary.skipped} skipped`;
      this.reportPath = `${context.filesDir}/kylinocr-e2e/arkts.json`;
    } catch (error) {
      this.summary = `Failed: ${(error as Error).message}`;
    } finally {
      this.running = false;
    }
  }

  private statusColor(status: string): ResourceColor {
    if (status === 'pass') {
      return Color.Green;
    }
    if (status === 'fail') {
      return Color.Red;
    }
    return Color.Gray;
  }

  build() {
    Column({ space: 12 }) {
      Text('KylinOCR E2E (ArkTS)')
        .fontSize(22)
        .fontWeight(FontWeight.Bold)

      Button(this.running ? 'Running...' : 'Run E2E')
        .width('100%')
        .enabled(!this.running)
        .onClick(() => {
          this.run();
        })

      Text(this.summary)
        .fontSize(16)
        .width('100%')

      if (this.reportPath.length > 0) {
        Text(`Report: ${this.reportPath}`)
          .fontSize(12)
          .fontColor(Color.Gray)
          .width('100%')
      }

      List({ space: 6 }) {
        ForEach(this.results, (item: E2ECaseResult) => {
          ListItem() {
            Column({ space: 2 }) {
              Row({ space: 8 }) {
                Text(item.id).fontSize(14).fontWeight(FontWeight.Bold).width(48)
                Text(item.name).fontSize(14).layoutWeight(1)
                Text(item.status)
                  .fontSize(14)
                  .fontColor(this.statusColor(item.status))
              }
              .width('100%')

              if (item.error.length > 0) {
                Text(item.error)
                  .fontSize(12)
                  .fontColor(Color.Red)
                  .width('100%')
              }
            }
            .padding(8)
            .width('100%')
            .borderRadius(6)
            .backgroundColor('#F2F2F2')
          }
        }, (item: E2ECaseResult) => item.id)
      }
      .layoutWeight(1)
      .width('100%')
    }
    .padding(16)
    .width('100%')
    .height('100%')
  }
}
