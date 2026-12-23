/**
 * What compression saves on a pool (later-compression): the line on its card in Settings › Storage
 * and the item in its details. From the pools answer: ZFS's own numbers, read with the pool rows; a
 * btrfs pool's would need a walk over every file, so it says they are not shown.
 */
import { formatBytes, formatNumber } from '../format.js';
import { t } from '../i18n.js';

const ratioOf = (s) => formatNumber(Number(s?.ratio) || 1, { minimumFractionDigits: 1, maximumFractionDigits: 1 });

/** "Compression saves 120 GB (1.4×)", or '' while it saves nothing or the pool can't say. */
export function savingsLine(p) {
  const s = p?.compress_savings;
  if (!s?.shown || !(Number(s.saved_bytes) > 0)) return '';
  return t('psave.line', 'Compression saves {size} ({ratio}×)', {
    size: formatBytes(s.saved_bytes),
    ratio: ratioOf(s),
  });
}

/** The same for the pool's details, which also say why there is no number: compression off, nothing
 *  saved yet, or a filesystem that can't tell here. '' for a pool with no compression at all. */
export function savingsDetail(p) {
  const s = p?.compress_savings;
  if (!s) return '';
  if (!s.shown) return t('psave.unknown', 'Compression savings: not shown on this pool');
  if (Number(s.saved_bytes) > 0) return savingsLine(p);
  return String(p?.compression || 'off') === 'off'
    ? t('psave.off', 'Compression: off')
    : t('psave.none', 'Compression saves nothing yet');
}

/** A shared folder that is its own ZFS dataset: what its compression saves on the drives. */
export function shareSavings(info) {
  const saved = Number(info?.saved_bytes);
  return saved > 0 ? t('psave.share', 'Saves {size} on the drives', { size: formatBytes(saved) }) : '';
}
