import { describe, expect, it } from '@ohos/hypium';

export default function abilityTest() {
  describe('AbilityTest', () => {
    it('assertContain', 0, () => {
      const value: string = 'kylinocr-e2e';
      expect(value).assertContain('e2e');
    });
  });
}
