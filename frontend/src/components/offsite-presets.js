/**
 * "Where to" for a new off-site backup (mkt-e): ready-made places for the providers Kiboto already
 * reaches (Backblaze B2, Wasabi, Cloudflare R2, Amazon S3, a Hetzner Storage Box, any S3 service, a
 * friend's Kiboto). A place fills in the technical settings and asks only for the provider's own
 * account fields, says where to find them, and estimates the monthly cost of the folders ticked from
 * the dated price table the server keeps. "Other / by hand" keeps the destination field as it was.
 * The place is tried before anything is saved; its secrets go to the server once and never come back.
 * Only the Settings window loads this (management/backup.js), so its words are that window's.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html } from '../html.js';
import { formatBytes, formatDate, formatNumber } from '../format.js';

export const BY_HAND = 'hand';
const GB = 1e9;
const TB = 1e12;

/** The provider's name as shown: brands as they are, the two general places in words. */
export function presetName(p) {
  if (p.id === 's3_other') return t('opre.n_s3_other', 'Another S3 service');
  if (p.id === 'kiboto') return t('opre.n_kiboto', "A friend's Kiboto");
  return p.name;
}

/** Where to find the account fields on the provider's own site, in plain words (no links). */
function helpOf(id) {
  if (id === 'b2')
    return t(
      'opre.h_b2',
      'In your Backblaze account, open Buckets and create a private bucket. Then open Application Keys, add a key that may read and write only that bucket, and copy its keyID and applicationKey here. The key is shown only once.'
    );
  if (id === 'wasabi')
    return t(
      'opre.h_wasabi',
      'In the Wasabi console, create a bucket and note its region. Then open Access Keys, create a key and copy the access key and the secret key here. Wasabi bills at least 1 TB a month, and deleted files for a minimum time.'
    );
  if (id === 'r2')
    return t(
      'opre.h_r2',
      'In the Cloudflare dashboard, open R2 and create a bucket; your account ID is on the R2 overview. Under Manage API tokens, create a token that may read and write that bucket and copy its access key ID and secret access key here.'
    );
  if (id === 'aws')
    return t(
      'opre.h_aws',
      'In the AWS console, create an S3 bucket in the region you pick here. Then in IAM, create a user that may use only that bucket, make an access key for it and copy the access key ID and the secret access key here. The estimate is for S3 Standard in us-east-1; other regions cost a little more.'
    );
  if (id === 'hetzner_box')
    return t(
      'opre.h_hetzner_box',
      'In the Hetzner console, open your Storage Box: the user name (u and digits) is on its overview. Turn on SSH support and set a password there; a sub-account with its own folder works too. Kiboto connects on port 23. The prices are without VAT.'
    );
  if (id === 's3_other')
    return t(
      'opre.h_s3_other',
      "For any service that speaks S3 (MinIO, Ceph and many hosting companies). Copy the endpoint address, the region if the service names one, an access key, its secret and the bucket from the service's settings."
    );
  return t(
    'opre.h_kiboto',
    "On your friend's Kiboto, install Backup target from Get apps; its page shows the user name and password. Enter the address your network reaches it at: at home, or over Tailscale. The copy is encrypted, so your friend can't read it."
  );
}

/** What each account field is called. */
function labelOf(name) {
  if (name === 'key_id') return t('opre.f_key_id', 'Key ID');
  if (name === 'app_key') return t('opre.f_app_key', 'Application key');
  if (name === 'access_key') return t('opre.f_access_key', 'Access key ID');
  if (name === 'secret_key') return t('opre.f_secret_key', 'Secret access key');
  if (name === 'account_id') return t('opre.f_account_id', 'Account ID');
  if (name === 'bucket') return t('opre.f_bucket', 'Bucket name');
  if (name === 'region') return t('opre.f_region', 'Region of the bucket');
  if (name === 'endpoint') return t('opre.f_endpoint', 'Endpoint address');
  if (name === 'address') return t('opre.f_address', "Your friend's Kiboto address");
  if (name === 'password' || name === 'rest_password') return t('opre.f_password', 'Password');
  return t('opre.f_user', 'User name');
}

/**
 * The monthly cost of `bytes` at a price of the table, or null when the table has none.
 * per_gb: decimal GB a month, the free part first, at least min_gb billed. tiers: the smallest plan that
 * holds it ([TB, price]); `plan` is its size, `tooBig` when no plan holds it.
 * @returns {{amount: number, currency: string, plan?: number, tooBig?: boolean} | null}
 */
export function monthlyCost(price, bytes) {
  if (!price) return null;
  const size = Math.max(0, Number(bytes) || 0);
  if (Array.isArray(price.tiers)) {
    const fit = price.tiers.find(([tb]) => size <= tb * TB);
    if (!fit) return { amount: 0, currency: price.currency, tooBig: true };
    return { amount: fit[1], currency: price.currency, plan: fit[0] };
  }
  const billed = Math.max(size / GB - (price.free_gb || 0), 0, price.min_gb || 0);
  return { amount: billed * price.per_gb, currency: price.currency };
}

/** What the ticked folders would send: the known sizes added up, and the names whose size is not known. */
export function sendSize(ticked, sizes, names = {}) {
  let bytes = 0;
  const unknown = [];
  for (const path of ticked) {
    const n = sizes ? sizes[path] : null;
    if (typeof n === 'number') bytes += n;
    else unknown.push(names[path] || path);
  }
  return { bytes, unknown };
}

const money = (amount, currency) =>
  formatNumber(amount, { style: 'currency', currency, minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** The estimate line under a place: the cost for the folders ticked, the date of the prices and that they change. */
export function costText(preset, size, checked) {
  if (preset.kind === 'rest') return t('opre.cost_friend', "No provider fee: the space is on your friend's Kiboto.");
  if (!preset.price) return t('opre.cost_none', 'This table has no price for it: the service sets its own.');
  if (!size.bytes && !size.unknown.length)
    return t('opre.cost_tick', 'Tick the folders to back up to see a monthly estimate.');
  const cost = monthlyCost(preset.price, size.bytes);
  const amount = formatBytes(size.bytes, { si: true });
  // no size known yet for any folder ticked: no "About $0.00 a month for your 0 B", only what is missing
  const parts = !size.bytes
    ? []
    : [
        cost.tooBig
          ? t('opre.cost_too_big', 'Your {size} is more than the largest plan in this table.', { size: amount })
          : cost.plan
            ? t('opre.cost_plan', 'About {cost} a month: the {plan} plan holds your {size}.', {
                cost: money(cost.amount, cost.currency),
                plan: formatBytes(cost.plan * TB, { si: true }),
                size: amount,
              })
            : t('opre.cost', 'About {cost} a month for your {size}.', {
                cost: money(cost.amount, cost.currency),
                size: amount,
              }),
      ];
  if (size.unknown.length)
    parts.push(
      t('opre.cost_unknown', 'Left out, their size is not known yet: {names}. “Where the space goes” counts them.', {
        names: size.unknown.join(', '),
      })
    );
  parts.push(
    t(
      'opre.checked',
      "Prices from the providers' pages on {date}; they may change. Downloads, requests and the versions kept add to it.",
      { date: formatDate(`${checked}T12:00:00Z`) }
    )
  );
  return parts.join(' ');
}

/** The account fields of a place, named p_<field> so they never mix with the form's own. */
export function fieldsHtml(preset) {
  return preset.fields.map((f) => {
    if (f.name === 'region' && preset.regions.length)
      return html`<label>${labelOf(f.name)}<select name="p_region" class="tz-select-input">${preset.regions.map(
        (r) => html`<option value="${r}">${r}</option>`
      )}</select></label>`;
    return html`<label>${labelOf(f.name)}<input name="p_${f.name}" type="${f.secret ? 'password' : 'text'}" maxlength="256"
      autocomplete="${f.secret ? 'new-password' : 'off'}" spellcheck="false" ${f.optional ? '' : html`required`}></label>`;
  });
}

/** The picker: a select of places (by hand first, as the form always was) and the panel a place fills. */
export function pickerHtml(presets) {
  return html`<label class="opre-where">${t('opre.where', 'Where to')}<select name="where" class="tz-select-input">
      <option value="${BY_HAND}">${t('opre.by_hand', 'Other / by hand')}</option>
      ${presets.map((p) => html`<option value="${p.id}">${presetName(p)}</option>`)}
    </select></label>
    <div class="opre-panel" data-opre-panel hidden>
      <p class="offsite-note" data-opre-help></p>
      <div class="opre-fields" data-opre-fields></div>
      <div class="opre-try">
        <button type="button" class="btn-pill-toggle is-small" data-opre-test>${t('opre.test', 'Test connection')}</button>
        <span class="offsite-meta" data-opre-said role="status"></span>
      </div>
      <p class="offsite-note opre-cost" data-opre-cost aria-live="polite"></p>
    </div>`;
}

/** The account fields filled in for a place. */
export function readFields(form, preset) {
  const f = new FormData(form);
  return Object.fromEntries(preset.fields.map((x) => [x.name, String(f.get(`p_${x.name}`) ?? '')]));
}

/** The state of each Settings form that has a picker: the presets, what it says now. */
const state = new WeakMap();

const chosen = (form) => {
  const s = state.get(form);
  const id = /** @type {HTMLSelectElement | null} */ (form.querySelector('select[name="where"]'))?.value;
  return (s && s.presets.find((p) => p.id === id)) || null;
};

function drawCost(form) {
  const s = state.get(form);
  const p = chosen(form);
  const line = form.querySelector('[data-opre-cost]');
  if (!s || !p || !line) return;
  const ticked = [...form.querySelectorAll('input[name="paths"]:checked')].map(
    (b) => /** @type {HTMLInputElement} */ (b).value
  );
  line.textContent = costText(p, sendSize(ticked, s.sizes, s.names), s.checked);
}

/** Shows the picked place's fields, or the destination field for "by hand". */
export function showPlace(form) {
  const s = state.get(form);
  const p = chosen(form);
  const panel = /** @type {HTMLElement | null} */ (form.querySelector('[data-opre-panel]'));
  const location = /** @type {HTMLInputElement | null} */ (form.querySelector('input[name="location"]'));
  if (!s || !panel || !location) return;
  const dest = /** @type {HTMLElement} */ (location.closest('label') || location);
  dest.hidden = !!p;
  location.required = !p;
  panel.hidden = !p;
  if (s.restBox) s.restBox.hidden = true;
  if (s.lockBox) s.lockBox.hidden = p ? !p.lockable : true;
  if (!p) {
    location.dispatchEvent(new Event('input')); // the by-hand form shows its own sign-in and lock fields again
    return;
  }
  panel.querySelector('[data-opre-help]').textContent = helpOf(p.id);
  panel.querySelector('[data-opre-fields]').innerHTML = fieldsHtml(p).join('');
  panel.querySelector('[data-opre-said]').textContent = '';
  const name = /** @type {HTMLInputElement | null} */ (form.querySelector('input[name="name"]'));
  if (name && (!name.value || name.value === s.autoName)) name.value = s.autoName = presetName(p);
  drawCost(form);
}

/** Tries the place with what was filled in; says the answer beside the button. */
export async function tryPlace(form) {
  const p = chosen(form);
  const said = form.querySelector('[data-opre-said]');
  if (!p || !said) return false;
  said.textContent = t('opre.testing', 'Trying the connection…');
  try {
    const res = await api.post(`/api/offsite/presets/${encodeURIComponent(p.id)}/test`, {
      fields: readFields(form, p),
    });
    said.textContent = res.ok ? t('opre.test_ok', 'Connected.') : res.error;
    return !!res.ok;
  } catch (err) {
    said.textContent = err.message || String(err);
    return false;
  }
}

/**
 * Puts the picker into the off-site form (offsite-backup.js calls this when Settings gave it).
 * @param {HTMLFormElement} form
 * @param {{shares: {name: string, path: string}[], restBox?: HTMLElement | null, lockBox?: HTMLElement | null}} ctx
 */
export async function mountWhereTo(form, ctx) {
  const location = form.querySelector('input[name="location"]');
  if (!location || form.querySelector('select[name="where"]')) return;
  let data;
  try {
    data = await api.get('/api/offsite/presets');
  } catch {
    return; // without the table the form stays as it was: by hand
  }
  const names = Object.fromEntries((ctx.shares || []).map((s) => [s.path, s.name]));
  state.set(form, { ...data, names, restBox: ctx.restBox, lockBox: ctx.lockBox, autoName: '' });
  (location.closest('label') || location).insertAdjacentHTML('beforebegin', pickerHtml(data.presets));
  form.querySelector('select[name="where"]').addEventListener('change', () => showPlace(form));
  form.querySelector('[data-opre-test]').addEventListener('click', () => tryPlace(form));
  form.addEventListener('change', (e) => {
    if (/** @type {HTMLInputElement} */ (e.target).name === 'paths') drawCost(form);
  });
}

/**
 * Where the backup goes for the place picked: null for "by hand" (the form's own fields), else the
 * server tries the place and makes it ({location, lockable, signIn}). Throws with the provider's answer.
 * @param {HTMLFormElement} form
 */
export async function placeOf(form) {
  const p = chosen(form);
  if (!p) return null;
  const f = new FormData(form);
  if (!f.getAll('paths').length && f.get('apps') !== 'on')
    throw new Error(t('opre.pick_folders', 'Tick at least one folder to back up first.'));
  const fields = readFields(form, p);
  const said = form.querySelector('[data-opre-said]');
  if (said) said.textContent = t('opre.testing', 'Trying the connection…');
  const made = await api.post(`/api/offsite/presets/${encodeURIComponent(p.id)}/connect`, { fields });
  if (said) said.textContent = t('opre.test_ok', 'Connected.');
  const signIn = p.kind === 'rest' ? { rest_user: fields.rest_user.trim(), rest_password: fields.rest_password } : {}; // gitleaks:allow (the typed password field)
  return { location: made.location, lockable: !!made.lockable, signIn };
}
