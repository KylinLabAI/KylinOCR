import { common } from '@kit.AbilityKit';
import { abilityDelegatorRegistry } from '@kit.TestKit';
import { describe, expect, it } from '@ohos/hypium';

import { runAllCases } from '../../../main/ets/e2e/E2ECases';
import { E2EReportDocument } from '../../../main/ets/e2e/E2EReport';

export default function e2eTest() {
  describe('KylinOcrE2E', () => {
    it('arkts_all_cases', 0, async () => {
      const context: common.Context =
        abilityDelegatorRegistry.getAbilityDelegator().getAppContext();
      const report: E2EReportDocument = await runAllCases(context);
      expect(report.schema).assertEqual('kylinocr-e2e/v1');
      expect(report.summary.total).assertEqual(13);
      expect(report.summary.failed).assertEqual(0);
    });
  });
}
