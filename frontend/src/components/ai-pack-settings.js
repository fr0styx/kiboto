/**
 * The Private AI pack in AI settings (AI-40): what this box gets, install, warm-up, use it.
 * Administrators only.
 */
import { api } from '../api.js';
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';
import { showToast, showConfirmToast } from '../toast.js';

const PRESET_NAMES = { small: 'Small', standard: 'Standard', large: 'Large' };

export function stateText(s) {
  if (s.state === 'ready')
    return s.in_use ? t('aipack.in_use', 'Kiboto uses the AI pack.') : t('aipack.state_ready', 'Ready.');
  if (s.state === 'warming')
    return t('aipack.state_warming', 'Warming up: {phase}. The first start downloads a few GB.', {
      phase: s.phase || '…',
    });
  if (s.state === 'stopped')
    return t('aipack.state_stopped', 'Stopped while idle; it starts again on the next question.');
  if (s.state === 'not-ours')
    return t(
      'aipack.state_not_ours',
      "A container named kiboto-ai exists that the AI pack didn't make; it is left alone."
    );
  if (s.state === 'no-docker')
    return t(
      'aipack.state_no_docker',
      "Docker isn't reachable on this Kiboto: the AI pack needs it to install and run."
    );
  return '';
}

/** States in which nothing can be installed here: the state line says why. */
const blocked = (s) => s.installed || s.state === 'not-ours' || s.state === 'no-docker';

export function packHtml(s) {
  const r = s.recommendation || {};
  const b = s.box || {};
  const preset = PRESET_NAMES[r.preset] || r.preset || '';
  const options = Object.entries(PRESET_NAMES)
    .map(([k, v]) => `<option value="${k}"${k === r.preset ? ' selected' : ''}>${escapeHtml(v)}</option>`)
    .join('');
  const vendorMap = { nvidia: 'NVIDIA GPU', amd: 'AMD GPU', intel: 'Intel GPU' };
  const gpuLabel = vendorMap[b.gpu_vendor] || (b.gpu ? 'Intel GPU' : 'CPU');
  const facts = `${escapeHtml(String(b.ram_gb ?? '?'))} GB · ${gpuLabel}${b.npu ? ' · NPU' : ''}`;
  const install = blocked(s)
    ? ''
    : `<form class="immich-form" data-ai-pack-install><label>${escapeHtml(t('aipack.preset', 'Size'))}<select name="preset">${options}</select></label>
      <button type="submit" class="btn-pill-toggle is-primary">${escapeHtml(t('aipack.install', 'Install the AI pack'))}</button><span class="immich-note" data-ai-pack-progress aria-live="polite"></span></form>`;
  const use =
    s.state === 'ready' && !s.in_use
      ? `<button type="button" class="btn-pill-toggle is-primary" data-ai-pack-use>${escapeHtml(t('aipack.use', 'Use it for chat and search'))}</button>`
      : '';
  return `<p class="immich-note">${escapeHtml(t('aipack.desc', "Chat and search on this server's GPU (Intel OpenVINO, NVIDIA CUDA, AMD ROCm) or CPU in one managed container, chosen for its memory. Nothing you set up yourself is changed."))}</p>
    <p class="immich-note">${facts} · ${escapeHtml(t('aipack.recommended', 'Recommended: {preset}, because {why}.', { preset, why: r.why || '' }))}</p>
    ${blocked(s) ? `<p class="immich-note" data-ai-pack-state>${escapeHtml(stateText(s))}</p>` : ''}
    ${install}${use}`;
}

let _warmPollTimer = null;

export async function readInstall(res, onEvent = null) {
  // Stream NDJSON progress events incrementally when body reader is available
  if (res && typeof res !== 'string' && res.body && typeof res.body.getReader === 'function') {
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';
    let last = {};
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split('\n');
      buf = lines.pop() || '';
      for (const line of lines) {
        if (!line.trim()) continue;
        try {
          last = JSON.parse(line);
          if (typeof onEvent === 'function') onEvent(last);
        } catch {
          /* ignore partial non-JSON line */
        }
      }
    }
    if (buf.trim()) {
      try {
        last = JSON.parse(buf);
        if (typeof onEvent === 'function') onEvent(last);
      } catch {
        /* ignore */
      }
    }
    return last;
  }
  const text = typeof res === 'string' ? res : await res.text();
  const events = text
    .split('\n')
    .filter(Boolean)
    .map((l) => JSON.parse(l));
  if (typeof onEvent === 'function') events.forEach(onEvent);
  return events[events.length - 1] || {};
}

export async function renderAiPack(mount, isAdmin = false) {
  if (!mount) return;
  const card = mount.closest('section') || mount;
  if (!isAdmin) {
    card.hidden = true;
    return;
  }
  let s;
  try {
    s = await api.get('/api/ai/pack');
  } catch (e) {
    card.hidden = true;
    return;
  }
  card.hidden = false;
  mount.innerHTML = packHtml(s);
  if (_warmPollTimer) {
    clearTimeout(_warmPollTimer);
    _warmPollTimer = null;
  }
  if (s.state === 'warming' && document.body.contains(mount)) {
    _warmPollTimer = setTimeout(() => {
      _warmPollTimer = null;
      if (document.body.contains(mount)) renderAiPack(mount, isAdmin);
    }, 4000);
  }
  mount.querySelector('[data-ai-pack-install]')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const btn = e.target.querySelector('button');
    const prog = mount.querySelector('[data-ai-pack-progress]');
    if (btn) btn.disabled = true;
    try {
      const res = await api.request('/api/ai/pack/install', {
        method: 'POST',
        body: { preset: new FormData(e.target).get('preset') },
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const last = await readInstall(res, (ev) => {
        if (prog && ev && ev.message) prog.textContent = ev.message;
      });
      showToast(last.message || '', last.step === 'error' ? 'error' : 'success');
    } catch (err) {
      showToast(err.message || String(err), 'error');
    }
    renderAiPack(mount, isAdmin);
  });
  mount.querySelector('[data-ai-pack-use]')?.addEventListener('click', () => {
    showConfirmToast(
      t('aipack.use_title', 'Use the AI pack?'),
      t(
        'aipack.use_msg',
        'Chat switches to the pack now. Your files are then re-indexed with its embedder; search keeps working on the old index until that is done.'
      ),
      async () => {
        try {
          const r = await api.post('/api/ai/pack/use', {});
          if (r.reindex) await api.post('/api/ai/reindex', r.reindex);
          showToast(t('aipack.in_use', 'Kiboto uses the AI pack.'), 'success');
        } catch (err) {
          showToast(err.message || String(err), 'error');
        }
        renderAiPack(mount, isAdmin);
      }
    );
  });
}
