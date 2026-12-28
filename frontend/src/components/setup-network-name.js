/**
 * The name given in the first setup also becomes the machine's address on Kiboto OS ("Beach House" is
 * found at beach-house.local), through the same rename as About and name (PUT /api/network/nas-name).
 * Setup shows the address under the field before Next. Only a first setup may give one, and only while
 * the machine still has the address it was installed with; a guest's address belongs to its host.
 */
import { api } from '../api.js';
import { getLanguage, loadTexts, t } from '../i18n.js';
import { showToast } from '../toast.js';

await loadTexts('setup');

const PLAIN = { ß: 'ss', æ: 'ae', œ: 'oe', ø: 'o', đ: 'd', ð: 'd', þ: 'th', ł: 'l', ı: 'i' };
const GERMAN = { ä: 'ae', ö: 'oe', ü: 'ue' };

/** The network name made from a server's name: small letters, digits and dashes; '' when none is left. */
export function networkNameFrom(label, lang = getLanguage()) {
  const swap = lang === 'de' ? { ...PLAIN, ...GERMAN } : PLAIN;
  const name = String(label || '')
    .normalize('NFC')
    .toLowerCase()
    .replace(/[^\x00-\x7f]/g, (c) => swap[c] ?? c)
    .normalize('NFKD')
    .replace(/[\u0300-\u036f'’`]/g, '')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+/, '')
    .slice(0, 63)
    .replace(/-+$/, '');
  return name === 'localhost' ? '' : name;
}

let _net = null;
/** What GET /api/system/machine says about the network name: {address, name, free}; null on a guest.
 * The address is the one it answers to: name-2.local where another device has the name. */
export function setNetworkName(net) {
  _net = net && net.address ? net : null;
}

/** The new network name setup would give, or '' when it gives none. */
export function nameToGive(label, firstRun) {
  if (!_net?.free || !firstRun) return '';
  const name = networkNameFrom(label);
  return name === (_net.name || _net.address.replace(/\.local$/, '')) ? '' : name;
}

/** The line under the name field: the address this machine will have. '' where the host decides that. */
export function addressLine(label, firstRun) {
  if (!_net) return '';
  const now = _net.address;
  if (!firstRun || !_net.free)
    return t(
      'setup.address_stays',
      'Its address on your network stays {address}. You can change it under About and name.',
      {
        address: now,
      }
    );
  const name = nameToGive(label, firstRun);
  if (name)
    return t('setup.address_will_be', 'On your network you will find it at {address}. {old} keeps working.', {
      address: `${name}.local`,
      old: now,
    });
  if (String(label || '').trim() && !networkNameFrom(label))
    return t(
      'setup.address_no_letters',
      'On your network it stays at {address}: an address needs letters from a to z or digits.',
      {
        address: now,
      }
    );
  return t('setup.address_is', 'On your network you find it at {address}.', { address: now });
}

let _firstRun = () => false;
/** Writes the line under the field for what is typed now. */
export function sayAddress() {
  const field = /** @type {HTMLInputElement | null} */ (document.getElementById('setup-server-name'));
  const line = document.getElementById('setup-server-address');
  if (!field || !line) return;
  line.textContent = addressLine(field.value, _firstRun());
  line.hidden = !line.textContent;
}

/** Keeps the line right while the name is typed; `firstRun` says whether this is the first setup. */
export function wireAddressLine(firstRun) {
  _firstRun = firstRun;
  document.getElementById('setup-server-name')?.addEventListener('input', sayAddress);
}

const LOOKS = 15; // a second apart
const wait = () => new Promise((r) => setTimeout(r, 1000));

/**
 * How the rename stands after a failed answer. The name service starts again for a new name, so this
 * page's own address can be gone for a moment: the look is repeated until it answers and has asked the
 * network. `answered`: Kiboto itself sent the error (not a proxy), so its first word counts.
 */
async function lookAgain(name, answered) {
  let st = null;
  for (let i = 0; i < LOOKS; i++) {
    st = (await api.get('/api/network/nas-name').catch(() => null)) || st;
    const settled = st?.name === name ? st.running !== false && st.checked !== false : st && i > 3;
    if (settled || (st && answered)) return st;
    await wait();
  }
  return st;
}

/**
 * Gives the machine its address, as the last thing setup does: the name service starts again for it.
 * Says the address it really got (another device may have the name, and this one is then name-2), or
 * that the name is saved and not answered to yet, or why it stayed.
 */
export async function giveNetworkName(label, firstRun) {
  const name = nameToGive(label, firstRun);
  if (!name) return '';
  const old = _net.address;
  let error = '';
  let st;
  try {
    st = await api.put('/api/network/nas-name', { name, first: true });
  } catch (err) {
    error = err instanceof Error ? err.message : String(err);
    st = await lookAgain(name, Boolean(/** @type {{ body?: any }} */ (err)?.body?.error)); // it may be saved all the same
  }
  const wanted = `${name}.local`;
  const address = String(st?.address || '');
  if (!st) {
    showToast(
      t('setup.address_unsure', 'No answer since the rename. Open {address}, or {old} if that does not open.', {
        address: wanted,
        old,
      }),
      'warning'
    );
    return '';
  }
  if (st.name !== name) {
    // named elsewhere meanwhile: nothing changed
    if (!error) return address;
    showToast(t('setup.address_failed', 'The address stays {address}: {error}', { address: old, error }), 'warning');
    return '';
  }
  if (st.enabled === false) return ''; // it answers to no name here, by choice
  if (st.error || st.running === false || st.checked === false) {
    showToast(
      t(
        'setup.address_later',
        'The name is saved, but {address} does not open this Kiboto yet. It tries again at its next start.',
        { address: wanted }
      ),
      'warning'
    );
    return '';
  }
  const said = [
    address === wanted
      ? t('setup.address_now', 'This Kiboto is now at {address}.', { address })
      : t('setup.address_taken', 'Another device here has {wanted}, so this Kiboto is now at {address}.', {
          wanted,
          address,
        }),
  ];
  if (st.also_answers && !st.also_answers.includes(old.replace(/\.local$/, '')))
    said.push(t('setup.address_old_gone', '{old} does not open this Kiboto.', { old }));
  showToast(said.join(' '), 'success');
  setNetworkName({ address, name, free: false });
  return address;
}
