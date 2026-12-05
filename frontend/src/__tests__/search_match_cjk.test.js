// One character finds a match anywhere in a name only in Chinese, Japanese and Korean, where one
// character is a word. A look-alike character once started the CJK compatibility range at U+8C48
// instead of U+F900, so a single Yi or private-use character did too (CodeQL js/overly-large-range).
import { describe, expect, it } from 'vitest';
import { fold, tier } from '../components/search-match.js';

describe('one character', () => {
  it('finds a Han, kana, Hangul or compatibility ideograph inside a name', () => {
    for (const ch of ['中', 'カ', '한', '豈']) expect(tier(fold(ch), { name: `x${ch}y` })).toBeGreaterThan(0);
  });

  it('does not find a Yi or private-use character inside a name', () => {
    for (const ch of ['ꀀ', '']) expect(tier(fold(ch), { name: `x${ch}y` })).toBe(0);
  });
});
