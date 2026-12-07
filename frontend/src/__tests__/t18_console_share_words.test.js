/** The console share page (ADR 0016) speaks the reader's language: its screen's label was English
 *  on a German page (VM trial 18). Every label in its markup is translated like the rest. */
import { describe, it, expect, afterAll } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { applyTranslations, setLanguage } from '../i18n.js';

const html = readFileSync(resolve(__dirname, '..', '..', 'console-share', 'index.html'), 'utf8');

describe('console share page words', () => {
  afterAll(() => setLanguage('en'));

  it('every aria-label, title and placeholder has a translation key', () => {
    const body = html.slice(html.indexOf('<body'));
    document.body.innerHTML = body.replace(/^<body[^>]*>/, '').replace(/<\/body>[\s\S]*$/, '');
    for (const attr of ['aria-label', 'title', 'placeholder'])
      for (const el of document.body.querySelectorAll(`[${attr}]`))
        expect(el.hasAttribute(`data-i18n-${attr}`), `${el.id} ${attr}`).toBe(true);
    expect(document.querySelectorAll('[aria-label]').length).toBeGreaterThan(0);
  });

  it('labels the screen in German on a German page', async () => {
    document.body.innerHTML = html.slice(html.indexOf('<main>'), html.indexOf('</main>') + 7);
    await setLanguage('de');
    applyTranslations();
    expect(document.getElementById('cs-screen').getAttribute('aria-label')).toBe('Bildschirm');
  });
});
