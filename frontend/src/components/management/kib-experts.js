/**
 * Kib Settings › Household › For experts (kibcv-d, the KibExperts board): the parts drawn from
 * Kib's status that the old pane did not have: where Kib runs as three numbered rows, what it read
 * in words, how many helper servers are set, and the reading hours in words. ai.js fills the rest
 * of the pane by its ids, as before.
 */
import { t } from '../../i18n.js';
import { escapeHtml } from '../../utils.js';
import { formatNumber } from '../../format.js';
import '../../styles/kib-experts.css';

/** A device label without its path or driver in brackets. */
const plain = (s) =>
  String(s || '')
    .replace(/\s*\([^)]*\)/g, '')
    .trim();

/**
 * The three places Kib can run, best first, each with its state in words.
 * @param {any} hw the status's hardware (acceleration) part
 */
export function tiersOf(hw = {}) {
  const chain = Array.isArray(hw.fallback_chain) ? hw.fallback_chain : [];
  const has = (n) => chain.find((c) => Number(c.tier) === n)?.available ?? (n === 3 ? true : undefined);
  const active = Number(hw.tier_number || hw.active_tier || (hw.has_npu ? 1 : hw.has_igpu ? 2 : 3));
  const gpuName = chain.find((c) => Number(c.tier) === 2)?.name || plain(hw.secondary_gpu);
  const rows = [
    {
      n: 1,
      title: t('kibs2.npu', 'The AI chip'),
      sub: active === 1 ? plain(hw.name || hw.device_label) : '',
      on: has(1) ?? hw.has_npu,
    },
    {
      n: 2,
      title: t('kibs2.gpu', 'The graphics chip'),
      sub: gpuName || (active === 2 ? plain(hw.name) : ''),
      on: has(2) ?? hw.has_igpu,
    },
    { n: 3, title: t('kibs2.cpu', 'The processor'), sub: t('kexp.cpu_sub', 'If nothing faster is free'), on: true },
  ];
  return rows.map((r) => ({
    ...r,
    active: r.n === active,
    state:
      r.n === active
        ? t('tz.active', 'In use')
        : !r.on
          ? t('kexp.not_here', 'Not here')
          : r.n === 3
            ? t('kexp.always', 'Always there')
            : t('ait.secondary', 'Ready if needed'),
  }));
}

/** The rows as markup. */
export function tiersHtml(rows) {
  return rows
    .map(
      (r) => `<li class="kexp-tier${r.active ? ' is-on' : ''}${r.on ? '' : ' is-none'}">
        <span class="kexp-n" aria-hidden="true">${r.n}</span>
        <span class="kexp-tier-words"><b>${escapeHtml(r.title)}</b>${r.sub ? `<span>${escapeHtml(r.sub)}</span>` : ''}</span>
        <span class="kexp-tier-state">${escapeHtml(r.state)}</span>
      </li>`
    )
    .join('');
}

/** "9,812 photos, 2,410 documents, 210 videos, 48 recipes": the kinds Kib has read, none left out at 0. */
export function totalsWords(stats = {}) {
  const parts = [
    [stats.total_photos, 'photos.count', '{n, plural, one {# photo} other {# photos}}'],
    [stats.total_docs ?? stats.total_documents, 'kexp.n_docs', '{n, plural, one {# document} other {# documents}}'],
    [stats.total_videos, 'vapp.count', '{n, plural, one {# video} other {# videos}}'],
    [stats.total_recipes, 'kexp.n_recipes', '{n, plural, one {# recipe} other {# recipes}}'],
  ];
  return parts
    .filter(([n]) => Number(n) > 0)
    .map(([n, key, fb]) => t(key, fb, { n: Number(n) }).replace(String(n), formatNumber(Number(n))))
    .join(', ');
}

/** How many of the three helper servers are set. */
export function helpersSet(cfg = {}) {
  return [cfg.rerank_endpoint, cfg.photo_vector_host, cfg.transcribe_endpoint].filter((v) => String(v || '').trim())
    .length;
}

/** Shows the reading hours in words and their fields only while the switch is on. */
export function syncHours(root = document) {
  const on = /** @type {HTMLInputElement | null} */ (root.getElementById('ai-schedule-enabled-toggle'))?.checked;
  const from =
    /** @type {HTMLInputElement | null} */ (root.getElementById('ai-schedule-start-input'))?.value || '01:00';
  const to = /** @type {HTMLInputElement | null} */ (root.getElementById('ai-schedule-end-input'))?.value || '06:00';
  const words = root.getElementById('kexp-when-words');
  if (words) words.textContent = t('kexp.hours', '{from} to {to}', { from, to });
  const times = root.getElementById('kexp-times');
  if (times) times.hidden = !on;
}

/**
 * Fills the For experts parts that come from the status.
 * @param {any} res GET /api/media/status
 * @param {Document} [root]
 */
export function renderExperts(res, root = document) {
  if (!res) return;
  const tiers = root.getElementById('kexp-tiers');
  if (tiers) tiers.innerHTML = tiersHtml(tiersOf(res.hardware || res.acceleration || {}));
  const totals = root.getElementById('kexp-totals');
  if (totals) totals.textContent = totalsWords(res.index_stats || {});
  const n = root.getElementById('kexp-helpers-n');
  if (n) n.textContent = t('kexp.helpers_n', '{n} of 3 set', { n: helpersSet(res.config || {}) });
  syncHours(root);
  const toggle = root.getElementById('ai-schedule-enabled-toggle');
  if (toggle && !toggle.dataset.kexp) {
    toggle.dataset.kexp = '1';
    toggle.addEventListener('change', () => syncHours(root));
    ['ai-schedule-start-input', 'ai-schedule-end-input'].forEach((id) =>
      root.getElementById(id)?.addEventListener('change', () => syncHours(root))
    );
  }
}
