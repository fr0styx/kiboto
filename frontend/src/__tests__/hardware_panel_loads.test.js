// The Hardware panel shows the Front screen and Card copies sections without opening their pages:
// opening it must build the screen preview (on a phone the settings code that did so never loads)
// and load the copy history (which only loaded when its page opened).
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const src = readFileSync(resolve(__dirname, '..', 'components/management.js'), 'utf8');
const body = src.slice(src.indexOf('export function prepareHardwarePage()'));
const prepare = body.slice(0, body.indexOf('\n}\n'));

describe('opening the Hardware panel', () => {
  it('builds the front screen preview and fits it', () => {
    expect(prepare).toContain('applyDashboardLayout();');
    expect(prepare).toContain('fitMiniPreviewScale();');
    expect(prepare).toContain('syncMiniPreviewTelemetry();');
    expect(prepare).toMatch(/if \(first\) fetchDashboardLayout\(\)/);
  });

  it('loads the card copy history', () => {
    expect(prepare).toContain('fetchAndRenderCopyHistory();');
  });
});
