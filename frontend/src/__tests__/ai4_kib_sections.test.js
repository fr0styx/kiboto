/** AI 4: Kib settings in the report's order, with "Who can use Kib" and a Privacy list from the real settings. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { onThisNas, privacyLines, renderKibPrivacy, atRestLine } from '../components/management/kib-privacy.js';
import { loadKibPrivacy } from '../components/management/ai.js';
import { installAiAccess } from '../components/management/ai-access.js';
import { api } from '../api.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

const HTML = fs.readFileSync(path.resolve(__dirname, '../windows/management-window.html'), 'utf8');

describe('Kib settings sections (AI 4)', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
  });
  afterEach(() => vi.restoreAllMocks());

  it('For experts: three cards, then two, then the folded cards with folders, who and privacy (kibcv-d)', () => {
    const pane = HTML.slice(HTML.indexOf('id="mgmt-pane-ai-index"'));
    const at = (s) => pane.indexOf(s);
    const order = [
      'id="kib-model-choice"',
      'id="kexp-where-h"',
      'id="kexp-read-h"',
      'id="kexp-finds-h"',
      'id="ai-llm-recommendations-section"',
      'data-i18n="kexp.helpers"',
      'id="ai-pack-mount"',
      'id="ai-apps-mount"',
      'id="kib-folders-mount"',
      'id="kib-who-mount"',
      'id="kib-privacy-list"',
    ];
    order.forEach((s, i) => {
      expect(at(s)).toBeGreaterThan(-1);
      if (i) expect(at(order[i - 1])).toBeLessThan(at(s));
    });
    // what Household's cards say already is not repeated, and there is no separate Stop
    for (const gone of ['kib-hero', 'ai-conversation-retention-select', 'btn-ai-index-stop', 'ai-top-model-select'])
      expect(at(gone)).toBe(-1);
  });

  it('knows which addresses are on this NAS', () => {
    for (const u of [
      'http://localhost:11434',
      'http://127.0.0.1:8000',
      'http://kiboto-ovms:9000',
      'http://[::1]:1',
      'http://host.docker.internal:1',
    ])
      expect(onThisNas(u)).toBe(true);
    for (const u of ['https://api.example.com/v1', 'http://192.168.1.20:11434', 'not a url'])
      expect(onThisNas(u)).toBe(false);
  });

  it('lists web lookups, then each outside address with what it gets', () => {
    expect(privacyLines()).toEqual(['Web lookups: off unless a chat turns them on; that choice is not remembered.']);
    const lines = privacyLines({
      llm_endpoint: 'http://kiboto-ovms:9000',
      embedding_host: 'https://embed.example.com/v1',
      rerank_endpoint: 'http://192.168.1.5:7997',
      photo_vector_host: 'odd',
      transcribe_endpoint: '',
    });
    expect(lines.slice(1)).toEqual([
      'embed.example.com gets: text from your files, to turn it into search vectors.',
      '192.168.1.5:7997 gets: search questions and the best results, for a second check.',
      'odd gets: small copies of your photos, to find them by what is in them.',
    ]);
    const all = privacyLines({
      llm_endpoint: 'https://chat.example.com',
      transcribe_endpoint: 'https://w.example.com',
    });
    expect(all[1]).toContain('questions and the parts of files that answer them');
    expect(all[2]).toContain('audio from voice memos');
    const ul = document.createElement('ul');
    renderKibPrivacy(ul, {});
    expect(ul.children).toHaveLength(1);
    renderKibPrivacy(null, {});
  });

  it('loads the list once per opening, and tries again after a failure', async () => {
    document.body.innerHTML = '<ul id="kib-privacy-list"></ul>';
    const get = vi
      .spyOn(api, 'get')
      .mockRejectedValueOnce(new Error('down'))
      .mockResolvedValue({ embedding_host: 'https://e.example.com' });
    await loadKibPrivacy();
    expect(document.getElementById('kib-privacy-list').dataset.loaded).toBeUndefined();
    await loadKibPrivacy();
    expect(document.getElementById('kib-privacy-list').children).toHaveLength(2);
    await loadKibPrivacy();
    expect(get).toHaveBeenCalledTimes(2);
    document.body.innerHTML = '';
    await loadKibPrivacy();
  });

  it('"Who can use Kib" goes into its own section', async () => {
    document.body.innerHTML = '<div id="kib-who-mount"></div><form id="ai-rerank-form"></form>';
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      String(url).startsWith('/api/ai/access') ? { roles: [] } : { requests: [] }
    );
    await installAiAccess(document);
    expect(document.getElementById('kib-who-mount').children.length).toBe(1);
    expect(document.getElementById('ai-rerank-form').nextElementSibling).toBeNull();
    expect(document.querySelector('#kib-who-mount .kb-title')).toBeNull(); // the section heading names it
  });

  it('says whether chats and the index are encrypted on this NAS (decision 11)', () => {
    expect(atRestLine('encrypted')).toBe('On this NAS: chats and the index are encrypted.');
    expect(atRestLine('encrypting')).toContain('being encrypted');
    expect(atRestLine('locked')).toContain('the key is missing or wrong');
    expect(atRestLine('off')).toContain('Set KIBOTO_DATA_KEY');
    expect(atRestLine(undefined)).toBe('');
    expect(privacyLines({ at_rest: 'encrypted' }).at(-1)).toBe('On this NAS: chats and the index are encrypted.');
    expect(privacyLines({})).toHaveLength(1);
  });
});
