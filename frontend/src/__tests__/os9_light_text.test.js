// OS9-UI-10: Kib's chat and the bell's unread alerts set their text colour inline, where the light
// theme's converter does not reach; light text there stayed white on light glass (about 1.2:1).
import { describe, it, expect } from 'vitest';
import fs from 'node:fs';

const read = (f) => fs.readFileSync(`frontend/src/components/${f}`, 'utf8');

describe('inline text colours follow the light theme', () => {
  it('Kib chat: your own message, the error line, tool pills and source chips', () => {
    const ai = read('management/ai.js');
    for (const raw of [/color:\s*#f5f9f9/i, /color:\s*#fecaca/i, /color:\s*#93e6d9/i]) expect(ai).not.toMatch(raw);
  });

  it('the bell: an unread alert’s text', () => {
    expect(read('dock/notifications.js')).not.toMatch(/'#fff'/);
  });
});
