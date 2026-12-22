/**
 * The picture viewer's details panel: the person's own marks (favourite, stars, colour, tags,
 * caption), what Kib found in the photo (caption, tags, text, place, look-alikes) and the camera
 * data. Drawn again as each part arrives; nothing waits for the slowest.
 */
import { escapeHtml, copyText } from '../../utils.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { formatBytes, formatDateTime } from '../../format.js';
import { COLOURS, colourWord } from '../fm-labels.js';
import { IV_ICONS } from './icons.js';
import { worldMapSvg } from './world-map.js';
import { serverSaid } from '../../server-text.js';

// Labels for the maker-settings rows the server sends in English
const MAKER_LABEL_KEYS = {
  'Film simulation': 'preview.mk_film_simulation',
  'Dynamic range': 'preview.mk_dynamic_range',
  Highlights: 'preview.mk_highlights',
  Shadows: 'preview.mk_shadows',
  Color: 'preview.mk_color',
  Sharpness: 'preview.mk_sharpness',
  Clarity: 'preview.mk_clarity',
  'Color Chrome effect': 'preview.mk_color_chrome',
  'Color Chrome FX Blue': 'preview.mk_color_chrome_blue',
  'Grain effect': 'preview.mk_grain',
  'White balance': 'preview.white_balance',
  'Shutter type': 'preview.mk_shutter_type',
  'Focus mode': 'preview.mk_focus_mode',
  'Frame count': 'preview.mk_frame_count',
};

const formatSize = (/** @type {number} */ bytes) => formatBytes(bytes, { decimals: 2 });

/**
 * How the photo stands, in the reader's language: the server sends {value, label, text: {msg_key}}
 * (nothing to say when it is upright); an older server sent the EXIF words.
 */
export function orientationText(/** @type {any} */ meta, /** @type {any} */ exif) {
  const o = meta && meta.orientation;
  if (o && typeof o === 'object') return Number(o.value) > 1 ? serverSaid(o, o.label || '') : '';
  return exif.orientation || '';
}

/** "The same picture as …": the server lists every copy it found. */
function duplicateText(/** @type {any} */ dup) {
  const list = (Array.isArray(dup) ? dup : dup ? [dup] : []).map(String).filter(Boolean);
  if (!list.length) return '';
  const name = list[0].split('/').pop();
  return list.length > 1
    ? t('iv.duplicate_of_n', 'The same picture as {name} and {n, plural, one {# other} other {# others}}', {
        name,
        n: list.length - 1,
      })
    : t('iv.duplicate_of', 'The same picture as {name}', { name });
}

/** The wall-clock time the photo was taken, plus its UTC offset when the camera stored one. */
export function takenText(/** @type {any} */ exif) {
  if (exif.taken_at) {
    const local = exif.taken_at.slice(0, 19); // keep the camera's clock, not the viewer's zone
    const when = formatDateTime(local, { dateStyle: 'medium', timeStyle: 'medium' }, '');
    if (when) return exif.utc_offset ? `${when} (UTC${exif.utc_offset.replace('-', '−')})` : when;
  }
  return exif.date_taken || '';
}

function inspectorRow(/** @type {string} */ label, /** @type {any} */ value, extra = '') {
  if (value === undefined || value === null || value === '') return '';
  return `<div class="quicklook-prop-row"><span class="quicklook-prop-label">${escapeHtml(label)}</span><span class="quicklook-prop-val">${escapeHtml(String(value))}${extra}</span></div>`;
}

function inspectorSection(/** @type {string} */ title, /** @type {string} */ body, cls = '') {
  if (!body || !body.trim()) return '';
  return `<section class="quicklook-section${cls ? ` ${cls}` : ''}"><div class="quicklook-section-title">${escapeHtml(title)}</div>${body}</section>`;
}

function exifTile(/** @type {string} */ label, /** @type {any} */ value, sub = '') {
  if (!value) return '';
  return `<div class="quicklook-exif-tile"><span class="quicklook-exif-label">${escapeHtml(label)}</span><span class="quicklook-exif-val">${escapeHtml(value)}</span>${sub ? `<span class="quicklook-exif-sub">${escapeHtml(sub)}</span>` : ''}</div>`;
}

function cameraCard(/** @type {any} */ exif) {
  if (!exif.camera && !exif.lens) return '';
  return `<div class="quicklook-camera-card">
        <div class="quicklook-section-title">📷 ${escapeHtml(t('preview.camera', 'Camera & lens'))}</div>
        ${exif.camera ? `<div class="quicklook-camera-name">${escapeHtml(exif.camera)}</div>` : ''}
        ${exif.lens ? `<div class="quicklook-camera-lens">${escapeHtml(exif.lens)}</div>` : ''}
        ${exif.lens_spec && exif.lens_spec !== exif.lens ? `<div class="quicklook-camera-spec">${escapeHtml(exif.lens_spec)}</div>` : ''}
      </div>`;
}

function exposureSection(/** @type {any} */ exif) {
  const makerHasWb = (exif.maker_settings?.rows || []).some((/** @type {any} */ r) => r.label === 'White balance');
  // the four numbers that define the shot, then how the camera got there
  const tiles = [
    exifTile(t('preview.shutter', 'Shutter'), exif.shutter_speed),
    exifTile(t('preview.aperture', 'Aperture'), exif.aperture),
    exifTile(t('preview.iso', 'ISO'), exif.iso ? exif.iso.replace(/^ISO\s*/, '') : ''),
    exifTile(
      t('preview.focal', 'Focal length'),
      exif.focal_length,
      exif.focal_length_35mm ? t('preview.equiv', '{value} full-frame', { value: exif.focal_length_35mm }) : ''
    ),
  ].join('');
  return inspectorSection(
    t('preview.exposure', 'Exposure'),
    (tiles ? `<div class="quicklook-exif-grid">${tiles}</div>` : '') +
      inspectorRow(t('preview.exposure_comp', 'Exposure comp.'), exif.exposure_bias) +
      inspectorRow(t('preview.mode', 'Mode'), exif.exposure_program) +
      inspectorRow(t('preview.metering', 'Metering'), exif.metering_mode) +
      inspectorRow(t('preview.flash', 'Flash'), exif.flash) +
      // maker settings carry the white balance with its fine-tune; don't show it twice
      (makerHasWb ? '' : inspectorRow(t('preview.white_balance', 'White balance'), exif.white_balance)) +
      inspectorRow(t('preview.scene', 'Scene'), exif.scene_type) +
      inspectorRow(t('preview.subject_distance', 'Subject distance'), exif.subject_distance)
  );
}

function makerSection(/** @type {any} */ exif) {
  if (!exif.maker_settings || !Array.isArray(exif.maker_settings.rows)) return '';
  const title =
    exif.maker_settings.title === 'Fujifilm settings'
      ? t('preview.maker_fujifilm', 'Fujifilm settings')
      : exif.maker_settings.title;
  return inspectorSection(
    title,
    exif.maker_settings.rows
      .map((/** @type {any} */ r) =>
        inspectorRow(
          MAKER_LABEL_KEYS[/** @type {keyof typeof MAKER_LABEL_KEYS} */ (r.label)]
            ? t(MAKER_LABEL_KEYS[/** @type {keyof typeof MAKER_LABEL_KEYS} */ (r.label)], r.label)
            : r.label,
          r.value
        )
      )
      .join('')
  );
}

/** Place name, a small map drawn here (no map tiles from the internet) and a link to a full map. */
function placeSection(/** @type {any} */ exif, /** @type {any} */ insights) {
  const gps = exif.gps;
  const place = insights && insights.place;
  const lat = Number.isFinite(place?.lat) ? place.lat : gps && Number.isFinite(gps.lat) ? gps.lat : null;
  const lon = Number.isFinite(place?.lon) ? place.lon : gps && Number.isFinite(gps.lon) ? gps.lon : null;
  const name = place ? [place.name, place.country].filter(Boolean).join(', ') : '';
  if (lat === null || lon === null) return name ? inspectorRow(t('iv.place', 'Place'), name) : '';
  const coords = `${lat.toFixed(5)}, ${lon.toFixed(5)}`;
  const mapUrl = `https://www.openstreetmap.org/?mlat=${lat}&mlon=${lon}#map=16/${lat}/${lon}`;
  return (
    (name ? `<div class="iv-place-name">${IV_ICONS.pin}<span>${escapeHtml(name)}</span></div>` : '') +
    `<div class="iv-map" role="img" aria-label="${escapeHtml(t('iv.map_label', 'Where it was taken: {coords}', { coords }))}">${worldMapSvg(lat, lon)}</div>` +
    inspectorRow(t('preview.coordinates', 'Coordinates'), coords) +
    inspectorRow(t('preview.altitude', 'Altitude'), gps && gps.altitude_m != null ? `${gps.altitude_m} m` : '') +
    inspectorRow(t('preview.direction', 'Facing'), gps && gps.direction != null ? `${gps.direction}°` : '') +
    `<a class="quicklook-map-link" href="${escapeHtml(mapUrl)}" target="_blank" rel="noopener noreferrer">🗺 ${escapeHtml(t('iv.open_map', 'Open in a map'))}</a>`
  );
}

function fileSection(/** @type {any} */ meta, /** @type {any} */ exif) {
  const format = [
    (meta.ext || '').toUpperCase().replace('.', ''),
    meta.bit_depth ? `${meta.bit_depth}-bit` : '',
    meta.color_mode || '',
    meta.hdr ? 'HDR' : '',
  ]
    .filter(Boolean)
    .join(' · ');
  const stars = exif.rating ? '★'.repeat(exif.rating) + '☆'.repeat(5 - exif.rating) : '';
  return inspectorSection(
    t('preview.specs', 'File specifications'),
    inspectorRow(t('preview.dimensions', 'Dimensions'), meta.dimensions || '—') +
      inspectorRow(t('preview.resolution', 'Resolution'), meta.megapixels) +
      inspectorRow(t('preview.file_size', 'File size'), formatSize(meta.size || 0)) +
      inspectorRow(t('preview.format', 'Format'), format) +
      inspectorRow(t('preview.color_space', 'Color space'), meta.color_profile || exif.color_space) +
      inspectorRow(t('preview.orientation', 'Orientation'), orientationText(meta, exif)) +
      inspectorRow(t('preview.rating', 'Rating'), stars)
  );
}

function authorSection(/** @type {any} */ exif) {
  return inspectorSection(
    t('preview.author', 'Author & device'),
    inspectorRow(t('preview.artist', 'Artist'), exif.artist) +
      inspectorRow(t('preview.copyright', 'Copyright'), exif.copyright) +
      inspectorRow(t('preview.software', 'Software'), exif.software) +
      inspectorRow(t('preview.body_serial', 'Camera serial'), exif.body_serial) +
      inspectorRow(t('preview.lens_serial', 'Lens serial'), exif.lens_serial)
  );
}

/** The person's own marks. Favourite, stars, tags and caption need the photo-meta endpoint. */
function marksSection(/** @type {any} */ marks, /** @type {string} */ label, /** @type {boolean} */ canMark) {
  const fav = Boolean(marks && marks.favourite);
  const rating = (marks && Number(marks.rating)) || 0;
  const stars = [1, 2, 3, 4, 5]
    .map(
      (n) =>
        `<button type="button" class="iv-star${n <= rating ? ' is-on' : ''}" data-rate="${n}" aria-pressed="${n <= rating}" aria-label="${escapeHtml(t('iv.stars_n', '{n, plural, one {# star} other {# stars}}', { n }))}">${IV_ICONS.star}</button>`
    )
    .join('');
  const swatches = ['', ...COLOURS]
    .map(
      (c) =>
        `<button type="button" class="iv-swatch${c === (label || '') ? ' is-on' : ''}" data-colour="${c}" data-label-pick="${c}" aria-pressed="${c === (label || '')}" aria-label="${escapeHtml(c ? colourWord(c) : t('iv.no_label', 'No colour'))}" title="${escapeHtml(c ? colourWord(c) : t('iv.no_label', 'No colour'))}"></button>`
    )
    .join('');
  const own = canMark
    ? `<div class="iv-marks-row">
        <button type="button" class="iv-fav-btn${fav ? ' is-on' : ''}" data-mark="favourite" aria-pressed="${fav}">${IV_ICONS.heart}<span>${escapeHtml(fav ? t('iv.favourite_on', 'Favourite') : t('iv.favourite_add', 'Add to favourites'))}</span></button>
      </div>
      <div class="iv-marks-row iv-stars" role="group" aria-label="${escapeHtml(t('iv.rating', 'Stars'))}" data-i18n-aria-label="iv.rating">${stars}<button type="button" class="iv-star-clear" data-rate="0" aria-label="${escapeHtml(t('iv.rating_clear', 'No stars'))}" data-i18n-aria-label="iv.rating_clear">×</button></div>
      <label class="iv-field"><span>${escapeHtml(t('iv.caption', 'Caption'))}</span><textarea class="iv-caption-input" rows="2" maxlength="2000">${escapeHtml((marks && marks.caption) || '')}</textarea></label>
      <label class="iv-field"><span>${escapeHtml(t('iv.tags', 'Tags (comma between)'))}</span><input type="text" class="iv-tags-input" maxlength="500" value="${escapeHtml(((marks && marks.tags) || []).join(', '))}" /></label>
      ${marks && marks.favourite_from === 'kib' ? `<p class="iv-note">${escapeHtml(t('iv.fav_from_kib', "A favourite in Kib. It isn't in the photo's .xmp file yet."))}</p>` : ''}
      <p class="iv-note">${escapeHtml(t('iv.marks_note', 'Saved in a small file next to the photo (.xmp), which other photo apps read too. The photo itself is not changed.'))}</p>`
    : '';
  return inspectorSection(
    t('iv.your_marks', 'Your marks'),
    `${own}<div class="iv-marks-row iv-swatches" role="group" aria-label="${escapeHtml(t('iv.colour', 'Colour label'))}" data-i18n-aria-label="iv.colour">${swatches}</div>`,
    'iv-marks'
  );
}

/** What Kib found: caption, tags, text in the photo, look-alikes. */
function insightsSection(/** @type {any} */ ins) {
  if (!ins) return '';
  const tags = Array.isArray(ins.tags) ? ins.tags.filter(Boolean).slice(0, 24) : [];
  const similar = Number(ins.similar_count) || 0;
  const palette = Array.isArray(ins.palette)
    ? ins.palette.filter((/** @type {any} */ c) => /^#?[0-9a-f]{6}$/i.test(String(c))).slice(0, 8)
    : [];
  const body =
    (ins.caption ? `<p class="iv-kib-caption">${escapeHtml(ins.caption)}</p>` : '') +
    (tags.length
      ? `<div class="iv-chips">${tags.map((/** @type {string} */ g) => `<span class="iv-chip">${escapeHtml(g)}</span>`).join('')}</div>`
      : '') +
    (ins.ocr_text
      ? `<details class="iv-ocr"><summary>${escapeHtml(t('iv.ocr', 'Text in the photo'))}</summary><pre>${escapeHtml(String(ins.ocr_text).slice(0, 4000))}</pre></details>`
      : '') +
    (palette.length
      ? `<div class="iv-palette" aria-hidden="true">${palette.map((/** @type {string} */ c) => `<span data-swatch="${escapeHtml(c.startsWith('#') ? c : `#${c}`)}"></span>`).join('')}</div>`
      : '') +
    (similar > 0
      ? `<button type="button" class="btn-pill-toggle iv-similar-btn" data-iv-action="lookalikes">${IV_ICONS.similar}<span>${escapeHtml(t('iv.similar_n', '{n, plural, one {# look-alike among your photos} other {# look-alikes among your photos}}', { n: similar }))}</span></button>`
      : '') +
    (duplicateText(ins.duplicate_of) ? `<p class="iv-note">${escapeHtml(duplicateText(ins.duplicate_of))}</p>` : '');
  return inspectorSection(t('iv.kib_sees', 'What Kib sees'), body, 'iv-insights');
}

/** The people found in the photo (Photos' faces block, photos-app/faces-block.js), when there are any. */
function peopleSection(/** @type {{html: any}|null|undefined} */ people) {
  return people ? inspectorSection(t('photos.nav_people', 'People'), String(people.html), 'iv-people') : '';
}

function pairSection(/** @type {any} */ pair) {
  if (!pair || !Array.isArray(pair.members) || pair.members.length < 2) return '';
  const word = pairWord(pair.kind);
  return inspectorSection(
    word,
    `<ul class="iv-pair-list">${pair.members.map((/** @type {string} */ m) => `<li>${escapeHtml(m.split('/').pop() || m)}</li>`).join('')}</ul>`
  );
}

/** The badge word for a pair kind. */
export function pairWord(/** @type {string} */ kind) {
  if (kind === 'raw_jpeg') return t('iv.pair_raw', 'RAW+JPEG');
  if (kind === 'live' || kind === 'motion') return t('iv.pair_live', 'Live');
  if (kind === 'burst') return t('iv.pair_burst', 'Burst');
  return '';
}

/**
 * Draws the panel.
 * @param {HTMLElement} contentEl
 * @param {{meta: any, insights?: any, marks?: any, label?: string, canMark?: boolean, pair?: any,
 *   people?: {html: any, paint: (box: HTMLElement) => void}|null,
 *   onMark?: (change: any) => void, onLabel?: (colour: string) => void, onLookalikes?: () => void}} data
 */
export function renderInspector(contentEl, data) {
  const meta = data.meta || {};
  const exif = meta.exif || {};
  const when = inspectorSection(
    t('preview.capture', 'Capture'),
    inspectorRow(
      t('preview.taken', 'Taken'),
      takenText(exif) ||
        (data.insights?.taken_at
          ? formatDateTime(data.insights.taken_at, { dateStyle: 'medium', timeStyle: 'short' }, '')
          : '')
    ) + placeSection(exif, data.insights)
  );
  contentEl.innerHTML = inspectorHtml(data, meta, exif, when);
  const people = /** @type {HTMLElement|null} */ (contentEl.querySelector('.iv-people'));
  if (people) data.people?.paint(people);
  contentEl.querySelectorAll('[data-swatch]').forEach((el) => {
    /** @type {HTMLElement} */ (el).style.background = /** @type {HTMLElement} */ (el).dataset.swatch || '';
  });
  bindInspector(contentEl, meta, data);
}

/** The panel's markup. @param {any} data @param {any} meta @param {any} exif @param {string} when */
function inspectorHtml(data, meta, exif, when) {
  return `
    ${marksSection(data.marks, data.label || '', Boolean(data.canMark))}
    ${insightsSection(data.insights)}
    ${peopleSection(data.people)}
    ${pairSection(data.pair)}
    ${cameraCard(exif)}
    ${exposureSection(exif)}
    ${makerSection(exif)}
    ${when}
    ${fileSection(meta, exif)}
    ${authorSection(exif)}
    <section class="quicklook-section">
      <div class="quicklook-section-title">${escapeHtml(t('preview.file_path', 'File path'))}</div>
      <div class="quicklook-path-box">${escapeHtml(meta.path || '')}</div>
      <button type="button" class="btn-pill-toggle quicklook-copy-path" id="ql-copy-path-btn">📋 ${escapeHtml(t('preview.copy_path', 'Copy path'))}</button>
    </section>
  `;
}

function bindInspector(/** @type {HTMLElement} */ contentEl, /** @type {any} */ meta, /** @type {any} */ data) {
  contentEl.querySelector('#ql-copy-path-btn')?.addEventListener('click', async () => {
    try {
      await copyText(meta.path || '');
      showToast(t('common.copied', 'Copied path to clipboard!'), 'success');
    } catch (_) {
      showToast(t('toast.failed_to_copy', 'Failed to copy'), 'error');
    }
  });
  contentEl
    .querySelector('[data-mark="favourite"]')
    ?.addEventListener('click', () => data.onMark?.({ favourite: !(data.marks && data.marks.favourite) }));
  contentEl
    .querySelectorAll('[data-rate]')
    .forEach((b) =>
      b.addEventListener('click', () =>
        data.onMark?.({ rating: Number(/** @type {HTMLElement} */ (b).dataset.rate) || 0 })
      )
    );
  contentEl
    .querySelectorAll('[data-label-pick]')
    .forEach((b) =>
      b.addEventListener('click', () => data.onLabel?.(/** @type {HTMLElement} */ (b).dataset.labelPick || ''))
    );
  contentEl.querySelector('[data-iv-action="lookalikes"]')?.addEventListener('click', () => data.onLookalikes?.());
  const caption = /** @type {HTMLTextAreaElement|null} */ (contentEl.querySelector('.iv-caption-input'));
  caption?.addEventListener('change', () => data.onMark?.({ caption: caption.value.trim() }));
  const tags = /** @type {HTMLInputElement|null} */ (contentEl.querySelector('.iv-tags-input'));
  tags?.addEventListener('change', () =>
    data.onMark?.({
      tags: tags.value
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean)
        .slice(0, 50),
    })
  );
}
