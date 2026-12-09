// Splits the seven largest self-contained Management sections out of management-window.html
// at build time (Batch 2.1b) so opening Settings downloads half the HTML monolith while keeping
// management-window.html as the single source of truth.
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { iconizeFragment } from './icons-build.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const MGMT_HTML = join(HERE, '..', 'src', 'windows', 'management-window.html');

export const LAZY_MGMT_SECTION_IDS = [
  'mgmt-sec-ai',
  'mgmt-sec-wallpaper',
  'mgmt-sec-ups',
  'mgmt-sec-network',
  'mgmt-sec-away',
  'mgmt-sec-activity',
  'mgmt-sec-vms', // since Calendar left Settings (D2), so the shell stays under half
  'mgmt-sec-system', // System's own pages (setui-b), so moving pages into their groups keeps the shell's size
];

const SHELL_VIRTUAL_ID = 'virtual:mgmt-shell';
const SECTION_PREFIX = 'virtual:mgmt-section/';
const RESOLVED_SHELL_ID = '\0' + SHELL_VIRTUAL_ID;
const RESOLVED_SECTION_PREFIX = '\0' + SECTION_PREFIX;

/**
 * Extracts each top-level lazy section <div id="...">...</div> from management-window.html
 * using balanced <div> nesting and leaves a lightweight placeholder in shellHtml.
 */
export function splitManagementHtml(html, sectionIds = LAZY_MGMT_SECTION_IDS) {
  const sections = {};
  let shellHtml = String(html || '');

  for (const secId of sectionIds) {
    const openRe = new RegExp(`<div\\b[^>]*\\bid=["']${secId}["'][^>]*>`, 'i');
    const m = openRe.exec(shellHtml);
    if (!m) continue;
    const startIdx = m.index;
    const tagRe = /<div\b[^>]*>|<\/div>/gi;
    tagRe.lastIndex = startIdx;
    let depth = 0;
    let endIdx = -1;
    for (let t = tagRe.exec(shellHtml); t; t = tagRe.exec(shellHtml)) {
      if (t[0].startsWith('</')) depth -= 1;
      else depth += 1;
      if (depth === 0) {
        endIdx = tagRe.lastIndex;
        break;
      }
    }
    if (endIdx < 0) continue;
    sections[secId] = shellHtml.slice(startIdx, endIdx);
    const placeholder = `<div id="${secId}" class="mgmt-detail-card" data-lazy-section="${secId}" style="display: none;"></div>`;
    shellHtml = shellHtml.slice(0, startIdx) + placeholder + shellHtml.slice(endIdx);
  }

  return { shellHtml, sections };
}

/** Vite / Vitest plugin exposing virtual:mgmt-shell and virtual:mgmt-section/<id>. */
export function mgmtSectionsPlugin({ iconize = true } = {}) {
  let cachedRaw = null;
  let cachedSplit = null;

  function getSplit() {
    const raw = readFileSync(MGMT_HTML, 'utf8');
    if (raw !== cachedRaw || !cachedSplit) {
      cachedRaw = raw;
      cachedSplit = splitManagementHtml(raw);
    }
    return cachedSplit;
  }

  return {
    name: 'kiboto-mgmt-sections',
    enforce: 'pre',
    resolveId(id) {
      if (id === SHELL_VIRTUAL_ID) return RESOLVED_SHELL_ID;
      if (id.startsWith(SECTION_PREFIX)) {
        const secId = id.slice(SECTION_PREFIX.length);
        if (LAZY_MGMT_SECTION_IDS.includes(secId)) return RESOLVED_SECTION_PREFIX + secId;
      }
      return null;
    },
    load(id) {
      if (id === RESOLVED_SHELL_ID) {
        const { shellHtml } = getSplit();
        const out = iconize ? iconizeFragment(shellHtml) : shellHtml;
        return `export default ${JSON.stringify(out)};`;
      }
      if (id.startsWith(RESOLVED_SECTION_PREFIX)) {
        const secId = id.slice(RESOLVED_SECTION_PREFIX.length);
        const { sections } = getSplit();
        const frag = sections[secId] || '';
        const out = iconize && frag ? iconizeFragment(frag) : frag;
        return `export default ${JSON.stringify(out)};`;
      }
      return null;
    },
  };
}
