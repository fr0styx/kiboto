/**
 * Mission Control: AI search, models, knowledge folders, chat and conversations.
 * Split out of management.js (ARCH-1); management.js re-exports everything here.
 */
import '../../styles/ai-workspace-lazy.css';
import { KibotoEventBus } from '../../event-bus.js';
import { announceA11y } from '../../a11y.js';
import { api, auth, pageHeaders } from '../../api.js';
import { showToast, showConfirmToast, showPromptToast } from '../../toast.js';
import { escapeHtml } from '../../utils.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { serverSaid } from '../../server-text.js';
import { immichResultsHtml } from '../immich-settings.js';
import { installDocFilters } from './doc-filters.js';
import { installPhotoFilters } from './photo-filters.js';
import { installFreeSpaceButton } from './search-filters-fold.js';
import { installAiAccess } from './ai-access.js';
import { bindCheckersForm } from './ai-checkers.js';
import { formatDateTime, formatFixed, formatNumber, formatTime } from '../../format.js';
import { setIconLabel } from '../../ui/primitives.js';
import { renderKibStatusLine } from './kib-status-line.js';
import { renderKibFolders } from './kib-folders.js';
import { renderKibPrivacy, showCaptionsNote } from './kib-privacy.js';
import { renderModelChoice } from './kib-model-choice.js';
import { ki } from '../kib-icons.js';
import { renderExperts } from './kib-experts.js';
import { answerHtml, streamShellHtml, userBubble, showMarks, toolPill } from './kib-answer.js';
import { appendLines, framePainter } from './stream-paint.js';
import {
  said,
  unsupportedHtml,
  aiHistoryKey,
  fitBadge,
  activeWord,
  modelWords,
  learnReason,
  renderScheduleZone,
  citationPage,
} from './ai-formatters.js';
import { bindFind, renderFindHistory, runFind } from './kib-find.js';

await loadTexts('mgmtai');

// Find photos and files lives in kib-find.js (kibcv-d); its old names stay for the pages that call them
export {
  runFind as runAiVisualSearch,
  findQuery as _getActiveAiSearchQuery,
  renderFindEmpty as renderAiRagInitialEmptyState,
  renderFindEmpty as _renderAiRagInitialEmptyState,
  renderFindPreview as renderAiPreviewInspector,
  renderFindHistory as renderAiSearchHistory,
} from './kib-find.js';

export {
  unsupportedHtml,
  aiHistoryKey,
  fitBadge,
  activeWord,
  modelWords,
  learnReason,
  renderScheduleZone,
  citationPage,
};

// An icon next to translated words: screen readers skip it (UX-35)
const ico = (e) => `<span aria-hidden="true">${e}</span>`;

// ============================================================================
// Kib — Multi-Modal Local RAG & Visual Search Engine Controller
// ============================================================================

let _aiWatchedPaths = []; // none until the server says which; never the whole pool (SET-04)
let _aiAvailableFolders = [];
let _aiSyncPollTimer = null;

/** False once Settings is closed or shows another section: nobody is looking at Kib's page. */
function _kibOnScreen() {
  const overlay = document.getElementById('management-modal-overlay');
  const section = document.getElementById('mgmt-sec-ai');
  return !(overlay && overlay.style.display === 'none') && !(section && section.style.display === 'none');
}

function _ensureAiSyncPoll(shouldPoll) {
  if (shouldPoll) {
    if (!_aiSyncPollTimer) {
      _aiSyncPollTimer = setInterval(() => {
        // the timer stops with the window (SET-04); it used to ask the server every 1.5 s for
        // as long as reading ran or was paused, whatever was on screen
        if (!_kibOnScreen()) {
          _ensureAiSyncPoll(false);
          return;
        }
        fetchAndRenderAiStatus().catch(() => {});
      }, 1500);
    }
  } else if (_aiSyncPollTimer) {
    clearInterval(_aiSyncPollTimer);
    _aiSyncPollTimer = null;
  }
}

let _aiLastLlmRecommendations = null;
let _aiLastActiveModel = ''; // the model the server reported; never a made-up default (FE-15)
let _aiModelsSortBy = 'date';
let _aiModelsFilter = 'all'; // the Hugging Face pills: all, compatible (fits here) or warning (too big)

/** A text the server sent: in the reader's language when it said how it was made, else its own words. */

/** Sorts the model list in place by the chosen order (newest, best fit, downloads, smallest). */
function sortModels(list) {
  const ts = (m) => Number(m.release_timestamp || 0);
  const size = (m) => Number(m.vram_or_ram_gb ?? m.est_ram_gb ?? 0);
  const by = {
    date: (a, b) => ts(b) - ts(a) || Number(b.downloads || 0) - Number(a.downloads || 0),
    recommended: (a, b) => (b.recommended ? 1 : 0) - (a.recommended ? 1 : 0) || ts(b) - ts(a),
    downloads: (a, b) => Number(b.downloads || 0) - Number(a.downloads || 0),
    size_asc: (a, b) => size(a) - size(b),
    size_desc: (a, b) => size(b) - size(a),
  }[_aiModelsSortBy];
  if (by) list.sort(by);
}

/** One model in the Hugging Face list: its name, what it needs, whether it fits, and what to do. */
function modelRowHtml(m, isAct, big) {
  const gb = m.vram_or_ram_gb ?? m.est_ram_gb ?? 2.0;
  const date = m.release_date_str || m.release_date || '';
  const facts = [
    m.installed !== false && !(m.source === 'huggingface_hub' && !m.pulled_from_hf)
      ? t('catalog.installed', 'Installed')
      : '',
    t('ait.model_gb', 'About {gb} GB', { gb }) +
      (m.min_ram_gb ? t('ait.host_gb', ', needs {gb} GB of memory', { gb: m.min_ram_gb }) : ''),
    m.license || '',
    m.license_note ? t('ai.licence_non_commercial', 'Not for commercial use') : '',
    date ? t('kexp.released', 'released {date}', { date }) : '',
  ].filter(Boolean);
  const hfRepo = m.hf_repo || m.id || '';
  const live = m.source === 'huggingface_hub' && !m.pulled_from_hf;
  const fit = `<span class="kexp-fit ${big ? 'is-big' : 'is-ok'}">${escapeHtml(big ? t('kexp.f_big', 'Too big') : t('kexp.fits', 'Fits'))}</span>`;
  const act = isAct
    ? `<span class="kexp-inuse">${escapeHtml(t('tz.active', 'In use'))}</span>`
    : m.installed === false && m.ollama_tag
      ? `<button type="button" class="kexp-btn is-strong btn-ai-install-model" data-model-id="${escapeHtml(m.id)}" data-model-tag="${escapeHtml(m.ollama_tag)}">${escapeHtml(big ? t('ait.pull_anyway', 'Download anyway') : t('preview.download', 'Download'))}</button>`
      : live
        ? `<button type="button" class="kexp-btn${big ? '' : ' is-strong'} btn-ai-pull-hf-card" data-hf-repo="${escapeHtml(hfRepo)}">${escapeHtml(big ? t('ait.pull_anyway', 'Download anyway') : t('preview.download', 'Download'))}</button>`
        : `<button type="button" class="kexp-btn btn-ai-activate-model" data-model-id="${escapeHtml(m.id)}">${escapeHtml(big ? t('ait.use_anyway', 'Use anyway') : t('ai.activate', 'Use this model'))}</button>`;
  const remove =
    isAct || live || m.installed === false
      ? ''
      : `<button type="button" class="kexp-x btn-ai-remove-model" data-model-id="${escapeHtml(m.id)}" data-model-name="${escapeHtml(m.name)}" title="${escapeHtml(t('ui.remove_model_from_catalog_and', 'Remove model from catalog and disk'))}" data-i18n-title="ui.remove_model_from_catalog_and" aria-label="${escapeHtml(t('aic.remove_model', 'Remove model {name}', { name: m.name }))}">${ki('close', 14)}</button>`;
  return `<li class="kexp-model ai-llm-rec-card" data-model-id="${escapeHtml(m.id)}" data-active="${isAct ? '1' : '0'}" data-fits-hardware="${big ? '0' : '1'}">
      <span class="kexp-model-words"><b translate="no">${escapeHtml(m.name)}</b><span>${escapeHtml(facts.join(' · '))}</span></span>
      ${fit}${act}${remove}
    </li>`;
}

export function renderAiLlmRecommendations(recData = {}, activeModel = '') {
  if (recData && Array.isArray(recData.models)) {
    _aiLastLlmRecommendations = recData;
  }
  const headlineEl = document.getElementById('ai-llm-advisor-headline');
  const summaryEl = document.getElementById('ai-llm-advisor-summary');
  const gridEl = document.getElementById('ai-llm-recommendations-grid');
  const sortSelect = /** @type {HTMLSelectElement} */ (document.getElementById('ai-models-sort-select'));

  if (sortSelect) {
    if (!sortSelect.dataset.sortBound) {
      sortSelect.dataset.sortBound = '1'; // per element: a rebuilt panel gets its own listener
      sortSelect.addEventListener('change', (e) => {
        _aiModelsSortBy = /** @type {HTMLInputElement} */ (e.target).value || 'date';
        if (_aiLastLlmRecommendations) {
          renderAiLlmRecommendations(_aiLastLlmRecommendations, _aiLastActiveModel);
        }
      });
    }
    sortSelect.value = _aiModelsSortBy;
  }

  if (headlineEl && recData.headline) {
    headlineEl.textContent = said(recData.headline_text, recData.headline);
  }
  if (summaryEl && recData.hardware_summary) {
    summaryEl.textContent = said(recData.hardware_summary_text, recData.hardware_summary);
  }

  const allModelsRaw = Array.isArray(recData.models) ? recData.models : [];
  const currentActive = activeModel || recData.active_model || _aiLastActiveModel || '';
  _aiLastActiveModel = currentActive;

  // The models released in 2026 or later; the pills show all of them, those that fit here, or
  // those too big for this NAS (kibcv-d: real filters; named models only in this list)
  const tooBig = (m) =>
    m.fits_hardware === false ||
    Boolean(m.hardware_warning) ||
    m.fit_status === 'insufficient_ram' ||
    m.fit_status === 'insufficient_vram';
  const allModels = allModelsRaw.filter((m) => {
    const relStr = String(m.release_date_str || m.release_date || m.created_at || '').trim();
    const ts = Number(m.release_timestamp || 0);
    return !(ts > 0 && ts < 1767225600.0) && !/\b(20[0-2][0-5])\b/.test(relStr);
  });
  sortModels(allModels);

  const activeLlmLabel = document.getElementById('ai-active-llm-label');
  if (activeLlmLabel) activeLlmLabel.textContent = currentActive;
  const chatModelBadge = document.getElementById('ai-chat-active-model-badge');
  if (chatModelBadge) {
    const activeObj = allModels.find((m) => m.id === currentActive || m.active);
    // the device the server reports (ai_device); none reported: the model alone, no device made up
    const devLabel = String(activeObj?.target_device || '')
      .replace(/\s*\([^)]*\)?/g, '')
      .split('/')[0]
      .trim();
    chatModelBadge.textContent = devLabel ? `🤖 ${currentActive} (${devLabel})` : `🤖 ${currentActive}`;
  }

  const counts = { all: allModels.length, compatible: 0, warning: 0 };
  allModels.forEach((m) => (counts[tooBig(m) ? 'warning' : 'compatible'] += 1));
  const pills = /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll('.ai-hf-filter-btn'));
  const words = {
    all: t('kexp.f_all', '2026 on'),
    compatible: t('kexp.f_fits', 'Fits here'),
    warning: t('kexp.f_big', 'Too big'),
  };
  pills.forEach((btn) => {
    const f = btn.dataset.hfFilter || 'all';
    btn.textContent = `${words[f] || f} · ${counts[f] ?? 0}`;
    btn.classList.toggle('active', f === _aiModelsFilter);
    btn.setAttribute('aria-pressed', f === _aiModelsFilter ? 'true' : 'false');
  });

  if (!gridEl) return;
  const shown = allModels.filter((m) =>
    _aiModelsFilter === 'compatible' ? !tooBig(m) : _aiModelsFilter === 'warning' ? tooBig(m) : true
  );
  gridEl.innerHTML = shown.length
    ? shown.map((m) => modelRowHtml(m, m.id === currentActive || Boolean(m.active), tooBig(m))).join('')
    : `<li class="kexp-soft">${escapeHtml(t('ait.no_models', 'No models match this filter.'))}</li>`;

  gridEl.querySelectorAll('.btn-ai-activate-model').forEach((btn) => {
    btn.addEventListener('click', () => {
      const mId = btn.dataset.modelId;
      if (mId) selectAiRecommendedModel(mId);
    });
  });

  gridEl.querySelectorAll('.btn-ai-install-model').forEach((btn) => {
    btn.addEventListener('click', () => installAiModel(btn.dataset.modelTag, btn, btn.dataset.modelId));
  });

  gridEl.querySelectorAll('.btn-ai-pull-hf-card').forEach((btn) => {
    btn.addEventListener('click', () => {
      const repo = btn.dataset.hfRepo;
      if (repo) pullHuggingFaceModel(repo);
    });
  });

  gridEl.querySelectorAll('.btn-ai-remove-model').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const mId = btn.dataset.modelId;
      const mName = btn.dataset.modelName || mId;
      if (!mId) return;
      const confirmTitle = t('ai.remove_model_title', 'Remove model from catalog');
      const confirmMsg = t(
        'ai.remove_model_confirm',
        `Are you sure you want to remove model "${mName}" from your Kib catalog?`
      ).replace('{name}', mName);
      showConfirmToast(confirmTitle, confirmMsg, async () => {
        await removeAiModel(mId);
      });
    });
  });
}

/** Downloads a model into Ollama and shows progress on the button; then offers Activate (AI-03). */
export async function installAiModel(tag, btn = null, modelId = null, { pollMs = 1000 } = {}) {
  if (!tag) return null;
  const label = (txt) => {
    if (btn) btn.textContent = txt;
  };
  try {
    if (btn) btn.disabled = true;
    let job = await api.post('/api/ai/models/install', { model: tag });
    while (job && ['starting', 'downloading', 'verifying'].includes(job.state)) {
      label(job.state === 'verifying' ? t('ai.install_verifying', 'Checking…') : `⬇️ ${Math.floor(job.percent || 0)}%`);
      await new Promise((r) => setTimeout(r, pollMs));
      job = await api.get(`/api/ai/models/install/${encodeURIComponent(job.id)}`);
    }
    if (job?.state === 'done') {
      showToast(t('ai.install_done', '{model} installed.', { model: tag }), 'success');
      if (btn) {
        btn.disabled = false;
        btn.classList.remove('btn-ai-install-model');
        btn.textContent = t('ai.activate', 'Use this model');
        btn.onclick = () => selectAiRecommendedModel(modelId || tag);
      }
    } else {
      throw new Error(job?.error || job?.status || 'Install failed');
    }
    return job;
  } catch (err) {
    showToast(t('toast.ai_install_failed', 'Could not install model: {error}', { error: err.message }), 'error');
    if (btn) {
      btn.disabled = false;
      label(`⬇️ ${t('ai.install_model', 'Install')}`);
    }
    return null;
  }
}

export async function removeAiModel(modelId) {
  const cleanId = String(modelId || '').trim();
  if (!cleanId) return null;
  try {
    let res = null;
    try {
      res = await api.post('/api/media/models/remove', { model: cleanId, model_id: cleanId });
    } catch (postErr) {
      try {
        res = await api.post('/api/ai/models/remove', { model: cleanId, model_id: cleanId });
      } catch {
        res = await api.delete(`/api/media/models/${encodeURIComponent(cleanId)}`);
      }
    }
    if (res) {
      const recs = res.llm_recommendations || res.recommendations;
      if (recs) {
        renderAiLlmRecommendations(recs, res.active_model);
      }
      showToast(t('ai.model_removed_toast', `Model "${cleanId}" removed from catalog`), 'success');
      await fetchAndRenderAiStatus();
    }
    return res;
  } catch (err) {
    showToast(t('toast.failed_to_remove_model', 'Failed to remove model: {error}', { error: err.message }), 'error');
    return null;
  }
}

export async function selectAiRecommendedModel(modelId) {
  const cleanId = String(modelId || '').trim();
  if (!cleanId) return null;
  try {
    const res = await api.post('/api/media/models/select', { model: cleanId, model_id: cleanId });
    if (res) {
      const recs = res.llm_recommendations || res.recommendations;
      if (recs) {
        renderAiLlmRecommendations(recs, res.active_model || cleanId);
      }
      if (res.hardware_warning && res.warning_message) {
        showToast(
          t('toast.message_2', '{warning_message}', { warning_message: said(res.warning_text, res.warning_message) }),
          'warn'
        );
      } else {
        showToast(t('ai.model_selected_toast', 'Active Kib model switched to {model}', { model: cleanId }), 'success');
      }
      await fetchAndRenderAiStatus();
    }
    return res;
  } catch (err) {
    showToast(t('toast.failed_to_select_model', 'Failed to select model: {error}', { error: err.message }), 'error');
    return null;
  }
}

export async function searchHuggingFaceModels(query = '') {
  const statusEl = document.getElementById('ai-hf-search-status');
  const resetBtn = document.getElementById('btn-ai-hf-reset');
  const cleanQ = String(query || '').trim();
  if (statusEl) {
    statusEl.style.display = 'block';
    statusEl.textContent = `🤗 Searching https://huggingface.co release models${cleanQ ? ` for "${cleanQ}"` : ''}…`;
  }
  try {
    const res = await api.get(`/api/media/models/huggingface/search?q=${encodeURIComponent(cleanQ)}&limit=18`);
    if (res && Array.isArray(res.models)) {
      const warnCount = res.models.filter((m) => m.fits_hardware === false || m.hardware_warning).length;
      if (statusEl) {
        statusEl.textContent = `🤗 ${t('ait.hf_showing', 'Showing {count} Hugging Face release models ({fit} fit your hardware, {warn} flagged with hardware warning).', { count: res.models.length, fit: res.models.length - warnCount, warn: warnCount })}`;
      }
      if (resetBtn) {
        resetBtn.style.display = 'inline-block';
      }
      renderAiLlmRecommendations(
        {
          headline: _aiLastLlmRecommendations?.headline || t('ait.hf_search', 'Hugging Face search'),
          headline_text: _aiLastLlmRecommendations?.headline_text,
          hardware_summary: _aiLastLlmRecommendations?.hardware_summary || '',
          hardware_summary_text: _aiLastLlmRecommendations?.hardware_summary_text,
          active_model: _aiLastActiveModel,
          models: res.models,
        },
        _aiLastActiveModel
      );
    }
    return res;
  } catch (err) {
    if (statusEl) {
      statusEl.textContent = `⚠️ ${t('ait.hf_error', 'Hugging Face Hub search error: {error}', { error: err.message })}`;
    }
    showToast(
      t('toast.hugging_face_search_failed', 'Hugging Face search failed: {error}', { error: err.message }),
      'error'
    );
    return null;
  }
}

export async function pullHuggingFaceModel(repoId, activate = false) {
  const cleanRepo = String(repoId || '').trim();
  if (!cleanRepo) {
    showToast(
      t(
        'toast.enter_a_hugging_face_model_repo',
        'Enter a Hugging Face model repo or URL (e.g. Qwen/Qwen2.5-7B-Instruct-GGUF)'
      ),
      'warn'
    );
    return null;
  }
  const statusEl = document.getElementById('ai-hf-search-status');
  if (statusEl) {
    statusEl.style.display = 'block';
    statusEl.textContent = `⬇️ Pulling release model metadata from https://huggingface.co/${cleanRepo.replace(/^https?:\/\/huggingface\.co\//i, '')}…`;
  }
  try {
    const res = await api.post('/api/media/models/huggingface/pull', {
      repo_id: cleanRepo,
      activate: Boolean(activate),
    });
    if (res) {
      if (res.llm_recommendations) {
        renderAiLlmRecommendations(res.llm_recommendations, res.active_model || res.model?.id);
      }
      if (res.hardware_warning && res.warning_message) {
        if (statusEl) {
          statusEl.textContent = `⚠️ ${t('ait.pulled_warn', 'Pulled {repo} — {warning}', { repo: res.model?.hf_repo || cleanRepo, warning: said(res.warning_text, res.warning_message) })}`;
        }
        showToast(
          t('toast.hf_pulled_warning', 'Added {model}: {warning}', {
            model: res.model?.name || cleanRepo,
            warning: said(res.warning_text, res.warning_message),
          }),
          'warn'
        );
      } else {
        if (statusEl) {
          statusEl.textContent = `✅ ${t('ait.pulled_ok', '{repo} is on the list. It fits this Kiboto.', { repo: res.model?.hf_repo || cleanRepo })}`;
        }
        showToast(
          t('toast.hf_pulled', 'Added and selected {model} from Hugging Face', { model: res.model?.name || cleanRepo }),
          'success'
        );
      }
      await fetchAndRenderAiStatus();
    }
    return res;
  } catch (err) {
    if (statusEl) {
      statusEl.textContent = `⚠️ ${t('ait.pull_failed', 'Failed to pull from Hugging Face: {error}', { error: err.message })}`;
    }
    showToast(
      t('toast.failed_to_pull_model_from_hugging', 'Failed to pull model from Hugging Face: {error}', {
        error: err.message,
      }),
      'error'
    );
    return null;
  }
}

export async function updateAiServiceConfig(partialConfig = {}) {
  try {
    const res = await api.put('/api/media/config', partialConfig);
    await fetchAndRenderAiStatus();
    return res;
  } catch (err) {
    if (err?.error !== 'cancelled')
      showToast(
        t('toast.failed_to_update_kib_configuration', 'Failed to update Kib configuration: {error}', {
          error: err.message,
        }),
        'error'
      );
    return null;
  }
}

export async function openAiLearningResults() {
  const panel = document.getElementById('ai-learning-results-panel');
  const indexTab = document.querySelector('.mgmt-inner-tab[data-tab-target="mgmt-pane-ai-index"]');
  if (indexTab && !indexTab.classList.contains('active')) {
    indexTab.click();
  }
  if (panel) {
    panel.style.display = 'block';
  }
  try {
    const res = await api.get('/api/media/learning/results');
    if (res) {
      renderAiLearningResultsData(res);
    }
    return res;
  } catch (err) {
    return null;
  }
}

export function renderAiLearningResultsData(data = {}) {
  const succEl = document.getElementById('ai-learn-succeeded-count');
  const failEl = document.getElementById('ai-learn-failed-count');
  const defEl = document.getElementById('ai-learn-deferred-count');
  const listEl = document.getElementById('ai-learn-failed-list');

  if (succEl) succEl.textContent = formatNumber(Number(data.succeeded_count ?? 0));
  if (failEl) failEl.textContent = formatNumber(Number(data.failed_count ?? 0));
  if (defEl) defEl.textContent = formatNumber(Number(data.deferred_count ?? data.deferred_standby_count ?? 0));

  if (listEl) {
    const failedFiles = Array.isArray(data.failed_files) ? data.failed_files : [];
    if (failedFiles.length === 0) {
      listEl.innerHTML = `<div class="kb-box" style="padding: 8px 10px;">✓ ${t('ait.all_learned', 'All learned files succeeded with 0 errors.')}</div>`;
    } else {
      listEl.innerHTML = failedFiles
        .map(
          (f) => `
        <div class="aik-row-box-2">
          <span>${escapeHtml(f.path || f.name || f.file_path || f.file_name || '')}</span>
          <span class="aik-xs-muted">${escapeHtml(learnReason(f.reason || f.error))}</span>
        </div>
      `
        )
        .join('');
    }
  }
}

export async function relearnAiFailedFiles() {
  try {
    const res = await api.post('/api/media/learning/relearn-failed', {});
    if (res) {
      showToast(
        t('toast.relearned', 'Relearned {count} file(s) ({remaining} remaining).', {
          count: res.recovered ?? res.relearned ?? 0,
          remaining: res.failed_count ?? res.still_failed ?? 0,
        }),
        'success'
      );
      await openAiLearningResults();
      await fetchAndRenderAiStatus();
    }
    return res;
  } catch (err) {
    showToast(t('toast.relearn_failed', 'Relearn failed: {error}', { error: err.message }), 'error');
    return null;
  }
}

export function updateAiSyncProgressUi(syncProg = {}, standbyGuard = {}, kibStatus = '') {
  const state = String(syncProg.state || 'idle').toLowerCase();
  const isRunning = state === 'running' || Boolean(syncProg.is_scanning);
  const isPaused = state === 'paused' || Boolean(syncProg.is_paused);
  const isStopped = state === 'stopped';
  const isDisabled = String(kibStatus || '').toLowerCase() === 'disabled' || syncProg.enabled === false;
  const isComplete =
    !isRunning &&
    !isPaused &&
    !isStopped &&
    !isDisabled &&
    (state === 'completed' ||
      Number(syncProg.indexed_files || 0) > 0 ||
      Number(syncProg.skipped_unchanged || 0) > 0 ||
      String(syncProg.last_message || '')
        .toLowerCase()
        .includes('synced') ||
      String(syncProg.last_message || '')
        .toLowerCase()
        .includes('complete'));

  const stateBadge = document.getElementById('ai-sync-state-badge');
  const stateDot = document.getElementById('ai-sync-state-dot');
  const stateText = document.getElementById('ai-sync-state-text');
  // One state for the badge and the banner pill; their colours come from .kib-pill[data-state].
  const syncState = isDisabled
    ? 'off'
    : isPaused
      ? 'paused'
      : isRunning
        ? 'running'
        : isStopped
          ? 'stopped'
          : isComplete
            ? 'done'
            : 'idle';
  if (stateDot && stateText && stateBadge) {
    stateBadge.dataset.state = syncState;
    stateText.textContent = {
      off: t('ai.sync_state_disabled', 'Off'),
      paused: t('ai.sync_state_paused', 'Paused'),
      running: t('ai.sync_state_running', 'Reading files'),
      stopped: t('ai.sync_state_stopped', 'Stopped'),
      done: t('ai.sync_state_complete', 'Up to date'),
      idle: t('ai.sync_state_idle', 'Idle'),
    }[syncState];
  }

  // Indexer pane transport buttons
  const idxPause = /** @type {HTMLButtonElement} */ (document.getElementById('btn-ai-index-pause'));
  const idxResume = /** @type {HTMLButtonElement} */ (document.getElementById('btn-ai-index-resume'));
  // Pause while reading, Resume once paused: one button's place (kibcv-d, no separate Stop)
  if (idxPause) {
    idxPause.hidden = isPaused;
    idxPause.disabled = !(isRunning && !isPaused);
    idxPause.title = idxPause.disabled ? t('kexp.pause_why', 'Nothing is being read now') : '';
  }
  if (idxResume) {
    idxResume.hidden = !isPaused;
    idxResume.disabled = !isPaused;
  }

  // Progress banner
  const statePill = document.getElementById('ai-index-sync-state-pill');
  if (statePill) {
    statePill.dataset.state = syncState;
    statePill.textContent = {
      off: t('ai.pill_off', 'Off'),
      paused: t('ai.pill_paused', 'Paused'),
      running: t('ai.pill_learning', 'Learning'),
      stopped: t('ai.pill_stopped', 'Stopped'),
      done: t('ai.pill_done', 'Up to date'),
      idle: t('ai.pill_idle', 'Idle'),
    }[syncState];
  }

  const curPathEl = document.getElementById('ai-index-current-path');
  if (curPathEl) {
    let msg =
      syncProg.last_message || syncProg.current_path || 'Ready — Waiting for sync command (Sleeping drives protected)';
    if (syncProg.updated_at && (!syncProg.state || syncProg.state === 'idle' || syncProg.state === 'completed')) {
      try {
        const timeStr = formatTime(syncProg.updated_at, { hour: '2-digit', minute: '2-digit', second: '2-digit' });
        if (!msg.includes('Finished at') && !msg.includes('Completed at')) {
          msg += ` (Finished at ${timeStr})`;
        }
      } catch (_) {}
    }
    curPathEl.textContent = msg;
  }

  const progIdx = document.getElementById('ai-prog-indexed');
  const progUnch = document.getElementById('ai-prog-unchanged');
  const progDef = document.getElementById('ai-prog-deferred');
  if (progIdx) progIdx.textContent = String(syncProg.indexed_files ?? 0);
  if (progUnch) progUnch.textContent = String(syncProg.skipped_unchanged ?? 0);
  if (progDef) progDef.textContent = String(syncProg.deferred_standby ?? 0);

  const guardText = document.getElementById('ai-standby-guard-text');
  const guardBadge = document.getElementById('ai-standby-guard-badge');
  if (guardText && standbyGuard) {
    const sleepCnt = Number(standbyGuard.sleeping_disks_count || 0);
    const runCnt = Number(standbyGuard.running_disks_count || 0);
    if (sleepCnt > 0 || runCnt > 0) {
      // the real counts; nothing counts wake-ups, so no "0 wakeups" (SET-15, AI 2)
      guardText.textContent = t('ait.guard', 'Drives: {running} awake, {sleeping} asleep', {
        running: runCnt,
        sleeping: sleepCnt,
      });
      if (guardBadge) {
        guardBadge.title = t(
          'ait.guard_title',
          'Kib reads a sleeping drive the next time it is awake, unless you allow it to wake drives.'
        );
      }
    }
  }

  _ensureAiSyncPoll(isRunning || isPaused);
}

export function setAiWatchedFoldersDropdownOpen(forceOpen = null) {
  const menu = document.getElementById('ai-watched-folders-dropdown-menu');
  const btn = document.getElementById('btn-ai-watched-folders-dropdown');
  const caret = document.getElementById('ai-watched-dropdown-caret');
  if (!menu) return false;
  const isCurrentlyOpen = menu.style.display !== 'none';
  const nextOpen = forceOpen !== null ? Boolean(forceOpen) : !isCurrentlyOpen;
  menu.style.display = nextOpen ? 'block' : 'none';
  if (btn) {
    btn.setAttribute('aria-expanded', nextOpen ? 'true' : 'false');
    btn.style.borderColor = nextOpen
      ? 'var(--role-primary, rgba(79,216,196,0.75))'
      : 'var(--kb-stroke-4, rgba(79,216,196,0.4))';
  }
  if (caret) {
    caret.textContent = nextOpen ? '▴' : '▾';
  }
  return nextOpen;
}

/** Deletes what the index learned from a folder and stops learning it (AI-20). The server asks to confirm. */
export async function forgetAiFolder(folderPath) {
  try {
    const res = await api.post('/api/ai/index/forget', { path: folderPath });
    _aiWatchedPaths = _aiWatchedPaths.filter((p) => p !== folderPath);
    renderAiWatchedFoldersAndShares();
    const n = res?.removed?.files ?? 0;
    showToast(
      t('ai.forget_folder_done', "Forgot {count} file(s) from {folder}. It won't be learned again.", {
        count: n,
        folder: folderPath,
      }),
      'success'
    );
    return res;
  } catch (err) {
    if (err?.error !== 'cancelled')
      showToast(t('toast.ai_forget_failed', 'Could not forget folder: {error}', { error: err.message }), 'error');
    return null;
  }
}

export function renderAiWatchedFoldersAndShares(watchedPaths = null, availableFolders = null) {
  if (Array.isArray(watchedPaths)) {
    _aiWatchedPaths = watchedPaths;
  }
  if (Array.isArray(availableFolders)) {
    _aiAvailableFolders = availableFolders;
  }

  const folderMap = new Map(_aiAvailableFolders.map((f) => [f.path, f]));
  const mergedFolders = [..._aiAvailableFolders];
  _aiWatchedPaths.forEach((fp) => {
    if (fp && !folderMap.has(fp)) {
      const customEntry = { path: fp, in_standby: false, backing_dev: '' };
      folderMap.set(fp, customEntry);
      mergedFolders.push(customEntry);
    }
  });

  // Update dropdown trigger summary & checked count badge
  const summaryEl = document.getElementById('ai-watched-dropdown-summary');
  const countBadgeEl = document.getElementById('ai-watched-dropdown-count-badge');
  if (summaryEl) {
    summaryEl.textContent =
      _aiWatchedPaths.length > 0
        ? _aiWatchedPaths.join(', ')
        : t('ait.no_folders', 'No folders checked — click to select folders for RAG');
  }
  if (countBadgeEl) {
    countBadgeEl.textContent = t('ait.checked', '{count} Checked', { count: _aiWatchedPaths.length });
  }

  // Render compact checked chips below dropdown
  const watchedContainer = document.getElementById('ai-watched-folders-list');
  if (watchedContainer) {
    watchedContainer.innerHTML = _aiWatchedPaths
      .map((fp) => {
        const info = folderMap.get(fp);
        const inStandby = Boolean(info?.in_standby);
        const dev = info?.backing_dev || '';
        return `
        <div class="ai-watched-folder-chip kb-box" data-folder-path="${escapeHtml(fp)}" style="display: inline-flex; align-items: center; gap: 7px; padding: 4px 9px; font-size: var(--kb-fs-xs);">
          <span aria-hidden="true">☑</span>
          <span class="aik-bold-mono">${escapeHtml(fp)}</span>
          <span class="kib-pill">
            ${inStandby ? `💤 Standby${dev ? ` (${escapeHtml(dev)})` : ''}` : `🟢 Running${dev ? ` (${escapeHtml(dev)})` : ''}`}
          </span>
          <button type="button" class="btn-ai-sync-single-folder aik-xs-accent-box" data-folder-path="${escapeHtml(fp)}" title="${t('ui.sync_this_folder_now_standby', 'Sync this folder now (Standby Safe)')}" data-i18n-title="ui.sync_this_folder_now_standby">🔄</button>
          <button type="button" class="btn-ai-remove-watched-folder aik-xs-bold-crit-box" data-folder-path="${escapeHtml(fp)}" title="${t('ui.uncheck_folder_from_rag_watched', 'Stop AI search reading this folder')}" data-i18n-title="ui.uncheck_folder_from_rag_watched">✕</button>
          <button type="button" class="btn-ai-forget-folder" data-folder-path="${escapeHtml(fp)}" title="${escapeHtml(t('ai.forget_folder_title', 'Forget: delete everything the AI learned from this folder'))}" data-i18n-title="ai.forget_folder_title" aria-label="${escapeHtml(t('ai.forget_folder_title', 'Forget: delete everything the AI learned from this folder'))}" data-i18n-aria-label="ai.forget_folder_title" style="cursor: pointer; font-size: var(--kb-fs-xs); padding: 0 2px;">🗑</button>
        </div>
      `;
      })
      .join('');

    watchedContainer.querySelectorAll('.btn-ai-sync-single-folder').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const fp = btn.dataset.folderPath;
        const respectCb =
          document.getElementById('ai-index-respect-standby') || document.getElementById('ai-respect-standby-cb');
        if (fp) {
          const pathIn =
            document.getElementById('ai-index-target-path') || document.getElementById('ai-index-path-input');
          if (pathIn) pathIn.value = fp;
          runAiPathIndex(fp, respectCb ? Boolean(respectCb.checked) : true);
        }
      });
    });

    watchedContainer.querySelectorAll('.btn-ai-forget-folder').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const fp = btn.dataset.folderPath;
        if (fp) forgetAiFolder(fp);
      });
    });

    watchedContainer.querySelectorAll('.btn-ai-remove-watched-folder').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const fp = btn.dataset.folderPath;
        if (fp) removeAiWatchedFolder(fp);
      });
    });
  }

  // Render dropdown multi-select checklist of all available folders
  const sharesContainer = document.getElementById('ai-discovered-shares-list');
  if (sharesContainer) {
    if (mergedFolders.length === 0) {
      sharesContainer.innerHTML = `<span class="aik-xs-muted-2">${t('ait.no_shares', 'No Kiboto folders discovered yet. Use Browse or Add Folder below.')}</span>`;
    } else {
      sharesContainer.innerHTML = mergedFolders
        .map((f) => {
          const isWatched = _aiWatchedPaths.includes(f.path);
          const inStandby = Boolean(f.in_standby);
          const dev = f.backing_dev || '';
          return `
          <div role="option" aria-selected="${isWatched ? 'true' : 'false'}" class="btn-pill-toggle ai-discovered-share-pill ai-watched-dropdown-item ${isWatched ? 'active' : ''} kb-box" data-folder-path="${escapeHtml(f.path)}" data-watched="${isWatched ? '1' : '0'}" title="${inStandby ? `Backing disk (${dev}) is in STANDBY — will only sync when disk is running` : `Backing disk (${dev || 'NVMe/Pool'}) is RUNNING — click to check/uncheck for RAG`}" style="display: flex; align-items: center; justify-content: space-between; gap: 8px; width: 100%; box-sizing: border-box; font-size: var(--kb-fs-xs); padding: 7px 10px; cursor: pointer; text-align: left;">
            <div class="aik-row-3">
              <span class="ai-folder-checkbox-icon" style="display: inline-flex; align-items: center; justify-content: center; width: 16px; height: 16px; font-size: var(--kb-fs-xs); font-weight: 900; flex-shrink: 0;">${isWatched ? '✓' : ''}</span>
              <span aria-hidden="true">📁</span>
              <span class="aik-bold-mono-2">${escapeHtml(f.path)}</span>
            </div>
            <div class="aik-row-4">
              <span class="kib-pill">
                ${inStandby ? `💤 ${escapeHtml(dev || 'Standby')}` : `🟢 ${escapeHtml(dev || 'Running')}`}
              </span>
              <span class="kb-muted" style="font-size: var(--kb-fs-xs); font-weight: 700; padding: 1px 6px;">
                ${isWatched ? 'RAG Checked' : 'Click to Add'}
              </span>
            </div>
          </div>
        `;
        })
        .join('');

      sharesContainer.querySelectorAll('.ai-discovered-share-pill').forEach((pill) => {
        pill.addEventListener('click', (e) => {
          e.stopPropagation();
          const fp = pill.dataset.folderPath;
          const isWatched = pill.dataset.watched === '1';
          if (!fp) return;
          if (isWatched) {
            removeAiWatchedFolder(fp);
          } else {
            addAiWatchedFolder(fp);
          }
        });
      });
    }
  }
}

export async function controlAiSync(action) {
  const cleanAction = String(action || '')
    .trim()
    .toLowerCase();
  if (!cleanAction) return null;
  if (cleanAction === 'flush' || cleanAction === 'clear') {
    return flushAiIndex();
  }
  const feedbackEl = document.getElementById('ai-index-run-feedback');
  try {
    const res = await api.post('/api/media/index/control', { action: cleanAction });
    if (res) {
      await fetchAndRenderAiStatus();
      updateAiSyncProgressUi(res.sync_progress || { state: res.sync_state || cleanAction });
      const label =
        cleanAction === 'pause'
          ? t('ai.sync_paused_toast', 'Indexing sync paused.')
          : cleanAction === 'resume'
            ? t('ai.sync_resumed_toast', 'Indexing sync resumed (standby disks protected).')
            : t('ai.sync_stopped_toast', 'Indexing sync stopped.');
      if (feedbackEl) feedbackEl.textContent = `ℹ️ ${label}`;
      showToast(label, cleanAction === 'stop' ? 'warn' : 'info');
    }
    return res;
  } catch (err) {
    showToast(
      t('toast.sync_control_failed', 'Sync control ({cleanAction}) failed: {error}', {
        cleanAction: cleanAction,
        error: err.message,
      }),
      'error'
    );
    return null;
  }
}

export async function flushAiIndex() {
  showConfirmToast(
    t('kib4.start_over_title', 'Forget everything and start over?'),
    t(
      'ai.flush_index_confirm_desc',
      'This deletes everything AI search has learned about your files (documents, photos, recipes and code). Your files are not touched. AI search then reads your folders again from the start.'
    ),
    async () => {
      const feedbackEl = document.getElementById('ai-index-run-feedback');
      if (feedbackEl)
        setIconLabel(feedbackEl, '⏳', t('ui.flushing_rag_index_database', 'Emptying the AI search index…'));
      showToast(t('toast.flushing_rag_index_database', 'Emptying the AI search index…'), 'info');
      try {
        const res = await api.post('/api/ai/index/flush', {}, { confirmed: true }); // asked just above
        await fetchAndRenderAiStatus();
        if (feedbackEl)
          feedbackEl.textContent = t(
            'ui.rag_database_flushed_clean_ready',
            '✓ The AI search index is empty and will be rebuilt.'
          );
        showToast(t('ai.flush_index_success_toast', 'The AI search index is empty and will be rebuilt.'), 'success');
        return res;
      } catch (err) {
        if (feedbackEl)
          feedbackEl.textContent = `✕ ${t('ait.flush_failed', 'Flush failed: {error}', { error: err.message })}`;
        showToast(
          t('toast.failed_to_flush_rag_index', 'Could not empty the AI search index: {error}', { error: err.message }),
          'error'
        );
        return null;
      }
    },
    null,
    {
      okText: t('kib4.start_over_ok', 'Forget and start over'),
      cancelText: t('common.cancel', 'Cancel'),
      isDanger: true,
    }
  );
}

export async function addAiWatchedFolder(folderPath) {
  const fp = String(folderPath || '').trim();
  if (!fp) {
    showToast(t('ai.enter_folder_path', 'Enter or browse a folder path to add.'), 'warn');
    return null;
  }
  try {
    const res = await api.post('/api/media/folders', { action: 'add', path: fp });
    if (res) {
      renderAiWatchedFoldersAndShares(res.watched_paths || [], res.available_folders || _aiAvailableFolders);
      if (res.sync_progress) {
        updateAiSyncProgressUi(res.sync_progress);
      }
      const pathIn = document.getElementById('ai-index-target-path') || document.getElementById('ai-index-path-input');
      if (pathIn) pathIn.value = fp;
      showToast(t('toast.added_watched_folder', 'Added watched folder: {fp}', { fp: fp }), 'success');
    }
    return res;
  } catch (err) {
    showToast(t('toast.failed_to_add_folder', 'Failed to add folder: {error}', { error: err.message }), 'error');
    return null;
  }
}

export async function removeAiWatchedFolder(folderPath) {
  const fp = String(folderPath || '').trim();
  if (!fp) return null;
  try {
    const res = await api.post('/api/media/folders', { action: 'remove', path: fp });
    if (res) {
      renderAiWatchedFoldersAndShares(res.watched_paths || [], res.available_folders || _aiAvailableFolders);
      if (res.sync_progress) {
        updateAiSyncProgressUi(res.sync_progress);
      }
      showToast(t('toast.removed_watched_folder', 'Removed watched folder: {fp}', { fp: fp }), 'info');
    }
    return res;
  } catch (err) {
    showToast(t('toast.failed_to_remove_folder', 'Failed to remove folder: {error}', { error: err.message }), 'error');
    return null;
  }
}

/**
 * Puts a checkbox back to a state.
 * @param {HTMLElement} box
 * @param {boolean} on
 */
function _setTick(box, on) {
  /** @type {HTMLInputElement} */ (box).checked = on;
}

/** No folder is chosen: say so and read nothing. The page used to send the whole pool here. */
function _noFolderChosen(feedbackEl) {
  const msg = t('ai.no_folder_chosen', 'Kib has no folder to read. Choose a folder first.');
  if (feedbackEl) feedbackEl.textContent = msg;
  showToast(msg, 'warn');
  return null;
}

/**
 * What a "read now" request answered, in words (AI finding 22): started in the background, already
 * running (one reading job at a time), or finished at once.
 * @param {any} res
 * @param {HTMLElement | null} feedbackEl
 * @param {string} targetLabel
 */
function _readNowSaid(res, feedbackEl, targetLabel) {
  if (res.sync_progress) updateAiSyncProgressUi(res.sync_progress);
  if (res.status === 'already_running') {
    const msg = t('ait.read_already', 'Kib is already reading. It goes on with what it was doing.');
    if (feedbackEl) feedbackEl.textContent = `🔄 ${msg}`;
    showToast(msg, 'info');
    _ensureAiSyncPoll(true);
    return;
  }
  if (res.status === 'started') {
    const msg = t('ait.read_started', 'Kib started reading {target}. Sleeping drives are left asleep.', {
      target: targetLabel,
    });
    if (feedbackEl) feedbackEl.textContent = `🔄 ${msg}`;
    showToast(msg, 'info');
    _ensureAiSyncPoll(true);
    return;
  }
  const indexedCount = res.indexed ?? res.indexed_files ?? 0;
  const skippedCount = res.skipped_unchanged ?? 0;
  const deferredCount = res.deferred_standby ?? 0;
  const msg =
    deferredCount > 0
      ? `Indexed ${indexedCount} file(s), ${skippedCount} unchanged (${deferredCount} deferred to protect sleeping drives).`
      : `Indexed ${indexedCount} file(s) (${skippedCount} unchanged) on ${targetLabel}.`;
  if (feedbackEl) feedbackEl.textContent = `✓ ${msg}`;
  showToast(msg, 'success');
}

export async function syncAiWatchedFolders(respectStandby = true, background = true) {
  const feedbackEl = document.getElementById('ai-index-run-feedback');
  const pathsToSync = Array.isArray(_aiWatchedPaths) ? _aiWatchedPaths : [];
  if (pathsToSync.length === 0) return _noFolderChosen(feedbackEl);
  if (feedbackEl) {
    feedbackEl.textContent = `⏳ ${t('ait.sync_start', 'Starting spindown-safe sync across {count, plural, one {# watched folder} other {# watched folders}}…', { count: pathsToSync.length })}`;
  }
  try {
    const res = await api.post('/api/media/index', {
      paths: pathsToSync,
      respect_standby: Boolean(respectStandby),
      recursive: true,
      background: Boolean(background),
    });
    if (res) {
      _readNowSaid(
        res,
        feedbackEl,
        pathsToSync.length === 1
          ? pathsToSync[0]
          : t('ait.n_folders', '{count, plural, one {# folder} other {# folders}}', { count: pathsToSync.length })
      );
      await fetchAndRenderAiStatus();
    }
    return res;
  } catch (err) {
    if (feedbackEl)
      feedbackEl.textContent = `⚠️ ${t('ait.sync_failed', 'Sync failed: {error}', { error: err.message })}`;
    showToast(t('toast.sync_failed', 'Sync failed: {error}', { error: err.message }), 'error');
    return null;
  }
}

export function bindStartOver(root = document) {
  root.querySelectorAll('[data-kib-flush]').forEach((b) => {
    const btn = /** @type {HTMLElement} */ (b);
    if (btn.dataset.bound) return;
    btn.dataset.bound = '1';
    btn.addEventListener('click', () => flushAiIndex());
  });
}

export function bindOpenKib(root = document) {
  root.querySelectorAll('[data-kib-open]').forEach((b) => {
    const btn = /** @type {HTMLElement} */ (b);
    if (btn.dataset.bound) return;
    btn.dataset.bound = '1';
    btn.addEventListener('click', () => /** @type {any} */ (window).openKibWindow?.('mgmt-pane-ai-chat'));
  });
}

export function initAiKnowledgeEngine() {
  bindOpenKib();
  bindStartOver();
  bindFind(document); // Find photos and files (kibcv-d)
  renderFindHistory();

  const topbarPill = document.getElementById('topbar-ai-accel-pill');
  if (topbarPill && !topbarPill.dataset.bound) {
    topbarPill.dataset.bound = '1';
    topbarPill.addEventListener('click', () => {
      if (typeof window.openManagementWindow === 'function') {
        window.openManagementWindow('mgmt-sec-ai', 'mgmt-pane-ai-index');
      }
    });
  }

  // Kib Master Switch (#ai-master-enable-toggle)
  const masterToggle = /** @type {HTMLInputElement} */ (document.getElementById('ai-master-enable-toggle'));
  if (masterToggle && !masterToggle.dataset.bound) {
    masterToggle.dataset.bound = '1';
    masterToggle.addEventListener('change', async () => {
      const enabled = Boolean(masterToggle.checked);
      await updateAiServiceConfig({ enabled });
      showToast(
        enabled
          ? t('ai.service_enabled_toast', 'Kib reads your files again.')
          : t(
              'ai.service_disabled_toast',
              'Kib no longer reads your files or describes your photos. Chat and search still work with what it knows.'
            ),
        enabled ? 'success' : 'warn'
      );
    });
  }

  // Hugging Face Hub Search, Pull & Hardware Filter Pills
  const hfSearchInput = /** @type {HTMLInputElement} */ (document.getElementById('ai-hf-search-input'));
  const hfSearchBtn = document.getElementById('btn-ai-hf-search');
  const hfPullBtn = document.getElementById('btn-ai-hf-pull');
  const hfResetBtn = document.getElementById('btn-ai-hf-reset');

  if (hfSearchBtn && !hfSearchBtn.dataset.bound) {
    hfSearchBtn.dataset.bound = '1';
    hfSearchBtn.addEventListener('click', () => {
      searchHuggingFaceModels(hfSearchInput ? hfSearchInput.value : '');
    });
  }
  if (hfPullBtn && !hfPullBtn.dataset.bound) {
    hfPullBtn.dataset.bound = '1';
    hfPullBtn.addEventListener('click', () => {
      pullHuggingFaceModel(hfSearchInput ? hfSearchInput.value : '');
    });
  }
  if (hfSearchInput && !hfSearchInput.dataset.bound) {
    hfSearchInput.dataset.bound = '1';
    hfSearchInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        searchHuggingFaceModels(hfSearchInput.value);
      }
    });
  }
  if (hfResetBtn && !hfResetBtn.dataset.bound) {
    hfResetBtn.dataset.bound = '1';
    hfResetBtn.addEventListener('click', () => {
      if (hfSearchInput) hfSearchInput.value = '';
      hfResetBtn.style.display = 'none';
      const statusEl = document.getElementById('ai-hf-search-status');
      if (statusEl) statusEl.style.display = 'none';
      fetchAndRenderAiStatus();
    });
  }
  document.querySelectorAll('.ai-hf-filter-btn').forEach((btn) => {
    if (btn.dataset.bound) return;
    btn.dataset.bound = '1';
    btn.addEventListener('click', () => {
      _aiModelsFilter = btn.dataset.hfFilter || 'all';
      if (_aiLastLlmRecommendations) {
        renderAiLlmRecommendations(_aiLastLlmRecommendations, _aiLastActiveModel);
      }
    });
  });

  // Learning Results button (#btn-ai-learning-results), Close & Relearn Failed
  const learnResBtn = document.getElementById('btn-ai-learning-results');
  if (learnResBtn && !learnResBtn.dataset.bound) {
    learnResBtn.dataset.bound = '1';
    learnResBtn.addEventListener('click', () => {
      openAiLearningResults();
    });
  }
  const closeLearnResBtn = document.getElementById('btn-ai-close-learning-results');
  if (closeLearnResBtn && !closeLearnResBtn.dataset.bound) {
    closeLearnResBtn.dataset.bound = '1';
    closeLearnResBtn.addEventListener('click', () => {
      const panel = document.getElementById('ai-learning-results-panel');
      if (panel) panel.style.display = 'none';
    });
  }
  const relearnBtn = document.getElementById('btn-ai-relearn-failed');
  if (relearnBtn && !relearnBtn.dataset.bound) {
    relearnBtn.dataset.bound = '1';
    relearnBtn.addEventListener('click', () => {
      relearnAiFailedFiles();
    });
  }

  // Learning Scope Mode (#ai-learning-scope-mode) & Scheduled Learning Window
  const scopeModeSelect = /** @type {HTMLSelectElement} */ (document.getElementById('ai-learning-scope-mode'));
  if (scopeModeSelect && !scopeModeSelect.dataset.bound) {
    scopeModeSelect.dataset.bound = '1';
    scopeModeSelect.addEventListener('change', async () => {
      await updateAiServiceConfig({ scope_mode: scopeModeSelect.value });
      showToast(
        t('toast.learning_scope_updated', 'Learning scope: {scope}', {
          scope: scopeModeSelect.options[scopeModeSelect.selectedIndex]?.text || scopeModeSelect.value,
        }),
        'info'
      );
    });
  }

  const saveSchedBtn = document.getElementById('btn-ai-save-schedule');
  const schedToggle = document.getElementById('ai-schedule-enabled-toggle');
  const saveScheduleHandler = async () => {
    const schedule_enabled = Boolean(
      /** @type {HTMLInputElement} */ (document.getElementById('ai-schedule-enabled-toggle'))?.checked
    );
    const schedule_start =
      /** @type {HTMLInputElement} */ (document.getElementById('ai-schedule-start-input'))?.value || '01:00';
    const schedule_end =
      /** @type {HTMLInputElement} */ (document.getElementById('ai-schedule-end-input'))?.value || '06:00';
    await updateAiServiceConfig({ schedule_enabled, schedule_start, schedule_end });
    showToast(
      schedule_enabled
        ? `Scheduled AI learning active (${schedule_start} – ${schedule_end}).`
        : 'Scheduled AI learning window disabled (real-time learning active).',
      'success'
    );
  };
  if (saveSchedBtn && !saveSchedBtn.dataset.bound) {
    saveSchedBtn.dataset.bound = '1';
    saveSchedBtn.addEventListener('click', saveScheduleHandler);
  }
  if (schedToggle && !schedToggle.dataset.bound) {
    schedToggle.dataset.bound = '1';
    schedToggle.addEventListener('change', saveScheduleHandler);
  }

  const refreshBtn = document.getElementById('btn-ai-refresh-status');
  if (refreshBtn && !refreshBtn.dataset.bound) {
    refreshBtn.dataset.bound = '1';
    refreshBtn.addEventListener('click', () => {
      fetchAndRenderAiStatus();
      showToast(t('ai.status_refreshed', 'AI status refreshed.'), 'info');
    });
  }

  const syncIndexBtn = document.getElementById('btn-ai-sync-index');
  if (syncIndexBtn && !syncIndexBtn.dataset.bound) {
    syncIndexBtn.dataset.bound = '1';
    syncIndexBtn.addEventListener('click', () => {
      if (typeof window.openManagementWindow === 'function') {
        window.openManagementWindow('mgmt-sec-ai', 'mgmt-pane-ai-index');
      }
    });
  }

  // Quick Sync Active Shares button in ribbon (#btn-ai-quick-sync) & Indexer Sync Watched button (#btn-ai-sync-watched)
  document.querySelectorAll('#btn-ai-quick-sync, #btn-ai-sync-watched').forEach((syncBtn) => {
    if (syncBtn.dataset.bound) return;
    syncBtn.dataset.bound = '1';
    syncBtn.addEventListener('click', async () => {
      const respectCb =
        document.getElementById('ai-index-respect-standby') || document.getElementById('ai-respect-standby-cb');
      const respect = respectCb ? Boolean(respectCb.checked) : true;
      syncBtn.disabled = true;
      const origHtml = syncBtn.innerHTML;
      syncBtn.innerHTML =
        '<span aria-hidden="true">⏳</span> <span>' + escapeHtml(t('ait.syncing', 'Syncing shares…')) + '</span>';
      try {
        await syncAiWatchedFolders(respect, true);
      } finally {
        syncBtn.disabled = false;
        syncBtn.innerHTML = origHtml;
      }
    });
  });

  // Pause and Resume share one place (kibcv-d: no separate Stop for reading)
  document.querySelectorAll('#btn-ai-index-pause').forEach((btn) => {
    if (btn.dataset.bound) return;
    btn.dataset.bound = '1';
    btn.addEventListener('click', () => controlAiSync('pause'));
  });
  document.querySelectorAll('#btn-ai-index-resume').forEach((btn) => {
    if (btn.dataset.bound) return;
    btn.dataset.bound = '1';
    btn.addEventListener('click', () => controlAiSync('resume'));
  });
  document.querySelectorAll('#btn-ai-flush-index, #btn-ai-flush-index-link').forEach((btn) => {
    if (btn.dataset.bound) return;
    btn.dataset.bound = '1';
    btn.addEventListener('click', () => flushAiIndex());
  });

  // Watched Folders Multi-Select Dropdown (#btn-ai-watched-folders-dropdown)
  const watchedDropdownBtn = document.getElementById('btn-ai-watched-folders-dropdown');
  if (watchedDropdownBtn && !watchedDropdownBtn.dataset.bound) {
    watchedDropdownBtn.dataset.bound = '1';
    watchedDropdownBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      setAiWatchedFoldersDropdownOpen();
    });
  }
  if (!document.body.dataset.aiWatchedDropdownOutsideBound) {
    document.body.dataset.aiWatchedDropdownOutsideBound = '1';
    document.addEventListener('click', (e) => {
      const container = document.getElementById('ai-watched-folders-dropdown-container');
      const menu = document.getElementById('ai-watched-folders-dropdown-menu');
      if (menu && menu.style.display !== 'none' && container && !container.contains(/** @type {Node} */ (e.target))) {
        setAiWatchedFoldersDropdownOpen(false);
      }
    });
  }

  // Browse Folder button (#btn-ai-browse-folder)
  const browseBtn = document.getElementById('btn-ai-browse-folder');
  if (browseBtn && !browseBtn.dataset.bound) {
    browseBtn.dataset.bound = '1';
    browseBtn.addEventListener('click', () => {
      const pathIn = document.getElementById('ai-index-target-path') || document.getElementById('ai-index-path-input');
      const startPath = pathIn && pathIn.value.trim() ? pathIn.value.trim() : '/mnt/user/';
      if (typeof window.openFolderBrowser === 'function') {
        window.openFolderBrowser(startPath, (selectedPath) => {
          const clean = String(selectedPath || '').replace(/\/+$/, '') || '/mnt/user';
          if (pathIn) pathIn.value = clean;
          addAiWatchedFolder(clean);
        });
      }
    });
  }

  // Add Folder to Watched List (#btn-ai-add-watched-folder)
  const addFolderBtn = document.getElementById('btn-ai-add-watched-folder');
  if (addFolderBtn && !addFolderBtn.dataset.bound) {
    addFolderBtn.dataset.bound = '1';
    addFolderBtn.addEventListener('click', () => {
      const pathIn = document.getElementById('ai-index-target-path') || document.getElementById('ai-index-path-input');
      if (pathIn && pathIn.value.trim()) {
        addAiWatchedFolder(pathIn.value.trim());
      }
    });
  }

  installDocFilters(document, () => runFind()); // document filters (B8)
  installPhotoFilters(document, () => runFind()); // photos by year and place (AI-24)
  // copies kept more than once: File Explorer's Free up space (D3)
  installFreeSpaceButton(document, () => KibotoEventBus.emit('app:open', { id: 'duplicates' }));

  // Index Path Execution (#btn-ai-run-index and #btn-ai-run-index-path)
  document.querySelectorAll('#btn-ai-run-index, #btn-ai-run-index-path').forEach((runIdxBtn) => {
    if (runIdxBtn.dataset.bound) return;
    runIdxBtn.dataset.bound = '1';
    runIdxBtn.addEventListener('click', () => {
      const pathIn = document.getElementById('ai-index-target-path') || document.getElementById('ai-index-path-input');
      const respectCb =
        document.getElementById('ai-index-respect-standby') || document.getElementById('ai-respect-standby-cb');
      const explicitPath = pathIn && pathIn.value && pathIn.value.trim() ? pathIn.value.trim() : null;
      runAiPathIndex(explicitPath, respectCb ? Boolean(respectCb.checked) : true);
    });
  });

  // Merged Standby-Safe Auto-Learn checkbox (#ai-index-respect-standby)
  const respectStandbyCb = /** @type {HTMLInputElement} */ (document.getElementById('ai-index-respect-standby'));
  if (respectStandbyCb && !respectStandbyCb.dataset.bound) {
    respectStandbyCb.dataset.bound = '1';
    respectStandbyCb.addEventListener('change', async () => {
      const enabled = Boolean(respectStandbyCb.checked);
      const saved = await updateAiServiceConfig({
        respect_standby: enabled,
        auto_learn_on_spinup: enabled,
      });
      // not saved (refused, or the question was answered with No): the box goes back, so that
      // "Sync", which reads it, cannot run with a setting the server never took (SET-04)
      if (!saved) {
        _setTick(respectStandbyCb, !enabled);
        return;
      }
      showToast(
        enabled
          ? t(
              'ai.auto_learn_spinup_on',
              'Standby-safe learning on: files on sleeping drives are learned when the drive spins up.'
            )
          : t('ai.auto_learn_spinup_off', 'Standby-Safe Auto-Learn disabled.'),
        'info'
      );
    });
  }
  const autoLearnSpinupCb = /** @type {HTMLInputElement} */ (document.getElementById('ai-auto-learn-spinup'));
  if (autoLearnSpinupCb && !autoLearnSpinupCb.dataset.bound) {
    autoLearnSpinupCb.dataset.bound = '1';
    autoLearnSpinupCb.addEventListener('change', async () => {
      const auto_learn_on_spinup = Boolean(autoLearnSpinupCb.checked);
      const saved = await updateAiServiceConfig({
        respect_standby: auto_learn_on_spinup,
        auto_learn_on_spinup,
      });
      if (!saved) _setTick(autoLearnSpinupCb, !auto_learn_on_spinup);
    });
  }

  // AI Chatbot & NAS Copilot Controls (#mgmt-pane-ai-chat)
  const chatSendBtn = document.getElementById('btn-ai-chat-send');
  const chatInput = /** @type {HTMLInputElement} */ (document.getElementById('ai-chat-input'));
  const chatClearBtn = document.getElementById('btn-ai-chat-clear');
  const chatStopBtn = document.getElementById('btn-ai-chat-stop');
  if (chatStopBtn && !chatStopBtn.dataset.bound) {
    chatStopBtn.dataset.bound = '1';
    chatStopBtn.addEventListener('click', () => stopAiChatGeneration());
  }
  if (chatSendBtn && !chatSendBtn.dataset.bound) {
    chatSendBtn.dataset.bound = '1';
    chatSendBtn.addEventListener('click', () => {
      sendAiChatMessage(chatInput ? chatInput.value : '');
    });
  }
  if (chatInput && !chatInput.dataset.bound) {
    chatInput.dataset.bound = '1';
    chatInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        sendAiChatMessage(chatInput.value);
      }
    });
  }
  initAiConversationControls();
  _initAiScopeAndDrop();
  if (chatClearBtn && !chatClearBtn.dataset.bound) {
    chatClearBtn.dataset.bound = '1';
    chatClearBtn.addEventListener('click', () => {
      clearAiChatHistory();
    });
  }
  document.querySelectorAll('.ai-chat-starter-chip').forEach((chip) => {
    if (chip.dataset.bound) return;
    chip.dataset.bound = '1';
    chip.addEventListener('click', () => {
      const prompt = (chip.dataset.chatPrompt || '').trim();
      if (prompt) {
        if (chatInput) chatInput.value = prompt;
        sendAiChatMessage(prompt);
      }
    });
  });

  // Initial background status fetch to populate topbar NPU/GPU pill and 3-tier hardware cards
  setTimeout(() => {
    fetchAndRenderAiStatus().catch(() => {});
  }, 300);
}

/** Draws "Kib answers with" once per opening of the page (AI 6); it redraws itself after a change. */
export function loadModelChoice() {
  const mount = document.getElementById('kib-model-choice');
  if (!mount || mount.dataset.loaded) return;
  mount.dataset.loaded = '1';
  renderModelChoice(mount);
}

/** Fills Kib's Privacy list from the settings, once per opening of the page (AI 4). */
export async function loadKibPrivacy() {
  const list = document.getElementById('kib-privacy-list');
  if (!list || list.dataset.loaded) return;
  list.dataset.loaded = '1';
  try {
    renderKibPrivacy(list, await api.get('/api/ai/config'));
  } catch {
    delete list.dataset.loaded; // the next status refresh tries again
  }
}

/** What the status line's one button does, per state (AI 4). */
export function kibStatusActions() {
  return {
    pause: () => controlAiSync('pause'),
    resume: () => controlAiSync('resume'),
    stop: () => controlAiSync('stop'),
    why: () => openAiLearningResults(),
    on: () => updateAiServiceConfig({ enabled: true }),
    folders: () =>
      document
        .getElementById('ai-watched-dropdown-summary')
        ?.closest('button, [role="button"], div')
        ?.scrollIntoView({ block: 'center' }),
  };
}

/** What the folder list's tick boxes and menu do (AI 4). */
export function kibFolderActions() {
  return {
    // each change redraws the list from the server, which says what Kib now reads
    tick: (path, on) =>
      (on ? addAiWatchedFolder(path) : removeAiWatchedFolder(path)).then(() => fetchAndRenderAiStatus()),
    read: (path) => runAiPathIndex(path),
    stop: (path) => removeAiWatchedFolder(path).then(() => fetchAndRenderAiStatus()),
    forget: (path) => forgetAiFolder(path).then(() => fetchAndRenderAiStatus()),
    unforget: async (path) => {
      try {
        await api.post('/api/ai/folders', { action: 'remove', target: 'excluded', path });
        await fetchAndRenderAiStatus();
      } catch (err) {
        showToast(
          t('kibf.unforget_failed', 'Could not take the folder off the list: {error}', { error: err.message }),
          'error'
        );
      }
    },
    // one place where Photos' and Videos' folders are set: Photo settings → Household → Folders
    photos: () =>
      import('./photo-settings-row.js').then((m) => m.openPhotoSettings({ tab: 'household', section: 'folders' })),
    add: () => {
      const browse = /** @type {any} */ (window).openFolderBrowser;
      if (typeof browse === 'function') {
        browse('/mnt/user/', (picked) => addAiWatchedFolder(String(picked || '').replace(/\/+$/, '') || '/mnt/user'));
      }
    },
  };
}

export async function fetchAndRenderAiStatus() {
  try {
    const res = await api.get('/api/media/status');
    if (!res) return null;
    renderKibStatusLine(document.getElementById('kib-status-mount'), res, kibStatusActions());
    renderKibFolders(document.getElementById('kib-folders-mount'), res, kibFolderActions());
    loadKibPrivacy();
    loadModelChoice();

    const hw = res.hardware || res.acceleration || {};
    const stats = res.index_stats || {};
    const cats = res.categories || {};
    const cfg = res.config || {};
    const tierNum = Number(
      hw.tier_number || hw.active_tier || (hw.has_npu ? 1 : hw.has_igpu || hw.has_cuda || hw.has_rocm ? 2 : 3)
    );
    const tierBadge = tierNum === 1 ? 'NPU TIER 1' : tierNum === 2 ? 'GPU TIER 2' : 'CPU TIER 3';
    const tierShort = tierNum === 1 ? 'NPU' : tierNum === 2 ? 'GPU' : 'CPU';
    const hwName = hw.name || hw.device_label || (tierNum === 1 ? 'Intel AI Boost NPU (/dev/accel/accel0)' : tierBadge);
    const totalFiles = stats.total_files ?? res.indexed_count ?? 0;
    const totalVideos = stats.total_videos ?? cats.videos ?? 0;
    const totalDocs = stats.total_docs ?? stats.total_documents ?? cats.documents ?? 0;
    const totalRecipes = stats.total_recipes ?? cats.recipes ?? 0;
    const totalPhotos = stats.total_photos ?? cats.photos ?? 0;
    const totalChunks = stats.total_chunks ?? cats.chunks ?? 0;

    // Sync Kib Master Switch & Learning Scope/Schedule inputs
    const masterToggle = /** @type {HTMLInputElement} */ (document.getElementById('ai-master-enable-toggle'));
    if (masterToggle && res.enabled !== undefined) {
      masterToggle.checked = Boolean(res.enabled);
    }
    const scopeModeSelect = /** @type {HTMLSelectElement} */ (document.getElementById('ai-learning-scope-mode'));
    if (scopeModeSelect && (res.scope_mode || cfg.scope_mode)) {
      scopeModeSelect.value = res.scope_mode || cfg.scope_mode || 'include';
    }
    const schedToggle = /** @type {HTMLInputElement} */ (document.getElementById('ai-schedule-enabled-toggle'));
    if (schedToggle && cfg.schedule_enabled !== undefined) {
      schedToggle.checked = Boolean(cfg.schedule_enabled);
    }
    const schedStart = /** @type {HTMLInputElement} */ (document.getElementById('ai-schedule-start-input'));
    if (schedStart && cfg.schedule_start) schedStart.value = cfg.schedule_start;
    const schedEnd = /** @type {HTMLInputElement} */ (document.getElementById('ai-schedule-end-input'));
    if (schedEnd && cfg.schedule_end) schedEnd.value = cfg.schedule_end;
    renderScheduleZone(res.learning_results?.schedule_time_zone);
    if (typeof window !== 'undefined' && window.initGlassTimePickers) {
      window.initGlassTimePickers(document.getElementById('mgmt-sec-ai') || document);
    }
    const respectCbEl = /** @type {HTMLInputElement} */ (document.getElementById('ai-index-respect-standby'));
    if (respectCbEl && (cfg.respect_standby !== undefined || res.standby_guard?.respect_standby !== undefined)) {
      respectCbEl.checked = Boolean(cfg.respect_standby ?? res.standby_guard?.respect_standby ?? true);
    }
    const autoSpinupCbEl = /** @type {HTMLInputElement} */ (document.getElementById('ai-auto-learn-spinup'));
    if (
      autoSpinupCbEl &&
      (cfg.auto_learn_on_spinup !== undefined || res.standby_guard?.auto_learn_on_spinup !== undefined)
    ) {
      autoSpinupCbEl.checked = Boolean(cfg.auto_learn_on_spinup ?? res.standby_guard?.auto_learn_on_spinup ?? true);
    }

    const retentionSel = /** @type {HTMLSelectElement} */ (document.getElementById('ai-conversation-retention-select'));
    if (retentionSel) {
      retentionSel.value = String(cfg.conversation_retention_days ?? 0);
      if (!retentionSel.dataset.bound) {
        retentionSel.dataset.bound = '1';
        retentionSel.addEventListener('change', async (e) => {
          try {
            await api.post('/api/ai/config', {
              conversation_retention_days: parseInt(/** @type {HTMLInputElement} */ (e.target).value, 10) || 0,
            });
            showToast(t('ai.retention_saved', 'Chat retention saved'), 'success');
          } catch (err) {
            showToast(
              t('toast.ai_retention_failed', 'Could not save chat retention: {error}', { error: err.message }),
              'error'
            );
          }
        });
      }
    }

    installAiAccess(document); // who can use Kib (B8)

    bindCheckersForm(document, cfg); // the optional reranker (AI-13)

    // Photo search by meaning (B14)
    const pvForm = document.getElementById('ai-photo-vector-form');
    if (pvForm) {
      const host = /** @type {HTMLInputElement} */ (document.getElementById('ai-photo-vector-host'));
      const progress = document.getElementById('ai-photo-vector-progress');
      if (host) host.value = cfg.photo_vector_host || '';
      if (progress && cfg.photo_vector_host) {
        api.get('/api/ai/photo-vectors/status').then(
          (st) => {
            progress.textContent = t('ai.photo_vector_progress', '{done} of {total} photos can be found by meaning', {
              done: st.done,
              total: st.photos,
            });
          },
          () => {}
        );
      }
      if (!pvForm.dataset.bound) {
        pvForm.dataset.bound = '1';
        pvForm.addEventListener('submit', async (e) => {
          e.preventDefault();
          try {
            await api.post('/api/ai/config', { photo_vector_host: host.value.trim() });
            showToast(
              t('ai.photo_vector_saved', 'Saved. Photos get their vectors in the background while the server is idle.'),
              'success'
            );
          } catch (err) {
            showToast(t('sso.save_failed', 'Could not save: {error}', { error: err.message }), 'error');
          }
        });
      }
    }

    // Speech to text for voice memos and videos (COMP-03)
    const speechForm = document.getElementById('ai-transcribe-form');
    if (speechForm) {
      const ep = /** @type {HTMLInputElement} */ (document.getElementById('ai-transcribe-endpoint'));
      const md = /** @type {HTMLInputElement} */ (document.getElementById('ai-transcribe-model'));
      const vid = /** @type {HTMLInputElement} */ (document.getElementById('ai-transcribe-video'));
      if (ep) ep.value = cfg.transcribe_endpoint || '';
      if (md) md.value = cfg.transcribe_model || '';
      if (vid) vid.checked = !!cfg.transcribe_video;
      showCaptionsNote(document.getElementById('ai-transcribe-captions'), cfg.captions);
      if (!speechForm.dataset.bound) {
        speechForm.dataset.bound = '1';
        speechForm.addEventListener('submit', async (e) => {
          e.preventDefault();
          try {
            const saved = await api.post('/api/ai/config', {
              transcribe_endpoint: ep.value.trim(),
              transcribe_model: md.value.trim(),
              transcribe_video: !!vid.checked,
            });
            showCaptionsNote(document.getElementById('ai-transcribe-captions'), saved && saved.captions);
            showToast(
              t(
                'ai.transcribe_saved',
                'Speech to text saved. New and changed recordings are transcribed as they are indexed.'
              ),
              'success'
            );
          } catch (err) {
            showToast(t('sso.save_failed', 'Could not save: {error}', { error: err.message }), 'error');
          }
        });
      }
    }

    // Photo captions (AI-14)
    const visionSel = /** @type {HTMLSelectElement} */ (document.getElementById('ai-vision-captions-select'));
    if (visionSel) {
      visionSel.value = cfg.vision_captions === 'off' ? 'off' : 'auto';
      if (!visionSel.dataset.bound) {
        visionSel.dataset.bound = '1';
        visionSel.addEventListener('change', async (e) => {
          try {
            await api.post('/api/ai/config', { vision_captions: /** @type {HTMLInputElement} */ (e.target).value });
            showToast(t('ai.vision_saved', 'Photo captioning setting saved'), 'success');
            refreshVisionStatus();
          } catch (err) {
            showToast(
              t('toast.ai_vision_failed', 'Could not save the photo captioning setting: {error}', {
                error: err.message,
              }),
              'error'
            );
          }
        });
      }
      refreshVisionStatus();
    }

    // Hydrate Embedding Model & MRL Dimension selectors
    const embModelSelect = /** @type {HTMLSelectElement} */ (document.getElementById('ai-embedding-model-select'));
    if (embModelSelect && (cfg.embedding_model || res.embedding_model)) {
      const embVal = cfg.embedding_model || res.embedding_model || 'embeddinggemma';
      embModelSelect.dataset.saved = embVal;
      // older installs saved the name "google/embeddinggemma-2" for the same model
      embModelSelect.value = /embeddinggemma/i.test(embVal) ? 'embeddinggemma' : embVal;
    }
    const mrlDimSelect = /** @type {HTMLSelectElement} */ (document.getElementById('ai-mrl-dimension-select'));
    if (mrlDimSelect && (cfg.embedding_dim !== undefined || res.embedding_dim !== undefined)) {
      mrlDimSelect.value = String(cfg.embedding_dim ?? res.embedding_dim ?? 768);
      mrlDimSelect.dataset.saved = mrlDimSelect.value;
    }

    if (embModelSelect && !embModelSelect.dataset.bound) {
      embModelSelect.dataset.bound = '1';
      embModelSelect.addEventListener('change', (e) => {
        const sel = /** @type {HTMLSelectElement} */ (e.target);
        changeReader(sel, { embedding_model: sel.value });
      });
    }

    if (mrlDimSelect && !mrlDimSelect.dataset.bound) {
      mrlDimSelect.dataset.bound = '1';
      mrlDimSelect.addEventListener('change', (e) => {
        const sel = /** @type {HTMLSelectElement} */ (e.target);
        changeReader(sel, { embedding_dim: parseInt(sel.value, 10) });
      });
    }

    const btnBenchmark = /** @type {HTMLButtonElement} */ (document.getElementById('btn-ai-run-benchmark'));
    if (btnBenchmark && !btnBenchmark.dataset.bound) {
      btnBenchmark.dataset.bound = '1';
      btnBenchmark.addEventListener('click', async () => {
        btnBenchmark.disabled = true;
        const origHtml = btnBenchmark.innerHTML;
        btnBenchmark.innerHTML = `<span aria-hidden="true">⏳</span> <span>${t('ai.benchmark_running', 'Benchmarking Hardware…')}</span>`;
        try {
          const bRes = await api.post('/api/ai/benchmark');
          if (bRes && bRes.status === 'ok') {
            const card = document.getElementById('ai-benchmark-results-card');
            if (card) card.style.display = 'grid';
            const latEl = document.getElementById('bm-latency');
            if (latEl) latEl.textContent = `${bRes.latency_ms} ms`;
            const tpEl = document.getElementById('bm-throughput');
            if (tpEl) tpEl.textContent = `${bRes.throughput_chunks_sec} chunks/s`;
            const tokEl = document.getElementById('bm-tokens');
            if (tokEl) tokEl.textContent = `${bRes.tokens_per_sec} tok/s`;
            const accelEl = document.getElementById('bm-accel');
            if (accelEl) accelEl.textContent = bRes.accelerator || 'CPU';
            showToast(t('toast.ai_benchmark_completed_successfully', 'AI benchmark completed successfully'), 'success');
          }
        } catch (err) {
          showToast(t('toast.benchmark_failed', 'Benchmark failed: {error}', { error: err.message }), 'error');
        } finally {
          btnBenchmark.disabled = false;
          btnBenchmark.innerHTML = origHtml;
        }
      });
    }

    // Bind In-Place Re-index buttons
    const bindReindexBtn = (btnId) => {
      const b = document.getElementById(btnId);
      if (b && !b.dataset.bound) {
        b.dataset.bound = '1';
        b.addEventListener('click', async () => {
          b.disabled = true;
          try {
            await triggerInPlaceReindex();
          } finally {
            setTimeout(() => {
              b.disabled = false;
            }, 2000);
          }
        });
      }
    };
    bindReindexBtn('btn-ai-trigger-reindex');
    bindReindexBtn('btn-ai-in-place-reindex');

    // Check if in-place re-index is actively running
    const reindexStatus = res && res.reindex_status;
    if (reindexStatus && reindexStatus.status === 'running') {
      try {
        updateAiReindexProgress(reindexStatus);
        _pollReindexProgress();
      } catch (_) {}
    }

    // Render NPU & GPU LLM Recommendations
    const activeModelId = res.active_model || cfg.llm_model || _aiLastActiveModel || '';
    _aiLastActiveModel = activeModelId;
    const activeLlmLabel = document.getElementById('ai-active-llm-label');
    if (activeLlmLabel) {
      activeLlmLabel.textContent = activeModelId || '—';
    }
    const chatModelBadge = document.getElementById('ai-chat-active-model-badge');
    if (chatModelBadge) {
      chatModelBadge.textContent = activeModelId ? `🤖 ${activeModelId} (${tierShort} Tier ${tierNum})` : '🤖 —';
    }
    if (res.llm_recommendations) {
      renderAiLlmRecommendations(res.llm_recommendations, activeModelId);
    }

    // Render Learning Results if present
    if (res.learning_results) {
      renderAiLearningResultsData(res.learning_results);
    }

    // Topbar Pill (#topbar-ai-accel-text in index.html & #topbar-ai-accel-label in unit tests)
    const topText = document.getElementById('topbar-ai-accel-text');
    const topLabel = document.getElementById('topbar-ai-accel-label');
    const topDot = document.getElementById('topbar-ai-accel-dot');
    const topPill = document.getElementById('topbar-ai-accel-pill');
    const isReindexing = Boolean(
      (reindexStatus && reindexStatus.status === 'running') || _reindexPollTimer || topText?.dataset.aiReindexing
    );
    if (topText && !isReindexing) {
      topText.textContent =
        cfg.respect_standby === false ? tierShort : t('ait.standby_safe', '{tier} • Standby Safe', { tier: tierShort });
      topText.dataset.aiDetailed = '1';
    }
    if (topLabel) topLabel.textContent = `AI: ${tierShort}`;
    if (topDot && !isReindexing) {
      topDot.style.background =
        tierNum === 1
          ? 'var(--role-success, #3bf58b)'
          : tierNum === 2
            ? 'var(--role-primary, #4fd8c4)'
            : 'var(--kb-ai-ink, #a78bfa)';
      topDot.style.boxShadow =
        tierNum === 1
          ? 'var(--kb-ai-glow, 0 0 6px #3bf58b)'
          : tierNum === 2
            ? 'var(--kb-ai-glow, 0 0 6px #4fd8c4)'
            : 'var(--kb-ai-glow, 0 0 6px #a78bfa)';
    }
    if (topPill) {
      topPill.title = t(
        'ait.accel',
        'Kib Active Accelerator: {hw} (NPU → GPU → CPU Priority) • {count, plural, one {# Indexed File} other {# Indexed Files}}',
        { hw: hwName, count: totalFiles }
      );
    }

    // Sidebar & Hub Badges
    const sideBadge = document.getElementById('mgmt-sidebar-ai-badge');
    if (sideBadge && !isReindexing) sideBadge.textContent = tierShort;
    const hubPill = document.getElementById('mgmt-hub-ai-pill');
    if (hubPill) {
      hubPill.textContent = t('ait.files', '{tier} • {count, plural, one {# File} other {# Files}}', {
        tier: tierBadge,
        count: totalFiles,
      });
    }

    // Section Telemetry Ribbon (#ai-accel-active-label in index.html & #ai-active-tier-pill in tests)
    const activeLabel = document.getElementById('ai-accel-active-label');
    const accelChainPill = document.getElementById('ai-accel-chain-pill');
    if (activeLabel) {
      const compactHwName =
        String(hwName)
          .replace(/\s*\([^)]*\)/g, '')
          .trim() || tierShort;
      activeLabel.textContent = t('ait.tier', 'Tier {n}: {hw}', { n: tierNum, hw: compactHwName });
      if (accelChainPill) {
        accelChainPill.title = t('ait.tier_active', 'Tier {n}: {tier} Active ({hw})', {
          n: tierNum,
          tier: tierShort,
          hw: hwName,
        });
      }
    }
    const tierPill = document.getElementById('ai-active-tier-pill');
    if (tierPill) {
      tierPill.textContent = `⚡ ${tierBadge}: ${hwName}`;
    }
    const devLabel = document.getElementById('ai-accel-device-label');
    if (devLabel) {
      devLabel.textContent = `${hwName} (${hw.execution_provider || 'OpenVINOExecutionProvider'})`;
    }

    // Stats counters (both index.html and test IDs)
    const statFilesPill = document.getElementById('ai-stat-total-files');
    if (statFilesPill) statFilesPill.textContent = String(totalFiles);
    const statVideos = document.getElementById('ai-stat-total-videos');
    if (statVideos) statVideos.textContent = String(totalVideos);
    const statDocs = document.getElementById('ai-stat-total-docs');
    if (statDocs) statDocs.textContent = String(totalDocs);
    const statRecipes = document.getElementById('ai-stat-total-recipes');
    if (statRecipes) statRecipes.textContent = String(totalRecipes);
    const statRecipesSeg = document.getElementById('ai-stat-recipes-segment');
    if (statRecipesSeg) {
      statRecipesSeg.style.display = totalRecipes > 0 ? 'inline' : 'none';
    }
    const statTotalPhotos = document.getElementById('ai-stat-total-photos');
    if (statTotalPhotos) statTotalPhotos.textContent = String(totalPhotos);

    const statFiles = document.getElementById('ai-stat-files');
    if (statFiles) statFiles.textContent = String(totalFiles);
    const statChunks = document.getElementById('ai-stat-chunks');
    if (statChunks) statChunks.textContent = String(totalChunks);
    const statPhotos = document.getElementById('ai-stat-photos');
    if (statPhotos) statPhotos.textContent = String(totalPhotos);

    // 3-Tier Cards in Indexer Tab (#ai-hw-tier1..3-status in index.html & #ai-tier1..3-status in tests)
    const t1List = [document.getElementById('ai-hw-tier1-status'), document.getElementById('ai-tier1-status')].filter(
      Boolean
    );
    const t2List = [document.getElementById('ai-hw-tier2-status'), document.getElementById('ai-tier2-status')].filter(
      Boolean
    );
    const t3List = [document.getElementById('ai-hw-tier3-status'), document.getElementById('ai-tier3-status')].filter(
      Boolean
    );

    t1List.forEach((t1) => {
      t1.textContent =
        tierNum === 1
          ? `✓ ${t('ait.active_hw', 'In use: {hw}', { hw: hwName })}`
          : t('ait.t1_standby', 'Not found. Kib uses an NPU as soon as one is there.');
      t1.classList.toggle('is-active', tierNum === 1);
    });

    const secGpuLabel = hw.secondary_gpu || (hw.has_igpu ? 'Intel Arc / QuickSync iGPU (/dev/dri/renderD128)' : '');
    t2List.forEach((t2) => {
      t2.textContent =
        tierNum === 2
          ? `✓ ${t('ait.active_hw', 'In use: {hw}', { hw: hwName })}`
          : tierNum === 1
            ? `✓ ${t('ait.secondary', 'Ready if needed')}${secGpuLabel ? `: ${secGpuLabel}` : t('ait.secondary_npu', ' (the NPU is in use)')}`
            : t('ait.t2_standby', 'Not found. Kib uses a graphics chip as soon as one is there.');
      t2.classList.toggle('is-active', tierNum === 2 || (tierNum === 1 && !!secGpuLabel));
    });

    t3List.forEach((t3) => {
      const dimFallback = stats.actual_embedding_dim || stats.embedding_dim || 768;
      t3.textContent =
        tierNum === 3
          ? `✓ ${t('ait.active_hw', 'In use: {hw}', { hw: hwName })}`
          : `✓ ${t('ait.universal', 'Always there if nothing faster is ({dim} dimensions)', { dim: dimFallback })}`;
      t3.classList.toggle('is-active', tierNum === 3);
    });

    const dbSummary = document.getElementById('ai-index-db-summary');
    if (dbSummary) {
      const sizeKb = stats.db_size_bytes ? formatFixed(stats.db_size_bytes / 1024, 1) : formatFixed(0, 1);
      const defItems = res.standby_guard?.deferred_queue || res.sync_progress?.deferred_queue || [];
      const defCount = stats.deferred_queue_count ?? defItems.length ?? 0;
      const defDetail =
        defItems.length > 0
          ? ` <span class="aik-warn">(${defItems.map((d) => `${escapeHtml(d.path)}${d.backing_dev ? ` [${escapeHtml(d.backing_dev)}]` : ''}`).join(', ')} — ${ico('⚡')} ${t('ait.auto_learns', 'auto-learns on spin-up')})</span>`
          : defCount > 0
            ? ` <span style="color:var(--lt-t-6ee7b7ff, #6ee7b7);">(${ico('⚡')} ${t('ait.auto_learns', 'auto-learns on spin-up')})</span>`
            : '';
      const dimLabel = stats.actual_embedding_dim || stats.embedding_dim || 768;
      const modelRaw = stats.actual_embedding_model || stats.embedding_model || 'EmbeddingGemma 2';
      const modelDisplayName = modelRaw.includes('embeddinggemma') ? 'EmbeddingGemma 2 MRL' : modelRaw;
      const totalVideos = stats.total_videos || 0;
      const videoDetail = totalVideos > 0 ? t('ait.videos', ', {videos} videos', { videos: totalVideos }) : '';
      dbSummary.innerHTML = `
        <div>• <strong>${t('ait.indexed_files', 'Indexed Files:')}</strong> ${totalFiles} (${t('ait.indexed_detail', 'Documents and recipes: {docs}, photos: {photos}', { docs: totalDocs, photos: totalPhotos })}${videoDetail})</div>
        <div>• <strong>${escapeHtml(t('ait.chunks', 'Semantic Chunks & Vectors:'))}</strong> ${totalChunks} (${dimLabel}-d ${escapeHtml(modelDisplayName)} + FTS5 BM25)</div>
        <div>• <strong>${t('ait.deferred', 'Deferred Standby Queue:')}</strong> ${t('ait.deferred_detail', '{count, plural, one {# path} other {# paths}} waiting for drive wake', { count: defCount })}${defDetail}</div>
        <div class="aik-row-5">
          <span>• <strong>${t('ait.footprint', 'NVMe Index Footprint:')}</strong> ${sizeKb} KB (<code>${escapeHtml(stats.db_path || '/app/data/rag_index.db')}</code>)</span>
          ${totalFiles > 0 || totalChunks > 0 ? `<button type="button" id="btn-ai-flush-index-link" class="btn-pill-toggle is-danger is-small" title="${t('ui.flush_existing_rag_index_vector', 'Delete what AI search has learned and start again')}" data-i18n-title="ui.flush_existing_rag_index_vector"><span aria-hidden="true">🗑️</span> <span>${escapeHtml(t('aic.flush', 'Flush & start fresh'))}</span></button>` : ''}
        </div>
      `;
      const flushLink = dbSummary.querySelector('#btn-ai-flush-index-link');
      if (flushLink) {
        flushLink.addEventListener('click', () => flushAiIndex());
      }
    }

    // Update Sync Progress & Transport Controls
    const syncProg = res.sync_progress ||
      stats.sync_progress || {
        state: res.sync_state || (res.is_paused ? 'paused' : res.is_scanning ? 'running' : 'idle'),
        is_scanning: Boolean(res.is_scanning),
        is_paused: Boolean(res.is_paused),
        enabled: res.enabled,
      };
    updateAiSyncProgressUi(syncProg, res.standby_guard || {}, res.kib_status || '');

    // Update Watched Folders & Discovered Shares
    const watchedList = res.watched_paths || res.config?.watched_paths || stats.watched_paths || [];
    const availFolders = res.available_folders || [];
    renderAiWatchedFoldersAndShares(watchedList, availFolders);
    renderExperts(res); // For experts: where Kib runs, what it read, the helpers (kibcv-d)

    _aiStatusLoaded = true;
    const errorBox = document.getElementById('ai-status-error');
    if (errorBox) errorBox.hidden = true;
    return res;
  } catch (err) {
    _showAiStatusError(err);
    return null;
  }
}

let _aiStatusLoaded = false;
const _AI_STAND_INS = ['ai-active-llm-label', 'ai-standby-guard-text', 'ai-chat-active-model-badge'];

/**
 * The status could not be loaded: say so. The page's markup ships stand-in texts (a hardware
 * tier, a model name, "Standby Guard: Active", "1 Checked", "Probing NPU…"), which stayed on
 * screen as if they were measured (SET-04). Until a first answer arrives they become a dash.
 * @param {unknown} err
 */
function _showAiStatusError(err) {
  const box = document.getElementById('ai-status-error');
  if (box) {
    const message = err instanceof Error ? err.message : String(err);
    box.textContent = `${t('ai.status_failed', 'Kib’s status could not be loaded: {error}', { error: message })} `;
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.className = 'btn-pill-toggle is-small';
    retry.textContent = t('links.try_again', 'Try again');
    retry.addEventListener('click', () => {
      fetchAndRenderAiStatus();
    });
    box.appendChild(retry);
    box.hidden = false;
  }
  if (_aiStatusLoaded) return; // what the last good answer showed stays; the alert says it is not current
  const root = document.getElementById('mgmt-sec-ai');
  const standIns = [
    ...(root ? root.querySelectorAll('[data-sample]:not(input):not(textarea)') : []),
    ..._AI_STAND_INS.map((id) => document.getElementById(id)).filter(Boolean),
  ];
  standIns.forEach((el) => {
    el.removeAttribute('data-i18n'); // a later language pass must not write the stand-in back
    el.textContent = '—';
  });
}

export async function runAiPathIndex(targetPath = null, respectStandby = true) {
  const runBtns = [
    document.getElementById('btn-ai-run-index'),
    document.getElementById('btn-ai-run-index-path'),
  ].filter(Boolean);
  const feedbackEl = document.getElementById('ai-index-run-feedback');
  const named = Array.isArray(targetPath)
    ? targetPath.filter(Boolean).length > 0
    : Boolean(typeof targetPath === 'string' && targetPath.trim());
  if (!named && !(_aiWatchedPaths && _aiWatchedPaths.length > 0)) return _noFolderChosen(feedbackEl);
  runBtns.forEach((b) => {
    b.disabled = true;
    b.innerHTML = '<span aria-hidden="true">⏳</span> <span>' + escapeHtml(t('aiq.indexing', 'Indexing…')) + '</span>';
  });

  let targets;
  if (Array.isArray(targetPath) && targetPath.length > 0) {
    targets = targetPath.filter(Boolean);
  } else if (typeof targetPath === 'string' && targetPath.trim()) {
    targets = [targetPath.trim()];
  } else {
    targets = [..._aiWatchedPaths];
  }

  const displayTarget = targets.length === 1 ? targets[0] : `${targets.length} watched folder(s)`;
  if (feedbackEl) {
    feedbackEl.textContent = `⏳ ${t('aiq.scanning', 'Scanning {target} (Spindown-Safe Incremental Indexer)…', { target: displayTarget })}`;
  }
  try {
    const res = await api.post('/api/media/index', {
      path: targets[0],
      paths: targets,
      respect_standby: Boolean(respectStandby),
      recursive: true,
      background: true, // one reading job, in the background, with progress and Stop (AI finding 22)
    });
    if (res) {
      _readNowSaid(
        res,
        feedbackEl,
        targets.length === 1
          ? res.path || targets[0]
          : t('ait.n_folders', '{count, plural, one {# folder} other {# folders}}', { count: targets.length })
      );
      await fetchAndRenderAiStatus();
    }
    return res;
  } catch (err) {
    if (feedbackEl) {
      feedbackEl.textContent = `⚠️ ${t('aiq.index_failed', 'Indexing failed: {error}', { error: err.message })}`;
    }
    showToast(t('toast.indexing_failed', 'Indexing failed: {error}', { error: err.message }), 'error');
    return null;
  } finally {
    runBtns.forEach((b) => {
      b.disabled = false;
      b.innerHTML = `<span aria-hidden="true">🚀</span> <span data-i18n="ai.run_index_btn">Read this folder now</span>`;
    });
  }
}

// Kib proposes actions that change the system; they run only on this click (AI-01).
let _aiConfirmHandlerBound = false;
function _bindAiConfirmHandler() {
  if (_aiConfirmHandlerBound || typeof document === 'undefined') return;
  _aiConfirmHandlerBound = true;
  document.addEventListener('click', async (e) => {
    const btn = /** @type {HTMLElement} */ (e.target)?.closest?.('.ai-chat-confirm-action');
    if (!btn || btn.disabled) return;
    const actionId = btn.dataset.actionId;
    const row = btn.closest('.ai-chat-action-proposal');
    const status = row?.querySelector('.ai-chat-action-status');
    row?.querySelectorAll('button').forEach((b) => {
      b.disabled = true;
    });
    if (btn.dataset.decision === 'cancel') {
      if (status) status.textContent = t('jobs.status_cancelled', 'Cancelled');
      return;
    }
    if (status) status.textContent = t('ui.running', 'Running…');
    try {
      const out = await api.post(`/api/ai/actions/${encodeURIComponent(actionId)}/confirm`, {});
      const ok = out && out.status === 'ok';
      if (status)
        status.textContent = ok
          ? t('aiq.done', 'Done: {v}', { v: out.message || out.summary || 'OK' })
          : t('aiq.not_run', 'Not run: {v}', {
              v: out?.error || out?.status || t('aiq.unknown_error', 'unknown error'),
            });
      showToast(
        ok ? `${out.summary || 'Action'} done` : `${out?.summary || 'Action'} failed: ${out?.error || ''}`,
        ok ? 'success' : 'error'
      );
    } catch (err) {
      if (status) status.textContent = t('aiq.not_run', 'Not run: {v}', { v: err.message });
      showToast(t('toast.action_failed_2', 'Action failed: {error}', { error: err.message }), 'error');
    }
  });
}

function _buildAiActionProposalsHtml(toolsCalled) {
  const proposals = toolsCalled.filter((tc) => tc && tc.action_id && tc.status === 'confirmation_required');
  if (!proposals.length) return '';
  _bindAiConfirmHandler();
  return proposals
    .map(
      (tc) => `
      <div class="ai-chat-action-proposal" style="display:flex; align-items:center; gap:8px; flex-wrap:wrap; padding:8px 10px; border-radius:8px; background:rgba(245,158,11,0.10); border:1px solid rgba(251,191,36,0.38);">
        <span style="font-size:var(--kb-fs-xs); font-weight:700; color:var(--lt-t-fde68aff, #fde68a);">⏸️ ${escapeHtml(tc.action_summary || tc.tool)}</span>
        <button type="button" class="btn ai-chat-confirm-action aicm-xs" data-action-id="${escapeHtml(tc.action_id)}" data-decision="confirm">${t('aiq.confirm', 'Confirm')}</button>
        <button type="button" class="btn ai-chat-confirm-action aicm-xs-2" data-action-id="${escapeHtml(tc.action_id)}" data-decision="cancel">${t('common.cancel', 'Cancel')}</button>
        <span class="ai-chat-action-status aicm-xs-soft"></span>
      </div>`
    )
    .join('');
}

function _buildAiExternalNoteHtml(res) {
  const ext = Array.isArray(res?.external_services) ? res.external_services : [];
  if (!ext.length) return '';
  return `<div class="ai-chat-external-note aicm-xs-warn" title="${t('ui.this_answer_used_services_outside', 'This answer used services outside your Kiboto')}" data-i18n-title="ui.this_answer_used_services_outside">🌐 ${escapeHtml(t('aiq.data_left', 'Data left this device: {services}', { services: ext.join(', ') }))}</div>`;
}

// Web is a choice for one chat. Each chat starts as the person chose in Kib's settings (For me,
// "Web on in new chats", off unless they turn it on; never for kids and guests, whose switch is
// disabled). It is not kept in the browser: it once stayed on for the next person who signed in
// there. What an older version stored is removed.
function _initAiWebToggle() {
  const el = document.getElementById('ai-chat-web-toggle');
  if (!el || el.dataset.bound) return;
  el.dataset.bound = '1';
  try {
    localStorage.removeItem('kiboto_ai_web');
  } catch (e) {
    /* storage blocked */
  }
  _aiWebStart();
}

/** Sets Web as a new chat starts: a new chat, another chat, a cleared chat or another person. */
export function _aiWebStart() {
  const el = /** @type {HTMLInputElement | null} */ (document.getElementById('ai-chat-web-toggle'));
  if (!el) return;
  const kib = /** @type {any} */ (globalThis).kibotoUser?.preferences?.kib;
  el.checked = !el.disabled && kib?.web_new_chats === true;
  el.dispatchEvent(new Event('change', { bubbles: true })); // what Kib can see says it too
}

// Signing out leaves nothing of the chat behind for the next person at this browser.
KibotoEventBus.on?.('auth:logout', () => {
  if (_aiActiveAbortController) {
    _aiActiveAbortController.abort();
    _aiActiveAbortController = null;
  }
  _activeConversationId = null;
  _activeConversationTitle = 'New Conversation';
  _aiConversations = [];
  _aiScope = null;
  _syncAiScopeUi();
  setAiChatFocus(null);
  const mentionMenu = document.getElementById('ai-chat-mention-menu');
  if (mentionMenu) mentionMenu.hidden = true;
  clearAiChatHistory();
});
if (typeof document !== 'undefined') {
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', _initAiWebToggle);
  else _initAiWebToggle();
}

/** How long an answer took: seconds from one second up (45.8 s), else milliseconds. */
export function answerTime(ms) {
  const n = Number(ms) || 0;
  return n >= 1000 ? `${formatFixed(n / 1000, 1)} s` : `${Math.round(n)} ms`;
}

function _buildAiAssistantMessageHtml(res, defaultModel) {
  const toolsCalled = Array.isArray(res.tools_called) ? res.tools_called : [];
  return answerHtml(res, defaultModel, {
    markdown: _formatChatMarkdown,
    answerTime,
    extra: `${_buildAiExternalNoteHtml(res)}${_buildAiActionProposalsHtml(toolsCalled)}`,
  }).concat(immichResultsHtml(res.immich_results));
}

let _activeConversationId = null;
let _activeConversationTitle = 'New Conversation';

/** A conversation's title as shown: the server stores new ones as "New Conversation", which is
 * shown in the reader's language (found by the five-language screenshots, SET-26). */
export function shownTitle(title) {
  return !title || title === 'New Conversation' ? t('ui.new_conversation', 'New Conversation') : title;
}

/** Writes a conversation's shown title into the header, when the header is there. */
export function putTitle(titleEl, title) {
  if (titleEl) titleEl.textContent = shownTitle(title);
}
let _aiConversations = [];
let _aiActiveAbortController = null;
let _aiActiveRequestId = 0;
let _aiStopRequested = false;

/** My chats' groups (the KibChat board): Pinned, This week, Earlier. */
export function _groupConversationsChronologically(convs, now = Date.now()) {
  const week = 7 * 24 * 60 * 60 * 1000;
  const groups = { pinned: [], week: [], earlier: [] };
  convs.forEach((c) => {
    if (c.is_pinned) groups.pinned.push(c);
    else if (now - (c.updated_at || c.created_at || now / 1000) * 1000 < week) groups.week.push(c);
    else groups.earlier.push(c);
  });
  return groups;
}

/** When a chat was last used: Today, Yesterday, the weekday in the last week, else the date. */
export function chatWhen(sec, now = new Date()) {
  const d = new Date((Number(sec) || 0) * 1000);
  const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((day(now) - day(d)) / 86400000);
  if (days <= 0) return t('ai.today', 'Today');
  if (days === 1) return t('ai.yesterday', 'Yesterday');
  const lang = document.documentElement.lang || 'en';
  if (days < 7) return new Intl.DateTimeFormat(lang, { weekday: 'short' }).format(d);
  return new Intl.DateTimeFormat(lang, { day: 'numeric', month: 'short' }).format(d);
}

/** What a chat drew on, as its second line says it ("from Recipes", "6 photos", "with Web"). */
export function chatDrew(drew) {
  if (!drew || typeof drew !== 'object') return '';
  if (drew.photos) {
    const n = Number(drew.photos);
    return n === 1 ? t('kibc.drew_photo', '1 photo') : t('kibc.drew_photos', '{many} photos', { many: n });
  }
  if (drew.from) return t('kibc.drew_from', 'from {name}', { name: drew.from });
  if (drew.web) return t('kibc.drew_web', 'with Web');
  if (drew.nas) return t('kibc.drew_nas', 'about this Kiboto');
  return '';
}

const _rowIco = {
  rename:
    '<svg class="kibi" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16z"/></svg>',
  del: '<svg class="kibi" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/></svg>',
};

/** One chat in My chats. */
function _chatRowHtml(c) {
  const isActive = c.id === _activeConversationId;
  const title = shownTitle(c.title);
  const sub = [chatWhen(c.updated_at || c.created_at), chatDrew(c.meta?.drew)].filter(Boolean).join(' · ');
  const act = (cls, key, words, icon) =>
    `<button type="button" class="kibc-row-act ${cls}" data-conv-id="${escapeHtml(c.id)}" title="${escapeHtml(t(key, words))}" aria-label="${escapeHtml(t(key, words))}">${icon}</button>`;
  // the row opens the chat by its own button; Rename and Delete sit beside it, not inside it, so a
  // screen reader names each and reaches them (A11-UX-12: a role=button row hid its buttons)
  return `<div class="ai-thread-item ${isActive ? 'active' : ''}" data-conv-id="${escapeHtml(c.id)}">
      <button type="button" class="kibc-row-words kibc-row-open"${isActive ? ' aria-current="true"' : ''}><span class="ai-thread-title-text">${escapeHtml(title)}</span><span class="kibc-row-sub">${escapeHtml(sub)}</span></button>
      <span class="ai-thread-actions">
        ${act('btn-ai-thread-rename', 'mgmt.wallpaper_rename', 'Rename', _rowIco.rename)}
        ${act('btn-ai-thread-del', 'vm.delete', 'Delete', _rowIco.del)}
      </span>
    </div>`;
}

/** The person's chats, as a list for code that acts on the open one. */
export function activeChat() {
  const c = _aiConversations.find((x) => x.id === _activeConversationId);
  return _activeConversationId
    ? { id: _activeConversationId, title: c?.title || _activeConversationTitle, pinned: Boolean(c?.is_pinned) }
    : null;
}

export async function fetchAndRenderAiConversations(searchQuery = '') {
  const listContainer = document.getElementById('ai-chat-threads-list');
  const countBadge = document.getElementById('ai-chat-thread-count');
  if (!listContainer) return;

  try {
    const res = await api.get('/api/ai/conversations', searchQuery ? { search: searchQuery } : {});
    const convs = res && res.conversations ? res.conversations : [];
    _aiConversations = convs;

    if (countBadge) {
      countBadge.textContent = t('ai.chat_count', '{count, plural, one {# chat} other {# chats}}', {
        count: convs.length,
      });
    }

    if (convs.length === 0) {
      listContainer.innerHTML = `<div class="ai-empty-threads">${escapeHtml(t('ai.no_chats', 'No conversations yet'))}</div>`;
      KibotoEventBus.emit('kib:chat', { id: _activeConversationId });
      return;
    }

    const groups = _groupConversationsChronologically(convs);
    const group = (key, words, items) =>
      items.length
        ? `<div class="ai-thread-group-header">${escapeHtml(t(key, words))}</div>${items.map(_chatRowHtml).join('')}`
        : '';
    listContainer.innerHTML =
      group('ai.pinned', 'Pinned', groups.pinned) +
      group('kibc.this_week', 'This week', groups.week) +
      group('kibc.earlier', 'Earlier', groups.earlier);

    listContainer.querySelectorAll('.ai-thread-item').forEach((item) => {
      const cid = /** @type {HTMLElement} */ (item).dataset.convId;
      const open = () => {
        selectAiConversation(cid);
        // on a phone the list covers the chat: close it once a conversation is picked
        const sidebar = document.getElementById('ai-chat-sidebar');
        if (document.body.classList.contains('phone-shell') && sidebar && !sidebar.classList.contains('collapsed'))
          toggleAiSidebar();
      };
      // a tap anywhere on the row but its two actions opens it (Enter and Space: its button)
      item.addEventListener('click', (e) => {
        if (/** @type {HTMLElement} */ (e.target).closest('.ai-thread-actions')) return;
        open();
      });
    });

    listContainer.querySelectorAll('.btn-ai-thread-rename').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        renameAiConversation(/** @type {HTMLElement} */ (btn).dataset.convId);
      });
    });

    listContainer.querySelectorAll('.btn-ai-thread-del').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        deleteAiConversation(/** @type {HTMLElement} */ (btn).dataset.convId);
      });
    });

    if (!_activeConversationId && convs.length > 0) {
      selectAiConversation(convs[0].id);
    } else KibotoEventBus.emit('kib:chat', { id: _activeConversationId });
  } catch (err) {
    console.debug('[Kib] Failed loading conversations:', err);
    // this machine can't open its data key now: why, in place of an empty list
    if (/** @type {any} */ (err)?.error === 'data_key')
      listContainer.innerHTML = html`<div class="ai-empty-threads">${/** @type {Error} */ (err).message}</div>`;
  }
}

export async function selectAiConversation(convId) {
  if (!convId) return;
  if (_aiActiveAbortController) {
    _aiActiveAbortController.abort();
    _aiActiveAbortController = null;
  }
  if (convId !== _activeConversationId) _aiWebStart();
  _activeConversationId = convId;

  document.querySelectorAll('.ai-thread-item').forEach((el) => {
    const on = el.dataset.convId === convId;
    el.classList.toggle('active', on);
    const open = el.querySelector('.kibc-row-open'); // the open chat is the current one (A11-UX-12)
    if (on) open?.setAttribute('aria-current', 'true');
    else open?.removeAttribute('aria-current');
  });

  const listEl = document.getElementById('ai-chat-messages-list');
  const titleEl = document.getElementById('ai-chat-active-title');

  try {
    const res = await api.get(`/api/ai/conversations/${convId}`);
    if (!res || !res.conversation) return;
    const conv = res.conversation;
    _activeConversationTitle = conv.title || 'New Conversation';
    putTitle(titleEl, _activeConversationTitle);

    if (!listEl) return;
    listEl.innerHTML = '';
    _aiChatHistory = [];

    const msgs = conv.messages || [];
    msgs.forEach((m) => {
      _aiChatHistory.push({ role: m.role, content: m.content });
      if (m.role === 'user') {
        const userMsgEl = userBubble(m.content);
        userMsgEl.dataset.convId = convId;
        listEl.appendChild(userMsgEl);
      } else if (m.role === 'assistant') {
        const botMsgEl = document.createElement('div');
        botMsgEl.className = 'ai-chat-msg ai-chat-msg-assistant';
        botMsgEl.dataset.convId = convId;
        const modelName = m.telemetry?.active_model || conv.model || '—';
        botMsgEl.innerHTML = _buildAiAssistantMessageHtml(
          {
            reply: m.content,
            llm_telemetry: m.telemetry,
            tools_called: m.tools_called,
            web_sources: m.web_sources,
            citations: m.citations,
            photos: m.photos,
          },
          modelName
        );
        listEl.appendChild(botMsgEl);
      }
    });

    showMarks(listEl, conv.meta?.marks);
    listEl.scrollTop = listEl.scrollHeight;
    KibotoEventBus.emit('kib:chat', { id: convId });
  } catch (err) {
    console.debug('[Kib] Failed selecting conversation:', err);
  }
}

export async function createNewAiConversation() {
  if (_aiActiveAbortController) {
    _aiActiveAbortController.abort();
    _aiActiveAbortController = null;
  }
  try {
    const res = await api.post('/api/ai/conversations', { title: 'New Conversation' });
    if (res && res.conversation) {
      _aiWebStart();
      _activeConversationId = res.conversation.id;
      _activeConversationTitle = res.conversation.title || 'New Conversation';
      const titleEl = document.getElementById('ai-chat-active-title');
      putTitle(titleEl, _activeConversationTitle);
      const listEl = document.getElementById('ai-chat-messages-list');
      if (listEl) listEl.innerHTML = '';
      _aiChatHistory = [];
      await fetchAndRenderAiConversations();
      const inputEl = document.getElementById('ai-chat-input');
      if (inputEl) inputEl.focus();
    }
  } catch (err) {
    showToast(
      t('toast.could_not_start_new_chat', 'Could not start new chat: {error}', { error: err.message }),
      'error'
    );
  }
}

export async function renameAiConversation(convId, customTitle = null) {
  const targetId = convId || _activeConversationId;
  if (!targetId) return;

  let currentTitle = _activeConversationTitle;
  const match = _aiConversations.find((c) => c.id === targetId);
  if (match && match.title) currentTitle = match.title;

  const performRename = async (titleToSet) => {
    if (!titleToSet || !titleToSet.trim()) return;
    try {
      await api.patch(`/api/ai/conversations/${targetId}`, { title: titleToSet.trim() });
      if (targetId === _activeConversationId) {
        _activeConversationTitle = titleToSet.trim();
        const titleEl = document.getElementById('ai-chat-active-title');
        putTitle(titleEl, _activeConversationTitle);
      }
      await fetchAndRenderAiConversations();
      showToast(t('ai.chat_renamed', 'Conversation renamed.'), 'success');
    } catch (err) {
      showToast(t('toast.rename_failed', 'Rename failed: {error}', { error: err.message }), 'error');
    }
  };

  if (customTitle !== null) {
    await performRename(customTitle);
    return;
  }

  showPromptToast(
    t('ai.rename_chat', 'Rename chat'),
    t('ai.rename_chat_prompt', 'Enter a new title for this conversation:'),
    shownTitle(currentTitle), // a new chat's box says its name in the person's language (A11-UX-23)
    async (val) => {
      await performRename(val);
    },
    null,
    {
      okText: t('common.save', 'Save'),
      cancelText: t('common.cancel', 'Cancel'),
      icon: '✏️',
    }
  );
}

export async function deleteAiConversation(convId) {
  const targetId = convId || _activeConversationId;
  if (!targetId) return;

  showConfirmToast(
    t('ai.delete_chat', 'Delete chat'),
    t('ai.confirm_delete_chat', 'Are you sure you want to delete this conversation?'),
    async () => {
      try {
        await api.delete(`/api/ai/conversations/${targetId}`);
        showToast(t('ai.chat_deleted', 'Conversation deleted.'), 'success');
        if (targetId === _activeConversationId) {
          _activeConversationId = null;
          _activeConversationTitle = 'New Conversation';
          const titleEl = document.getElementById('ai-chat-active-title');
          if (titleEl) titleEl.textContent = t('ui.new_conversation', 'New Conversation');
          const listEl = document.getElementById('ai-chat-messages-list');
          if (listEl) listEl.innerHTML = '';
          _aiChatHistory = [];
        }
        await fetchAndRenderAiConversations();
        if (!_activeConversationId && _aiConversations.length > 0) {
          selectAiConversation(_aiConversations[0].id);
        } else if (!_activeConversationId) {
          await createNewAiConversation();
        }
      } catch (err) {
        showToast(t('toast.delete_failed', 'Delete failed: {error}', { error: err.message }), 'error');
      }
    }
  );
}

export async function clearAllAiConversations() {
  showConfirmToast(
    t('ai.clear_all', 'Clear all'),
    t('ai.confirm_clear_all', 'Are you sure you want to delete all conversation history?'),
    async () => {
      try {
        await api.delete('/api/ai/conversations');
        _activeConversationId = null;
        _activeConversationTitle = 'New Conversation';
        _aiConversations = [];
        _aiChatHistory = [];
        const listEl = document.getElementById('ai-chat-messages-list');
        if (listEl) listEl.innerHTML = '';
        showToast(t('ai.all_cleared', 'All conversations cleared.'), 'success');
        await createNewAiConversation();
      } catch (err) {
        showToast(t('toast.clear_all_failed', 'Clear all failed: {error}', { error: err.message }), 'error');
      }
    }
  );
}

export async function exportActiveAiThread(format = 'markdown') {
  if (!_activeConversationId) {
    showToast(t('ai.no_active_conversation', 'No active conversation to export.'), 'warn');
    return;
  }
  try {
    const res = await api.get(`/api/ai/conversations/${_activeConversationId}`);
    if (!res || !res.conversation) return;
    const conv = res.conversation;
    const title = conv.title || 'Conversation';
    const dateStr = formatDateTime(conv.created_at || Date.now());

    let content = '';
    let mimeType = 'text/plain';
    let ext = 'txt';

    if (format === 'markdown') {
      mimeType = 'text/markdown';
      ext = 'md';
      content = `# ${title}\n*Exported from Kib on ${dateStr}*\n\n---\n\n`;
      (conv.messages || []).forEach((m) => {
        if (m.role === 'user') {
          content += `### 🧑 User:\n${m.content}\n\n`;
        } else if (m.role === 'assistant') {
          content += `### 🤖 Kib:\n${m.content}\n\n`;
        }
      });
    } else {
      mimeType = 'application/json';
      ext = 'json';
      content = JSON.stringify(conv, null, 2);
    }

    const blob = new Blob([content], { type: mimeType });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    const cleanFileName =
      title
        .toLowerCase()
        .replace(/[^a-z0-9_-]/g, '_')
        .slice(0, 40) || 'chat';
    a.download = `kib_${cleanFileName}.${ext}`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);

    showToast(
      t('toast.exported_conversation_as', 'Exported conversation as {ext}', { ext: ext.toUpperCase() }),
      'success'
    );
  } catch (err) {
    showToast(t('toast.export_failed', 'Export failed: {error}', { error: err.message }), 'error');
  }
}

export function toggleAiSidebar() {
  const sidebar = document.getElementById('ai-chat-sidebar');
  const openBtn = document.getElementById('btn-ai-chat-sidebar-open');
  if (!sidebar) return;
  const isCollapsed = sidebar.classList.toggle('collapsed');
  if (openBtn) {
    openBtn.style.display = isCollapsed ? 'flex' : 'none';
  }
  try {
    localStorage.setItem('kiboto_ai_sidebar_collapsed', isCollapsed ? '1' : '0');
  } catch (_) {}
}

export function initAiConversationControls() {
  const btnNew = document.getElementById('btn-ai-chat-new');
  if (btnNew && !btnNew.dataset.bound) {
    btnNew.dataset.bound = '1';
    btnNew.addEventListener('click', () => createNewAiConversation());
  }

  const btnToggle = document.getElementById('btn-ai-chat-sidebar-toggle');
  if (btnToggle && !btnToggle.dataset.bound) {
    btnToggle.dataset.bound = '1';
    btnToggle.addEventListener('click', () => toggleAiSidebar());
  }

  const btnOpen = document.getElementById('btn-ai-chat-sidebar-open');
  if (btnOpen && !btnOpen.dataset.bound) {
    btnOpen.dataset.bound = '1';
    btnOpen.addEventListener('click', () => toggleAiSidebar());
  }

  const searchInput = /** @type {HTMLInputElement} */ (document.getElementById('ai-chat-search-input'));
  if (searchInput && !searchInput.dataset.bound) {
    searchInput.dataset.bound = '1';
    let debounceTimer = null;
    searchInput.addEventListener('input', () => {
      clearTimeout(debounceTimer);
      debounceTimer = setTimeout(() => {
        fetchAndRenderAiConversations(searchInput.value.trim());
      }, 200);
    });
  }

  const btnClearAll = document.getElementById('btn-ai-chat-clear-all');
  if (btnClearAll && !btnClearAll.dataset.bound) {
    btnClearAll.dataset.bound = '1';
    btnClearAll.addEventListener('click', () => clearAllAiConversations());
  }

  const btnRename = document.getElementById('btn-ai-chat-rename');
  if (btnRename && !btnRename.dataset.bound) {
    btnRename.dataset.bound = '1';
    btnRename.addEventListener('click', () => renameAiConversation(_activeConversationId));
  }

  const titleEl = document.getElementById('ai-chat-active-title');
  if (titleEl && !_activeConversationId) titleEl.textContent = shownTitle(_activeConversationTitle);
  if (titleEl && !titleEl.dataset.bound) {
    titleEl.dataset.bound = '1';
    titleEl.addEventListener('dblclick', () => renameAiConversation(_activeConversationId));
  }

  const exportToggle = document.getElementById('btn-ai-chat-export-toggle');
  const exportMenu = document.getElementById('ai-chat-export-menu');
  if (exportToggle && exportMenu && !exportToggle.dataset.bound) {
    exportToggle.dataset.bound = '1';
    exportToggle.addEventListener('click', (e) => {
      e.stopPropagation();
      exportMenu.style.display = exportMenu.style.display === 'none' ? 'block' : 'none';
    });
    document.addEventListener('click', (e) => {
      if (
        !(/** @type {HTMLElement} */ (e.target).closest('#ai-chat-export-menu')) &&
        !(/** @type {HTMLElement} */ (e.target).closest('#btn-ai-chat-export-toggle'))
      ) {
        exportMenu.style.display = 'none';
      }
    });
  }

  const btnExportMd = document.getElementById('btn-ai-chat-export-md');
  if (btnExportMd && !btnExportMd.dataset.bound) {
    btnExportMd.dataset.bound = '1';
    btnExportMd.addEventListener('click', () => {
      if (exportMenu) exportMenu.style.display = 'none';
      exportActiveAiThread('markdown');
    });
  }

  const btnExportJson = document.getElementById('btn-ai-chat-export-json');
  if (btnExportJson && !btnExportJson.dataset.bound) {
    btnExportJson.dataset.bound = '1';
    btnExportJson.addEventListener('click', () => {
      if (exportMenu) exportMenu.style.display = 'none';
      exportActiveAiThread('json');
    });
  }

  try {
    // On a phone the list starts closed: open, it covers the chat (56-phone.css). On a desktop My
    // chats is always beside the chat (kibcv-a), so a closed list kept from before is not used there.
    if (document.body.classList.contains('phone-shell')) {
      const sidebar = document.getElementById('ai-chat-sidebar');
      if (sidebar) sidebar.classList.add('collapsed');
      if (btnOpen) btnOpen.style.display = 'flex';
    }
  } catch (_) {}

  fetchAndRenderAiConversations().catch(() => {});
}

let _aiChatHistory = [];

export function isAiThinkingModel(modelName) {
  const m = String(modelName || '').toLowerCase();
  return (
    m.includes('r1') ||
    m.includes('qwq') ||
    m.includes('reason') ||
    m.includes('thinking') ||
    m.includes('saluki') ||
    m.includes('cot') ||
    m.includes('deepseek')
  );
}

// One citation style: [n] points at a web source when the answer has any, else at a document.
// Known numbers become chips that open the source; numbers with no source are dropped.
function _citationChip(n, sources) {
  const web = (sources && sources.webSources) || [];
  const docs = (sources && sources.citations) || [];
  if (web.length) {
    const ws = web[n - 1];
    if (!ws || !/^https?:\/\//i.test(String(ws.url || ''))) return '';
    const wTitle = String(ws.title || ws.url);
    const wSnippet = String(ws.snippet || ws.excerpt || '')
      .trim()
      .slice(0, 220);
    return `<span class="ai-cite-wrap"><a class="ai-citation-inline-pill" href="${escapeHtml(ws.url)}" target="_blank" rel="noopener noreferrer" title="${escapeHtml(wTitle)}">[${n}]</a><span class="ai-cite-popover" role="tooltip"><span class="ai-cite-pop-head"><span class="ai-cite-pop-num">[${n}]</span><span class="ai-cite-pop-title">${escapeHtml(wTitle)}</span></span>${wSnippet ? `<span class="ai-cite-pop-excerpt">${escapeHtml(wSnippet)}</span>` : ''}<span class="ai-cite-pop-hint">${escapeHtml(ws.url)}</span></span></span>`;
  }
  if (docs.length) {
    const c = docs[n - 1];
    if (!c) return '';
    const path = c.path || c.file_path || '';
    const name = c.name || (path ? path.split('/').pop() : 'Document');
    const title = String(c.title || name);
    const excerpt = String(c.excerpt || c.snippet || c.text || '')
      .trim()
      .slice(0, 220);
    const rawPage = Number(c.page ?? c.page_number ?? c.page_num ?? 0);
    const page = Number.isFinite(rawPage) && rawPage > 0 ? Math.floor(rawPage) : 0;
    const pageAttr = page > 0 ? ` data-page="${page}"` : '';
    const pageBadge =
      page > 0
        ? `<span class="ai-cite-pop-page">${escapeHtml(t('kibc.page_short', 'p. {page}', { page }))}</span>`
        : '';
    const tip = page > 0 ? `${title} · ${t('kibc.page_short', 'p. {page}', { page })}` : title;
    return `<span class="ai-cite-wrap"><button type="button" class="ai-citation-inline-pill" data-action="open-file-preview" data-path="${escapeHtml(path)}" data-name="${escapeHtml(name)}"${pageAttr} data-cite-index="${n}" title="${escapeHtml(tip)}" aria-label="${escapeHtml(t('kibc.open_citation', 'Open source [{n}]: {name}', { n, name: title }))}">[${n}]</button><span class="ai-cite-popover" role="tooltip"><span class="ai-cite-pop-head"><span class="ai-cite-pop-num">[${n}]</span><span class="ai-cite-pop-title">${escapeHtml(title)}</span>${pageBadge}</span>${excerpt ? `<span class="ai-cite-pop-excerpt">${escapeHtml(excerpt)}</span>` : ''}<span class="ai-cite-pop-hint">${escapeHtml(t('kibc.click_open_preview', 'Click to preview'))}</span></span></span>`;
  }
  return `<span class="ai-citation-inline-pill is-static">[${n}]</span>`;
}

export function _formatChatMarkdown(rawText, sources = null) {
  let text = String(rawText || '').replace(/\[(?:doc(?:ument)?|source)\s*(\d+)\]/gi, '[$1]');
  // Strip out any trailing verbose "Verified Web Sources" section
  text = text.replace(/#{2,4}\s*🌐?\s*Verified\s+Web\s+Sources[\s\S]*$/i, '').trim();
  // Strip out duplicate trailing text-based "Sources:\n[1] … \n[2] …" list
  text = text
    .replace(/(?:\r?\n)+\s*(?:\*\*)?Sources:?(?:\*\*)?\s*(?:\r?\n)+(?:\s*\[\d+\][^\n]*(?:\n|$))+$/i, '')
    .trim();

  // Extract <think>...</think> if present
  let thoughtHtml = '';
  const thinkMatch = text.match(/<think>([\s\S]*?)<\/think>/i);
  if (thinkMatch) {
    const thoughtContent = escapeHtml(thinkMatch[1].trim());
    text = text.replace(/<think>[\s\S]*?<\/think>/i, '').trim();
    thoughtHtml = `
      <details class="ai-thought-disclosure" style="margin: 4px 0 10px; border-radius: 8px; background: rgba(var(--c-primary-rgb), 0.08); border: 1px solid rgba(var(--c-primary-rgb), 0.28); padding: 7px 10px; font-size: var(--kb-fs-xs);">
        <summary class="aimd-row-bold">
          <span>🧠 ${t('aiq.thoughts', 'Thought process')}</span>
          <span class="aimd-xs-muted">${t('aiq.thoughts_hint', '(click to view chain of thought)')}</span>
        </summary>
        <div style="margin-top: 8px; padding-top: 8px; border-top: 1px solid rgba(var(--c-primary-rgb), 0.2); color: var(--kb-text-soft); font-size: var(--kb-fs-xs); line-height: 1.5; font-style: italic;">
          ${thoughtContent.replace(/\n/g, '<br/>')}
        </div>
      </details>
    `;
    if (!text.trim()) {
      text = '*(Thought process completed. No concluding response was emitted by the model.)*';
    }
  }

  // Protect fenced code blocks, inline code, and markdown links with placeholders until after
  // markdown, [n] citation, and <br/> transformations so code content like items[1] is never corrupted.
  const codeBlocks = [];
  text = text.replace(/```([a-zA-Z0-9_-]*)\r?\n([\s\S]*?)```/g, (match, lang, code) => {
    const idx = codeBlocks.length;
    const cleanLang = (lang || 'code').trim();
    codeBlocks.push({
      lang: cleanLang,
      code: code.trim(),
    });
    return `\u0000CODEBLOCK${idx}\u0000`;
  });

  const escaped = escapeHtml(text);
  const inlineCodes = [];
  const mdLinks = [];

  const withPlaceholders = escaped
    .replace(/`([^`]+)`/g, (_m, code) => {
      const idx = inlineCodes.length;
      inlineCodes.push(
        `<code style="background:var(--lt-b-00000061, rgba(0,0,0,0.38)); padding:1px 5px; border-radius:4px; color:var(--lt-t-c8f3ecff, #c8f3ec); font-family:monospace; font-size:var(--kb-fs-xs);">${code}</code>`
      );
      return `\u0000INLINECODE${idx}\u0000`;
    })
    .replace(/\[((?:[^[\]]|\[[^\]]*\])+)\]\((https?:\/\/[^\s)]+)\)/g, (_m, label, url) => {
      const idx = mdLinks.length;
      mdLinks.push(`<a class="aimd-accent" href="${url}" target="_blank" rel="noopener noreferrer">${label} ↗</a>`);
      return `\u0000MDLINK${idx}\u0000`;
    });

  const formatted = withPlaceholders
    .replace(
      /^####\s+(.+)$/gm,
      '<div style="font-size:var(--kb-fs-xs); font-weight:800; color:var(--lt-t-93e6d9ff, #93e6d9); margin:8px 0 3px;">$1</div>'
    )
    .replace(/^###\s+(.+)$/gm, '<div class="aimd-xs-bold-accent">$1</div>')
    .replace(
      /^&gt;\s?(.*)$/gm,
      '<div style="border-left:2px solid rgba(var(--c-primary-rgb), 0.55); padding-left:8px; margin:3px 0; color:var(--kb-text-soft); font-size:var(--kb-fs-xs); background:rgba(var(--c-primary-rgb), 0.07); border-radius:0 4px 4px 0;">$1</div>'
    )
    .replace(
      /^[-*]\s+(.+)$/gm,
      '<div class="aimd-row-2"><span class="aimd-xs-accent">•</span><div class="aimd-grow">$1</div></div>'
    )
    .replace(
      /^(\d+)\.\s+(.+)$/gm,
      '<div class="aimd-row-2"><span class="aimd-xs-bold">$1.</span><div class="aimd-grow">$2</div></div>'
    )
    .replace(/\*\*(.+?)\*\*/g, '<strong class="aimd-strong">$1</strong>')
    .replace(/\[\^(\d+):\s*([^#\]]+)(?:#L?(\d+))?\]/g, (match, idx, path, line) => {
      const escP = escapeHtml(path.trim());
      const escN = escapeHtml(path.trim().split('/').pop() || 'File');
      const lineStr = line ? ` (L${line})` : '';
      return `<button type="button" class="ai-citation-inline-pill" data-action="open-file-preview" data-path="${escP}" data-name="${escN}" style="display:inline-flex; align-items:center; gap:3px; background:rgba(79,216,196,0.15); border:1px solid rgba(79,216,196,0.38); border-radius:999px; padding:1px 7px; color:var(--lt-t-93e6d9ff, #93e6d9); font-size:var(--kb-fs-xs); font-weight:700; cursor:pointer; vertical-align:baseline; margin:0 2px;"><span>📄 [${idx}] ${escN}${lineStr}</span><span class="aimd-xs">👁️</span></button>`;
    })
    .replace(/\[(\d+)\](?!\()/g, (m, n) => _citationChip(Number(n), sources))
    .replace(/\n\n+/g, '<div class="aimd-size"></div>')
    .replace(/\n/g, '<br/>')
    .replace(/\u0000MDLINK(\d+)\u0000/g, (_m, i) => mdLinks[parseInt(i, 10)] || '')
    .replace(/\u0000INLINECODE(\d+)\u0000/g, (_m, i) => inlineCodes[parseInt(i, 10)] || '')
    .replace(/\u0000CODEBLOCK(\d+)\u0000/g, (match, idxStr) => {
      const item = codeBlocks[parseInt(idxStr, 10)];
      if (!item) return match;
      const escapedCode = escapeHtml(item.code);
      const isComposeYaml =
        item.lang === 'yaml' ||
        item.lang === 'yml' ||
        item.lang === 'compose' ||
        item.lang === 'docker-compose' ||
        (item.code.includes('services:') &&
          (item.code.includes('image:') || item.code.includes('build:') || item.code.includes('ports:')));

      const deployBtnHtml = isComposeYaml
        ? `<button type="button" class="btn-deploy-stack-code" data-action="deploy-compose-code" style="background: rgba(16, 185, 129, 0.22); border: 1px solid rgba(52, 211, 153, 0.45); border-radius: 4px; color: var(--lt-t-6ee7b7ff, #6ee7b7); font-size: var(--kb-fs-xs); font-weight: 700; padding: 2px 8px; cursor: pointer; display: inline-flex; align-items: center; gap: 4px; margin-right: 6px;">🚀 ${t('aiq.deploy', 'Deploy stack')}</button>`
        : '';

      return `<div class="ai-chat-code-block" style="margin: 8px 0; border-radius: 8px; background: var(--lt-b-050b0ce0, rgba(5, 11, 12, 0.88)); border: 1px solid rgba(79, 216, 196, 0.3); overflow: hidden;">
      <div style="display: flex; justify-content: space-between; align-items: center; padding: 4px 10px; background: var(--lt-b-0e1c1ef2, rgba(14, 28, 30, 0.95)); border-bottom: 1px solid var(--kb-line-8); font-size: var(--kb-fs-xs); color: var(--kb-text-muted); font-family: monospace;">
        <span style="font-weight: 700; color: var(--lt-t-93e6d9ff, #93e6d9);">${escapeHtml(item.lang)}</span>
        <div class="aimd-row">
          ${deployBtnHtml}
          <button type="button" class="btn-copy-code aimd-xs-soft-box" data-action="copy-code" title="${escapeHtml(t('kibc.copy_code', 'Copy code'))}" aria-label="${escapeHtml(t('kibc.copy_code', 'Copy code'))}">${escapeHtml(t('catalog.copy', 'Copy'))}</button>
        </div>
      </div>
      <pre class="aimd-xs-mono"><code>${escapedCode}</code></pre>
    </div>`;
    });

  return (thoughtHtml ? thoughtHtml : '') + formatted;
}

export async function deployComposeStackSnippet(yamlCode) {
  if (!yamlCode) return;
  let deducedName = 'copilot-stack';
  const matchContainer = yamlCode.match(/container_name:\s*([a-zA-Z0-9_-]+)/);
  if (matchContainer && matchContainer[1]) {
    deducedName = matchContainer[1];
  } else {
    const matchService = yamlCode.match(/services:\s*\r?\n\s+([a-zA-Z0-9_-]+):/);
    if (matchService && matchService[1]) {
      deducedName = matchService[1];
    }
  }
  const { openStackModal } = await import('../stack-modal.js');
  openStackModal(deducedName, yamlCode);
  showToast(t('docker.stack_template_loaded', 'Stack template loaded into the Compose editor.'), 'success');
}

if (typeof window !== 'undefined') {
  window.deployComposeStackSnippet = deployComposeStackSnippet;
}

export function clearAiChatHistory() {
  _aiChatHistory = [];
  _aiWebStart();
  const listEl = document.getElementById('ai-chat-messages-list');
  if (!listEl) return;
  listEl.innerHTML = '';
}

/** Stops the answer being generated; the server stops the model when the stream closes (AI-12). */
export function stopAiChatGeneration() {
  if (!_aiActiveAbortController) return false;
  _aiStopRequested = true;
  _aiActiveAbortController.abort();
  _aiActiveAbortController = null;
  return true;
}

// "Ask Kib about this" (missing feature 6): the file or folder the next questions are about
let _aiFocus = null;
/** @type {'files' | 'notes' | 'papers' | 'calendar' | 'contacts' | null} */
let _aiScope = null;

export function setAiChatScope(scope) {
  const valid = new Set(['files', 'notes', 'papers', 'calendar', 'contacts']);
  const next =
    scope && valid.has(String(scope).toLowerCase()) ? /** @type {any} */ (String(scope).toLowerCase()) : null;
  _aiScope = _aiScope === next ? null : next;
  _syncAiScopeUi();
}

export function getAiChatScope() {
  return _aiScope;
}

function _syncAiScopeUi() {
  const bar = document.getElementById('ai-chat-scope-bar');
  if (!bar) return;
  bar.querySelectorAll('[data-ai-scope]').forEach((btn) => {
    const val = btn.getAttribute('data-ai-scope');
    const active = Boolean(_aiScope && val === _aiScope);
    btn.classList.toggle('is-active', active);
    btn.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
}

function _initAiScopeAndDrop() {
  const bar = document.getElementById('ai-chat-scope-bar');
  if (bar && !bar.dataset.bound) {
    bar.dataset.bound = '1';
    bar.addEventListener('click', (e) => {
      const btn = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-ai-scope]'));
      if (btn) {
        setAiChatScope(btn.getAttribute('data-ai-scope'));
        document.getElementById('ai-chat-input')?.focus();
      }
    });
  }
  const attachBtn = document.getElementById('btn-ai-chat-attach');
  if (attachBtn && !attachBtn.dataset.bound) {
    attachBtn.dataset.bound = '1';
    attachBtn.addEventListener('click', () => {
      const picker = /** @type {any} */ (window).openNasFilePicker;
      if (typeof picker === 'function') {
        picker((pickedPath) => {
          if (pickedPath) {
            const name = String(pickedPath).split('/').filter(Boolean).pop() || String(pickedPath);
            setAiChatFocus(String(pickedPath), name);
          }
        });
        return;
      }
      const entered = window.prompt(
        t('kibc.attach_prompt', 'Enter a NAS file or folder path (e.g. /Documents/manual.pdf):'),
        _aiFocus?.path || ''
      );
      if (entered && entered.trim()) {
        const clean = entered.trim();
        const name = clean.split('/').filter(Boolean).pop() || clean;
        setAiChatFocus(clean, name);
      }
    });
  }
  const menu = document.getElementById('ai-chat-mention-menu');
  const input = /** @type {HTMLTextAreaElement | HTMLInputElement | null} */ (document.getElementById('ai-chat-input'));
  if (menu && input && !menu.dataset.bound) {
    menu.dataset.bound = '1';
    input.addEventListener('input', () => {
      const v = String(input.value || '');
      const m = /(?:^|\s)@([a-z]*)$/i.exec(v);
      if (!m) {
        menu.hidden = true;
        return;
      }
      const prefix = m[1].toLowerCase();
      let visible = 0;
      menu.querySelectorAll('[data-ai-mention]').forEach((opt) => {
        const key = String(opt.getAttribute('data-ai-mention') || '');
        const match = !prefix || key.startsWith(prefix);
        /** @type {HTMLElement} */ (opt).hidden = !match;
        if (match) visible += 1;
      });
      menu.hidden = visible === 0;
    });
    menu.addEventListener('click', (e) => {
      const opt = /** @type {HTMLElement | null} */ (
        /** @type {HTMLElement} */ (e.target).closest('[data-ai-mention]')
      );
      if (!opt) return;
      const key = String(opt.getAttribute('data-ai-mention') || '');
      if (key) {
        _aiScope = /** @type {any} */ (key);
        _syncAiScopeUi();
        input.value = String(input.value || '')
          .replace(/(?:^|\s)@[a-z]*$/i, ' ')
          .trimStart();
        menu.hidden = true;
        input.focus();
      }
    });
  }
  const dropZone = document.getElementById('ai-chat-composer-drop') || input?.closest('.kibc-composer');
  if (dropZone && !dropZone.dataset.dropBound) {
    dropZone.dataset.dropBound = '1';
    dropZone.addEventListener('dragover', (e) => {
      e.preventDefault();
      dropZone.classList.add('is-drop-target');
    });
    dropZone.addEventListener('dragleave', () => {
      dropZone.classList.remove('is-drop-target');
    });
    dropZone.addEventListener('drop', (e) => {
      e.preventDefault();
      dropZone.classList.remove('is-drop-target');
      const dt = e.dataTransfer;
      if (!dt) return;
      const explicitPath = (dt.getData('application/x-kiboto-path') || dt.getData('text/x-kiboto-path') || '').trim();
      const plainText = (dt.getData('text/plain') || '').trim();
      let cleaned = '';
      if (explicitPath && !/[\r\n]/.test(explicitPath) && !explicitPath.includes('://')) {
        cleaned = explicitPath;
      } else if (plainText && plainText.startsWith('/') && !/[\r\n]/.test(plainText) && !plainText.includes('://')) {
        cleaned = plainText;
      }
      if (cleaned) {
        const name = cleaned.split('/').filter(Boolean).pop() || cleaned;
        setAiChatFocus(cleaned, name);
        input?.focus();
      }
    });
  }
  _syncAiScopeUi();
}

export function aiChatFocus() {
  return _aiFocus;
}

export function setAiChatFocus(path, name = '') {
  _aiFocus = path ? { path, name: name || String(path).split('/').pop() } : null;
  const input = document.getElementById('ai-chat-input');
  document.getElementById('ai-chat-focus')?.remove();
  if (!_aiFocus || !input) return;
  const chip = document.createElement('div');
  chip.id = 'ai-chat-focus';
  chip.className = 'ai-chat-focus';
  chip.innerHTML = `<span>${escapeHtml(t('ai.focus_about', 'About {name}', { name: _aiFocus.name }))}</span>
    <button type="button" class="win-btn close-btn" aria-label="${escapeHtml(t('ai.focus_clear', 'Stop asking about this file'))}" data-i18n-aria-label="ai.focus_clear"></button>`;
  chip.querySelector('button').addEventListener('click', () => setAiChatFocus(null));
  (input.closest('div') || input).insertAdjacentElement('beforebegin', chip);
}

/** Opens Ask Kib with a file or folder in focus, optionally prefilling a prompt. */
export function askKibAbout(path, name = '', prompt = '') {
  if (typeof window.openManagementSection === 'function')
    window.openManagementSection('mgmt-sec-ai', 'mgmt-pane-ai-chat');
  setTimeout(() => {
    document.querySelector('.mgmt-inner-tab[data-tab-target="mgmt-pane-ai-chat"]')?.click();
    setAiChatFocus(path, name);
    const input = /** @type {HTMLInputElement | HTMLTextAreaElement | null} */ (
      document.getElementById('ai-chat-input')
    );
    if (input) {
      input.placeholder = t('ai.ask_about_file', 'Ask about {name}…', { name: _aiFocus?.name || '' });
      if (prompt) input.value = String(prompt);
      input.focus();
    }
  }, 350);
}
if (typeof window !== 'undefined') window.askKibAbout = askKibAbout;

/** Rebuilds `_aiChatHistory` from remaining DOM bubbles in `#ai-chat-messages-list`. */
function _syncHistoryFromDom(listEl) {
  if (!listEl) return;
  const rebuilt = [];
  for (const node of listEl.querySelectorAll(':scope > .ai-chat-msg')) {
    if (node.classList.contains('ai-chat-msg-user')) {
      const txt = node.querySelector('.kibc-user-text')?.textContent?.trim() || '';
      if (txt) rebuilt.push({ role: 'user', content: txt });
    } else if (node.classList.contains('ai-chat-msg-assistant')) {
      const body = /** @type {HTMLElement | null} */ (node.querySelector('.ai-chat-reply-body'));
      const txt = String(body?.innerText ?? body?.textContent ?? '').trim();
      if (txt) rebuilt.push({ role: 'assistant', content: txt });
    }
  }
  _aiChatHistory = rebuilt;
}

/** Regenerates an assistant answer by re-running its preceding user prompt. */
export async function regenerateAiMessage(assistantMsgEl) {
  if (!assistantMsgEl) return null;
  if (_aiActiveAbortController) {
    _aiActiveAbortController.abort();
    _aiActiveAbortController = null;
  }
  let userEl = assistantMsgEl.previousElementSibling;
  while (userEl && !userEl.classList.contains('ai-chat-msg-user')) userEl = userEl.previousElementSibling;
  const prompt = userEl?.querySelector('.kibc-user-text')?.textContent?.trim() || '';
  if (!prompt) return null;
  const listEl = assistantMsgEl.parentElement;
  let cur = assistantMsgEl;
  while (cur) {
    const next = cur.nextElementSibling;
    cur.remove();
    cur = next;
  }
  _syncHistoryFromDom(listEl);
  if (_aiChatHistory.length && _aiChatHistory[_aiChatHistory.length - 1].role === 'user') _aiChatHistory.pop();
  return sendAiChatMessage(prompt, { again: true });
}

/** Edits a prior user message and re-submits from that point in the conversation. */
export async function editAndResendAiMessage(userMsgEl, newText) {
  const prompt = String(newText || '').trim();
  if (!userMsgEl || !prompt) return null;
  if (_aiActiveAbortController) {
    _aiActiveAbortController.abort();
    _aiActiveAbortController = null;
  }
  const textEl = userMsgEl.querySelector('.kibc-user-text');
  if (textEl) textEl.textContent = prompt;
  const listEl = userMsgEl.parentElement;
  let cur = userMsgEl.nextElementSibling;
  while (cur) {
    const next = cur.nextElementSibling;
    cur.remove();
    cur = next;
  }
  _syncHistoryFromDom(listEl);
  if (_aiChatHistory.length && _aiChatHistory[_aiChatHistory.length - 1].role === 'user') _aiChatHistory.pop();
  return sendAiChatMessage(prompt, { again: true });
}

/**
 * Kib asks before a web search whose words come from an earlier answer from the files: a card with
 * the exact search text in a field, to send as it is, edit, or cancel.
 * @param {string} query the search text the server proposes
 * @param {{ onSend: (text: string) => unknown, onCancel: () => unknown }} handlers
 */
export function webQueryCard(query, { onSend, onCancel }) {
  const card = document.createElement('div');
  card.className = 'ai-chat-msg ai-web-confirm';
  card.setAttribute('role', 'group');
  const fieldId = `ai-web-q-${Date.now().toString(36)}`;
  card.innerHTML = html`
    <div class="ai-web-confirm-title" id="${fieldId}-t">🌐 ${t('aiweb.title', 'Search the web for this?')}</div>
    <div class="ai-web-confirm-hint">${t('aiweb.hint', 'These words come from an earlier answer or your files. Send them as they are, change them, or cancel.')}</div>
    <label class="ai-web-confirm-label" for="${fieldId}">${t('aiweb.label', 'Search text')}</label>
    <input type="text" id="${fieldId}" class="tz-select-input ai-web-confirm-input" maxlength="300" autocomplete="off">
    <div class="ai-web-confirm-actions">
      <button type="button" class="btn-pill-toggle is-primary is-small" data-aiweb-send>${t('aiweb.send', 'Send')}</button>
      <button type="button" class="btn-pill-toggle is-ghost is-small" data-aiweb-cancel>${t('common.cancel', 'Cancel')}</button>
    </div>`;
  card.setAttribute('aria-labelledby', `${fieldId}-t`);
  const input = /** @type {HTMLInputElement} */ (card.querySelector('input'));
  input.value = query;
  const sendBtn = /** @type {HTMLButtonElement} */ (card.querySelector('[data-aiweb-send]'));
  const say = (text) => {
    card.className = 'ai-chat-msg ai-web-confirm is-done';
    card.textContent = text;
  };
  const send = () => {
    const text = input.value.trim();
    if (!text) return;
    say(t('aiweb.sent', 'Searching the web for: {query}', { query: text }));
    onSend(text);
  };
  sendBtn.addEventListener('click', send);
  input.addEventListener('input', () => {
    sendBtn.disabled = !input.value.trim();
  });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      send();
    }
  });
  card.querySelector('[data-aiweb-cancel]')?.addEventListener('click', () => {
    say(t('aiweb.cancelled', 'Not searched.'));
    onCancel();
  });
  return card;
}

/**
 * @param {string | null} [rawMessage]
 * @param {{ webQuery?: string, again?: boolean }} [opts] webQuery: the search text the person
 *   approved after Kib asked; again: the question is on the screen already
 */
/** An answer as a screen reader says it: its words without the Markdown marks. */
export function spokenAnswer(md) {
  return String(md || '')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/[*_#>`|]+/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}

export async function sendAiChatMessage(rawMessage = null, opts = {}) {
  const inputEl = /** @type {HTMLInputElement} */ (document.getElementById('ai-chat-input'));
  const sendBtn = /** @type {HTMLButtonElement} */ (document.getElementById('btn-ai-chat-send'));
  const listEl = document.getElementById('ai-chat-messages-list');

  const msg = (
    rawMessage !== null && rawMessage !== undefined ? String(rawMessage) : inputEl ? inputEl.value : ''
  ).trim();
  if (!msg) {
    showToast(t('ai.enter_question', 'Type a question first.'), 'warn');
    return null;
  }

  if (_aiActiveAbortController) {
    _aiActiveAbortController.abort();
    _aiActiveAbortController = null;
  }
  const reqId = ++_aiActiveRequestId;
  listEl?.querySelectorAll('.ai-chat-msg-pending').forEach((n) => n.remove());

  if (inputEl) inputEl.value = '';
  // the chat is busy while Kib writes; the finished answer is said once (A11-UX-12), not each word
  listEl?.setAttribute('aria-busy', 'true');
  if (sendBtn) {
    sendBtn.disabled = true;
    sendBtn.classList.add('is-busy');
    sendBtn.setAttribute('aria-label', t('aiq.generating', 'Generating…'));
  }

  // Web search and weather send the question outside the NAS: only when the user turns it on (AI-06).
  const allowWeb = !!(/** @type {HTMLInputElement} */ (document.getElementById('ai-chat-web-toggle'))?.checked);
  const allowTools = true;
  const activeModel = _aiLastActiveModel || '—';
  const isThinking = isAiThinkingModel(activeModel);
  /** @type {HTMLElement | null} */
  let streamBotMsgEl = null;

  if (listEl && !opts.again) {
    listEl.appendChild(userBubble(msg));
  }
  if (listEl) {
    const pendingEl = document.createElement('div');
    pendingEl.className = 'ai-chat-msg ai-chat-msg-pending';
    pendingEl.dataset.isThinking = isThinking ? '1' : '0';
    if (isThinking) {
      pendingEl.innerHTML = `
        <span class="ai-thinking-brain aik-fs15">🧠</span>
        <span style="font-size: var(--kb-fs-xs); font-weight: 700; color: var(--kb-text-accent);">${t('aiq.thinking', 'Thinking')}</span>
        <span class="ai-thinking-dots aik-bold">
          <span class="ai-dot-1">.</span><span class="ai-dot-2">.</span><span class="ai-dot-3">.</span>
        </span>
        <span style="font-size: var(--kb-fs-xs); color: var(--kb-text-accent); margin-left: 6px; padding: 1px 7px; border-radius: 999px; background: rgba(var(--c-primary-rgb), 0.2); border: 1px solid rgba(var(--c-primary-rgb), 0.35);">${escapeHtml(activeModel)}</span>
      `;
    } else {
      pendingEl.innerHTML = `
        <div class="ai-typing-indicator aik-row-8">
          <span class="ai-typing-dot"></span>
          <span class="ai-typing-dot"></span>
          <span class="ai-typing-dot"></span>
        </div>
        <span class="aik-xs-soft-2">${escapeHtml(t('aiq.processing', 'Processing with {model}…', { model: '\u0001' })).replace('\u0001', () => `<strong class="aik-accent-2">${escapeHtml(activeModel)}</strong>`)}</span>
      `;
    }
    listEl.appendChild(pendingEl);
    listEl.scrollTop = listEl.scrollHeight;
  }

  try {
    KibotoEventBus.emit('kib:busy', { busy: true });
    const isTestEnv = window.__forceAiStreamingTest
      ? false
      : typeof vi !== 'undefined' ||
        typeof vitest !== 'undefined' ||
        (typeof process !== 'undefined' && process?.env?.NODE_ENV === 'test') ||
        typeof window === 'undefined' ||
        !window.fetch ||
        !window.ReadableStream;

    let res = null;

    if (isTestEnv) {
      res = await api.post('/api/media/chat', {
        message: msg,
        history: _aiChatHistory.slice(-10),
        allow_web_search: allowWeb,
        allow_nas_tools: allowTools,
        conversation_id: _activeConversationId,
        new_conversation: !_activeConversationId,
        focus_path: _aiFocus?.path || undefined,
        scope: _aiScope || undefined,
        web_query: opts.webQuery || undefined,
      });
      if (res && res.conversation_title && _activeConversationId) {
        _activeConversationTitle = res.conversation_title;
        const titleEl = document.getElementById('ai-chat-active-title');
        putTitle(titleEl, res.conversation_title);
      }
    } else {
      // Production browser runtime: consume SSE stream from /api/media/chat/stream
      let partialReply = '';
      let partialTools = [];
      const stopBtn = document.getElementById('btn-ai-chat-stop');
      _aiStopRequested = false;
      try {
        if (stopBtn) stopBtn.hidden = false;
        const streamHeaders = {
          'Content-Type': 'application/json',
          'Accept': 'text/event-stream',
        };
        const token = auth.getToken();
        if (token) streamHeaders['Authorization'] = `Bearer ${token}`;
        Object.assign(streamHeaders, pageHeaders());

        _aiActiveAbortController = new AbortController();
        const currentConvId = _activeConversationId;
        const currentReqId = reqId;

        const streamRes = await window.fetch('/api/media/chat/stream', {
          method: 'POST',
          headers: streamHeaders,
          body: JSON.stringify({
            message: msg,
            history: _aiChatHistory.slice(-10),
            allow_web_search: allowWeb,
            allow_nas_tools: allowTools,
            conversation_id: currentConvId,
            new_conversation: !currentConvId,
            focus_path: _aiFocus?.path || undefined,
            scope: _aiScope || undefined,
            web_query: opts.webQuery || undefined,
          }),
          signal: _aiActiveAbortController.signal,
        });

        if (!streamRes.ok) {
          throw new Error(`HTTP ${streamRes.status}`);
        }

        const reader = streamRes.body.getReader();
        const decoder = new TextDecoder('utf-8');
        let streamBuffer = '';
        let currentEvent = 'message';
        let donePayload = null;
        let toolsCollected = [];
        let streamedThinking = '';
        let streamedTokens = '';

        streamBotMsgEl = null;
        /** @type {HTMLElement | null} */
        let replyBodyEl = null;
        let thoughtDetailsEl = null;
        let thoughtBodyEl = null;
        /** @type {HTMLElement | null} */
        let toolsTraceEl = null;

        let thoughtShown = 0; // how much of the thinking text is on the page
        let replyDirty = false; // tokens arrived since the reply was last drawn
        const painter = framePainter(() => {
          if (replyDirty && replyBodyEl) replyBodyEl.innerHTML = _formatChatMarkdown(streamedTokens);
          replyDirty = false;
          if (listEl) listEl.scrollTop = listEl.scrollHeight;
        });

        const setupStreamBotEl = () => {
          if (streamBotMsgEl || !listEl) return;
          const pending = listEl.querySelector('.ai-chat-msg-pending');
          if (pending) pending.remove();

          streamBotMsgEl = document.createElement('div');
          streamBotMsgEl.className = 'ai-chat-msg ai-chat-msg-assistant';
          if (currentConvId) streamBotMsgEl.dataset.convId = currentConvId;
          streamBotMsgEl.dataset.activeModel = activeModel;
          streamBotMsgEl.dataset.isStreaming = '1';
          streamBotMsgEl.innerHTML = streamShellHtml();
          listEl.appendChild(streamBotMsgEl);
          toolsTraceEl = streamBotMsgEl.querySelector('.ai-chat-tools-trace');
          replyBodyEl = streamBotMsgEl.querySelector('.ai-chat-reply-body');
          listEl.scrollTop = listEl.scrollHeight;
        };

        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          streamBuffer += decoder.decode(value, { stream: true });
          const lines = streamBuffer.split(/\r?\n/);
          streamBuffer = lines.pop();

          for (const line of lines) {
            const trimmed = line.trim();
            if (!trimmed) {
              currentEvent = 'message';
              continue;
            }
            if (trimmed.startsWith('event:')) {
              currentEvent = trimmed.slice(6).trim();
              continue;
            }
            if (trimmed.startsWith('data:')) {
              const dataStr = trimmed.slice(5).trim();
              let parsed = null;
              try {
                parsed = JSON.parse(dataStr);
              } catch (_) {
                parsed = dataStr;
              }

              if (currentConvId && (_activeConversationId !== currentConvId || _aiActiveRequestId !== currentReqId)) {
                try {
                  reader.cancel();
                } catch (_) {}
                return null;
              }

              if (currentEvent === 'conversation_title') {
                if (parsed?.title && currentConvId === _activeConversationId) {
                  _activeConversationTitle = parsed.title;
                  const titleEl = document.getElementById('ai-chat-active-title');
                  putTitle(titleEl, parsed.title);
                  const tItem = document.querySelector(
                    `.ai-thread-item[data-conv-id="${currentConvId}"] .ai-thread-title-text`
                  );
                  if (tItem) tItem.textContent = parsed.title;
                }
              } else if (currentEvent === 'tool_start') {
                setupStreamBotEl();
                const toolName = parsed?.tool || 'tool';
                if (toolsTraceEl) {
                  const pill = document.createElement('span');
                  pill.className = 'ai-chat-tool-pill ai-chat-tool-running';
                  pill.dataset.toolName = toolName;
                  pill.textContent = t('aiq.running_tool', 'Running {tool}…', { tool: toolName });
                  toolsTraceEl.appendChild(pill);
                }
              } else if (currentEvent === 'tool_done') {
                setupStreamBotEl();
                toolsCollected.push(parsed);
                partialTools = toolsCollected;
                if (toolsTraceEl) {
                  const existingPill = toolsTraceEl.querySelector(
                    `.ai-chat-tool-pill[data-tool-name="${parsed?.tool}"]`
                  );
                  const done = toolPill(parsed || { tool: 'tool' });
                  if (existingPill) existingPill.outerHTML = done;
                  else toolsTraceEl.insertAdjacentHTML('beforeend', done);
                }
              } else if (currentEvent === 'think') {
                setupStreamBotEl();
                const tok = parsed?.token || '';
                streamedThinking += tok;
                if (!thoughtDetailsEl && streamBotMsgEl) {
                  thoughtDetailsEl = document.createElement('details');
                  thoughtDetailsEl.className = 'ai-thought-disclosure';
                  thoughtDetailsEl.open = true;
                  thoughtDetailsEl.innerHTML = `
                    <summary class="aik-row-bold">
                      <span>🧠 ${t('aiq.thoughts', 'Thought process')}</span>
                      <span class="aik-xs-muted-4">${t('aiq.thoughts_live', '(reasoning in real time…)')}</span>
                    </summary>
                    <div class="ai-thought-content"></div>
                  `;
                  if (replyBodyEl) replyBodyEl.parentElement?.insertBefore(thoughtDetailsEl, replyBodyEl);
                  thoughtBodyEl = thoughtDetailsEl.querySelector('.ai-thought-content');
                }
                if (thoughtBodyEl) {
                  // only what is new is added (A11-PERF-9): the whole text was escaped and replaced each time
                  appendLines(thoughtBodyEl, streamedThinking.slice(thoughtShown));
                  thoughtShown = streamedThinking.length;
                }
                painter.queue();
              } else if (currentEvent === 'reset') {
                // The model chose to use tools: what it streamed so far wasn't the answer.
                streamedTokens = '';
                partialReply = '';
                if (replyBodyEl) replyBodyEl.innerHTML = '';
              } else if (currentEvent === 'token') {
                setupStreamBotEl();
                const tok = parsed?.token || '';
                streamedTokens += tok;
                partialReply = streamedTokens;
                replyDirty = true;
                painter.queue(); // drawn once a frame, not once a token (A11-PERF-9)
              } else if (currentEvent === 'done') {
                donePayload = parsed;
              } else if (currentEvent === 'error') {
                throw new Error(parsed?.error || 'Streaming error');
              }
            }
          }
        }

        painter.flush(); // the last tokens are on the page before the answer is drawn whole
        if (donePayload) {
          res = donePayload;
          if (streamBotMsgEl) {
            delete streamBotMsgEl.dataset.isStreaming;
            streamBotMsgEl.innerHTML = _buildAiAssistantMessageHtml(res, activeModel);
          }
        } else if (streamedTokens) {
          res = {
            status: 'ok',
            reply: streamedTokens,
            tools_called: toolsCollected,
            active_model: activeModel,
          };
        }
      } catch (streamErr) {
        if (streamErr && streamErr.name === 'AbortError') {
          // Stopped by the user (or replaced by a newer request): never re-send the question.
          if (!_aiStopRequested) return null;
          res = {
            status: 'ok',
            stopped: true,
            reply: `${partialReply}${partialReply ? '\n\n' : ''}_${t('ai.stopped', 'Stopped.')}_`,
            tools_called: partialTools,
            active_model: activeModel,
          };
          if (streamBotMsgEl) {
            delete streamBotMsgEl.dataset.isStreaming;
            streamBotMsgEl.innerHTML = _buildAiAssistantMessageHtml(res, activeModel);
          }
        } else {
          console.warn('[Kib] Streaming fell back to standard POST:', streamErr);
          if (streamBotMsgEl) {
            streamBotMsgEl.remove();
            streamBotMsgEl = null;
          }
          res = await api.post('/api/media/chat', {
            message: msg,
            history: _aiChatHistory.slice(-10),
            allow_web_search: allowWeb,
            allow_nas_tools: allowTools,
            conversation_id: _activeConversationId,
            new_conversation: !_activeConversationId,
            focus_path: _aiFocus?.path || undefined,
            scope: _aiScope || undefined,
            web_query: opts.webQuery || undefined,
          });
        }
      } finally {
        if (reqId === _aiActiveRequestId && stopBtn) stopBtn.hidden = true;
      }
    }

    if (reqId !== _aiActiveRequestId) return null;

    if (listEl) {
      const pending = listEl.querySelector('.ai-chat-msg-pending');
      if (pending) pending.remove();
    }

    if (!res) return null;

    // typed without "+ New Chat": the server started a conversation for it, and this is it from
    // now on, so the chat is saved and shows in the list (SET-04)
    if (!_activeConversationId && res.conversation_id) {
      _activeConversationId = res.conversation_id;
      fetchAndRenderAiConversations().catch(() => {});
    }

    if (res.status === 'web_query_confirm') {
      // nothing answered yet: Kib asks about the words of its web search first
      if (streamBotMsgEl) streamBotMsgEl.remove();
      if (listEl) {
        const card = webQueryCard(String(res.web_query || ''), {
          onSend: (text) => sendAiChatMessage(msg, { webQuery: text, again: true }),
          onCancel: () => {},
        });
        listEl.appendChild(card);
        listEl.scrollTop = listEl.scrollHeight;
        /** @type {HTMLInputElement | null} */ (card.querySelector('input'))?.focus();
      }
      return res;
    }

    const replyMd = res.reply || res.answer || 'No response generated.';
    const llmTel = res.llm_telemetry || {};
    const usedModel = llmTel.active_model || res.active_model || activeModel;

    _aiChatHistory.push({ role: 'user', content: msg });
    _aiChatHistory.push({ role: 'assistant', content: replyMd });

    if (listEl) {
      if (streamBotMsgEl) {
        // Streamed message bubble was already created and populated in listEl during the stream.
        // Update model and conversation tracking dataset attributes without appending a duplicate element!
        streamBotMsgEl.dataset.activeModel = usedModel;
        if (_activeConversationId) streamBotMsgEl.dataset.convId = _activeConversationId;
      } else {
        // Non-streaming fallback (e.g. test environment or network fallback where streaming was bypassed)
        const botMsgEl = document.createElement('div');
        botMsgEl.className = 'ai-chat-msg ai-chat-msg-assistant';
        botMsgEl.dataset.activeModel = usedModel;
        if (_activeConversationId) botMsgEl.dataset.convId = _activeConversationId;
        botMsgEl.innerHTML = _buildAiAssistantMessageHtml(res, activeModel);
        listEl.appendChild(botMsgEl);
      }
      listEl.scrollTop = listEl.scrollHeight;
    }
    announceA11y(spokenAnswer(replyMd));

    return res;
  } catch (err) {
    if (reqId !== _aiActiveRequestId) return null;
    if (listEl) {
      const pending = listEl.querySelector('.ai-chat-msg-pending');
      if (pending) pending.remove();
      const errEl = document.createElement('div');
      errEl.className = 'ai-chat-msg ai-chat-msg-error';
      errEl.setAttribute('role', 'alert');
      errEl.textContent = `${t('aiq.no_answer', 'Kib could not answer: {error}', { error: err.message || String(err) })}`;
      listEl.appendChild(errEl);
      listEl.scrollTop = listEl.scrollHeight;
    }
    return null;
  } finally {
    if (reqId === _aiActiveRequestId) {
      listEl?.removeAttribute('aria-busy');
      KibotoEventBus.emit('kib:busy', { busy: false });
      if (sendBtn) {
        sendBtn.disabled = false;
        sendBtn.classList.remove('is-busy');
        sendBtn.setAttribute('aria-label', t('kibc.send', 'Send'));
      }
    }
  }
}

export function updateAiReindexProgress(data) {
  const container = document.getElementById('ai-reindex-progress-container');
  const topBanner = document.getElementById('ai-reindex-top-banner');
  const univStrip = document.getElementById('ai-reindex-universal-strip');
  const sidebarBadge = document.getElementById('mgmt-sidebar-ai-badge');
  const topText = document.getElementById('topbar-ai-accel-text');

  if (!data || data.status === 'idle' || data.type === 'complete' || (data.total > 0 && data.completed >= data.total)) {
    if (container) container.style.display = 'none';
    if (topBanner) topBanner.style.display = 'none';
    if (univStrip) univStrip.style.display = 'none';
    if (sidebarBadge && sidebarBadge.dataset.reindexing) {
      sidebarBadge.textContent = 'NPU/GPU';
      delete sidebarBadge.dataset.reindexing;
    }
    if (topText && topText.dataset.aiReindexing) {
      delete topText.dataset.aiDetailed;
      delete topText.dataset.aiReindexing;
    }
    return;
  }

  const pct = data.percentage ?? (data.total > 0 ? Math.round((data.completed / data.total) * 100) : 0);
  const completed = data.completed ?? 0;
  const total = data.total ?? 0;
  const speed = data.speed !== undefined ? data.speed : 0;
  const etaSec = data.eta_sec !== undefined ? data.eta_sec : 0;

  let etaText = 'ETA: --';
  if (etaSec > 0) {
    if (etaSec < 60) {
      etaText = `ETA: ${Math.round(etaSec)}s`;
    } else if (etaSec < 3600) {
      const mins = Math.floor(etaSec / 60);
      const secs = Math.round(etaSec % 60);
      etaText = `ETA: ${mins}m ${secs}s`;
    } else {
      const hrs = Math.floor(etaSec / 3600);
      const mins = Math.round((etaSec % 3600) / 60);
      etaText = `ETA: ${hrs}h ${mins}m`;
    }
  }

  if (sidebarBadge) {
    sidebarBadge.dataset.reindexing = '1';
    sidebarBadge.textContent = t('aiq.reindex_badge', '{pct}% Re-index', { pct });
  }

  if (topText) {
    delete topText.dataset.aiDetailed;
    topText.dataset.aiReindexing = '1';
    topText.textContent = t('aiq.reindexing', 'Re-indexing {pct}% • {eta}', { pct, eta: etaText });
  }

  // Update top banner
  if (topBanner) {
    topBanner.style.display = 'block';
    const topBar = document.getElementById('ai-reindex-top-progress-bar');
    if (topBar) topBar.style.width = `${pct}%`;
    const topPct = document.getElementById('ai-reindex-top-pct-label');
    if (topPct) topPct.textContent = `${pct}%`;
    const topChunks = document.getElementById('ai-reindex-top-chunks-label');
    if (topChunks) topChunks.textContent = `${formatNumber(completed)} / ${formatNumber(total)} chunks`;
    const topSpeed = document.getElementById('ai-reindex-top-speed-label');
    if (topSpeed) topSpeed.textContent = `${speed} chunks/s`;
    const topEta = document.getElementById('ai-reindex-top-eta-label');
    if (topEta) topEta.textContent = etaText;
  }

  // Update universal strip (visible across all tabs: Chatbot, RAG, Configuration)
  if (univStrip) {
    univStrip.style.display = 'block';
    const uBar = document.getElementById('ai-reindex-univ-bar');
    if (uBar) uBar.style.width = `${pct}%`;
    const uPct = document.getElementById('ai-reindex-univ-pct');
    if (uPct) uPct.textContent = `${pct}%`;
    const uChunks = document.getElementById('ai-reindex-univ-chunks');
    if (uChunks) uChunks.textContent = `${formatNumber(completed)} / ${formatNumber(total)} chunks`;
    const uSpeed = document.getElementById('ai-reindex-univ-speed');
    if (uSpeed) uSpeed.textContent = `${speed} chunks/s`;
    const uEta = document.getElementById('ai-reindex-univ-eta');
    if (uEta) uEta.textContent = etaText;
  }

  // Update bottom container in MRL card
  if (container) {
    container.style.display = 'block';
    const bar = document.getElementById('ai-reindex-progress-bar');
    if (bar) bar.style.width = `${pct}%`;
    const pctLabel = document.getElementById('ai-reindex-pct-label');
    if (pctLabel) pctLabel.textContent = `${pct}%`;
    const speedLabel = document.getElementById('ai-reindex-speed-label');
    if (speedLabel) speedLabel.textContent = `${speed} chunks/s`;
    const etaLabel = document.getElementById('ai-reindex-eta-label');
    if (etaLabel) etaLabel.textContent = etaText;
  }
}

let _reindexPollTimer = null;
export function _pollReindexProgress() {
  if (_reindexPollTimer) return;
  _reindexPollTimer = setInterval(async () => {
    try {
      const st = await api.get('/api/ai/reindex/status');
      if (st) {
        updateAiReindexProgress(st);
        if (st.status !== 'running') {
          clearInterval(_reindexPollTimer);
          _reindexPollTimer = null;
          if (st.percentage >= 100 || (st.total > 0 && st.completed >= st.total)) {
            showToast(t('ai.reindex_completed', '✓ In-place re-indexing completed successfully!'), 'success');
          }
        }
      }
    } catch {
      clearInterval(_reindexPollTimer);
      _reindexPollTimer = null;
    }
  }, 1500);
}

/**
 * Changing the model that reads your files, or the index size, as one step (AI finding 23): ask,
 * then the server rebuilds the index and switches when it is done. Cancel puts the choice back.
 * @param {HTMLSelectElement} select
 * @param {Record<string, unknown>} change
 */
export function changeReader(select, change) {
  const before = select.dataset.saved ?? ('defaultValue' in select ? String(select.defaultValue) : '');
  const putBack = () => {
    select.value = before;
  };
  showConfirmToast(
    t('ait.reader_change_title', 'Change the model and rebuild the index?'),
    t(
      'ait.reader_change_desc',
      'Kib reads what it knows again with the new setting. Search keeps working as before until it is done. No drive is read.'
    ),
    async () => {
      try {
        const res = await api.post('/api/ai/config', change);
        const status = res?.reindex?.status;
        if (status === 'in_progress') {
          putBack();
          showToast(t('ai.reindex_running', 'Kib is already rebuilding its search index.'), 'info');
          return;
        }
        select.dataset.saved = select.value;
        if (status === 'started') {
          const box = document.getElementById('ai-reindex-progress-container');
          if (box) box.style.display = 'block';
          showToast(t('ait.reader_change_started', 'Kib is rebuilding its index with the new setting.'), 'success');
          _pollReindexProgress();
        }
      } catch (err) {
        putBack();
        showToast(
          t('ait.reader_change_failed', 'The setting was not changed: {error}', { error: err.message }),
          'error'
        );
      }
    },
    putBack,
    { okText: t('ait.reader_change_ok', 'Change and rebuild'), cancelText: t('common.cancel', 'Cancel') }
  );
}

export async function triggerInPlaceReindex() {
  const container = document.getElementById('ai-reindex-progress-container');
  if (container) container.style.display = 'block';
  try {
    const resp = await api.post('/api/ai/reindex');
    const status = String(resp?.status || '');
    if (status === 'in_progress') {
      // AI finding 19: the server says a run is already going; say that instead of nothing
      showToast(t('ai.reindex_running', 'Kib is already rebuilding its search index.'), 'info');
      _pollReindexProgress();
    } else if (status === 'started' || status === 'ok') {
      showToast(t('ai.reindex_started', 'In-place re-indexing started in background'), 'success');
      _pollReindexProgress();
    } else {
      if (container) container.style.display = 'none';
      showToast(
        t('toast.failed_trigger_reindex', 'Failed to start re-indexing: {error}', {
          error: serverSaid(resp) || status || '?',
        }),
        'error'
      );
    }
  } catch (err) {
    showToast(
      t('toast.failed_trigger_reindex', 'Failed to start re-indexing: {error}', { error: err.message }),
      'error'
    );
  }
}

/** Shows how many photos the vision model has described (AI-14). */
export async function refreshVisionStatus() {
  const el = document.getElementById('ai-vision-status');
  if (!el) return;
  try {
    const st = await api.get('/api/ai/vision/status');
    if (st.mode === 'off') {
      el.textContent = '';
    } else if (st.state === 'no-model') {
      el.textContent = t(
        'ai.vision_no_model',
        'Install a vision model (for example gemma3 or qwen2.5vl) under AI → Models.'
      );
    } else {
      el.textContent = t('ai.vision_progress', '{done} of {total} photos described', {
        done: st.captioned,
        total: st.photos,
      });
    }
  } catch {
    el.textContent = '';
  }
}
