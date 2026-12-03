// Apps rebuild: `condition` from the server became the full picture (an object with kind,
// exit code, health...); the one word pages used before is `condition_word`.
import { describe, it, expect } from 'vitest';
import { conditionOf, needsLook } from '../components/app-condition.js';
import { computeContainerRowSignature } from '../components/docker-table.js';

describe('the condition object', () => {
  it('reads the word beside the object, and still the word alone from an older server', () => {
    const now = { state: 'exited', condition: { kind: 'crashed', dismissed: false }, condition_word: 'crashed' };
    expect(conditionOf(now)).toBe('crashed');
    expect(needsLook(now)).toBe(true);
    expect(conditionOf({ state: 'running', condition: 'unhealthy' })).toBe('unhealthy');
    expect(conditionOf({ state: 'exited', condition: { kind: 'finished' } })).toBe('finished');
  });

  it('draws a row again when its stop is dismissed', () => {
    const row = { id: 'a', name: 'job', state: 'exited', condition_word: 'crashed', condition: { dismissed: false } };
    const dismissed = { ...row, condition: { dismissed: true } };
    expect(computeContainerRowSignature(row, null)).not.toBe(computeContainerRowSignature(dismissed, null));
    expect(computeContainerRowSignature(row, null)).not.toContain('[object Object]');
  });
});
