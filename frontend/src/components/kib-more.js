/**
 * Kib's settings → Household → More settings (setui-b): the eight settings Kib had only in its API
 * (where it runs, when it frees memory, the captions' language, the text-search and chat servers,
 * how many results are weighed again, the longest recording made into text, the photo-search model).
 * GET/PUT /api/ai/config, for those who manage Kib; one Save sends only what changed.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';

const MOUNT = 'kib-more-mount';

/** Each setting: id, kind, label, and for a number its bounds, for a choice its options. */
export function fields() {
  return [
    {
      id: 'compute_preference',
      kind: 'select',
      label: t('kibx.compute', 'Where Kib runs'),
      options: [
        ['auto', t('kibx.compute_auto', 'Automatic: the fastest part this Kiboto has')],
        ['npu', t('kibx.compute_npu', 'The AI chip (NPU)')],
        ['gpu', t('kibx.compute_gpu', 'The graphics card')],
        ['cpu_eco', t('kibx.compute_cpu', 'The processor, saving power')],
      ],
    },
    {
      id: 'idle_unload_minutes',
      kind: 'number',
      min: 0,
      max: 1440,
      label: t('kibx.idle', 'Free Kib’s memory after this many quiet minutes (0: never)'),
    },
    {
      id: 'caption_language',
      kind: 'select',
      label: t('kibx.captions', 'Language of photo descriptions'),
      options: [
        ['auto', t('kibx.lang_auto', 'The household’s language')],
        ['en', 'English'],
        ['de', 'Deutsch'],
        ['fr', 'Français'],
        ['es', 'Español'],
        ['zh', '中文'],
      ],
    },
    { id: 'embedding_host', kind: 'url', label: t('kibx.embed_host', 'Server that reads text for search') },
    { id: 'llm_endpoint', kind: 'url', label: t('kibx.llm_endpoint', 'Chat server') },
    { id: 'llm_model', kind: 'text', label: t('kibx.llm_model', 'Chat model on that server') },
    { id: 'rerank_top_n', kind: 'number', min: 2, max: 100, label: t('kibx.rerank', 'Search results weighed again') },
    {
      id: 'transcribe_max_minutes',
      kind: 'number',
      min: 1,
      max: 600,
      label: t('kibx.transcribe', 'Longest recording turned into text, in minutes'),
    },
    { id: 'photo_vector_model', kind: 'text', label: t('kibx.photo_model', 'Model for photo search by meaning') },
  ];
}

function fieldHtml(f, value) {
  const id = `kibm-${f.id}`;
  const v = value ?? '';
  if (f.kind === 'select')
    return html`<label class="kb-field" for="${id}">${f.label}
      <select id="${id}" class="tz-select-input" data-kibm="${f.id}">
        ${f.options.map(([o, w]) => html`<option value="${o}" ${String(v) === o ? 'selected' : ''}>${w}</option>`)}
      </select></label>`;
  const type = f.kind === 'number' ? 'number' : f.kind === 'url' ? 'url' : 'text';
  const bounds = f.kind === 'number' ? html` min="${f.min}" max="${f.max}" step="1"` : '';
  return html`<label class="kb-field" for="${id}">${f.label}
    <input id="${id}" class="tz-select-input" type="${type}" data-kibm="${f.id}" value="${String(v)}"${bounds}
      autocomplete="off" spellcheck="false" /></label>`;
}

/** The form, filled from the saved settings. */
export function moreHtml(cfg) {
  return html`<details class="kib-more" id="kib-more">
    <summary data-i18n="kibx.title">${t('kibx.title', 'More settings')}</summary>
    <p class="kb-muted">${t('kibx.desc', 'Settings most households never change. Leave a box empty to keep what Kib uses now.')}</p>
    <div class="kb-form kib-more-grid">${fields().map((f) => fieldHtml(f, cfg?.[f.id]))}</div>
    <p class="ddns-error" data-kibm-error role="alert" hidden></p>
    <button type="button" class="btn-pill-toggle is-primary is-small" data-kibm-save>${t('kibx.save', 'Save')}</button>
  </details>`;
}

/** What the form says now that differs from the saved settings, typed as the server takes it. */
export function changesFrom(box, cfg) {
  /** @type {Record<string, string | number>} */
  const out = {};
  for (const f of fields()) {
    const el = /** @type {HTMLInputElement | null} */ (box.querySelector(`[data-kibm="${f.id}"]`));
    if (!el) continue;
    const raw = el.value.trim();
    // a choice not saved yet shows its first option, which is what Kib uses then
    const was = cfg?.[f.id] ?? (f.kind === 'select' ? f.options?.[0]?.[0] : '');
    if (raw === '' || raw === String(was ?? '')) continue;
    out[f.id] = f.kind === 'number' ? Number(raw) : raw;
  }
  return out;
}

/** Draws the form for those who may manage Kib; false when there is no place or no right. */
export async function renderKibMore(may = true, doc = document) {
  const mount = doc.getElementById(MOUNT);
  if (!mount) return false;
  mount.hidden = !may;
  if (!may) return false;
  const cfg = await api.get('/api/ai/config').catch(() => null);
  if (!cfg) {
    mount.hidden = true;
    return false;
  }
  let saved = cfg;
  mount.innerHTML = String(moreHtml(cfg));
  const err = /** @type {HTMLElement} */ (mount.querySelector('[data-kibm-error]'));
  mount.querySelector('[data-kibm-save]')?.addEventListener('click', async () => {
    const body = changesFrom(mount, saved);
    err.hidden = true;
    if (!Object.keys(body).length) return;
    try {
      saved = { ...saved, ...((await api.put('/api/ai/config', body)) || body) };
      showToast(t('kibx.saved', 'Kib’s settings were saved'), 'success');
    } catch (e) {
      err.textContent = /** @type {any} */ (e)?.message || t('kibx.failed', 'The settings were not saved.');
      err.hidden = false;
    }
  });
  return true;
}
