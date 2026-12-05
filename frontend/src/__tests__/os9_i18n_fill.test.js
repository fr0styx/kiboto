// OS9-UI-23a: values are put in as they are, in one pass.
import { describe, it, expect } from 'vitest';
import { t } from '../i18n.js';

describe('filling in a text’s values', () => {
  it('keeps $ patterns and braces inside a value', () => {
    expect(t('x.none_such', 'Delete {name}?', { name: "Tom$'s $& $$ notes" })).toBe("Delete Tom$'s $& $$ notes?");
    expect(t('x.none_such', '{name} has {count} lines', { name: '{count}.txt', count: 3 })).toBe(
      '{count}.txt has 3 lines'
    );
    expect(t('x.none_such', 'Left {other}', { name: 'a' })).toBe('Left {other}');
  });
});
