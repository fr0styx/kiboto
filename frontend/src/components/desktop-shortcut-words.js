/**
 * What each place in Add a desktop shortcut is for, in the reader's language (later-shortcuts): the
 * description under each name, the word on its tag where the tag is a word (Docker, ZFS/Btrfs and NUT
 * stay names, in desktop-shortcuts.js), and the web address field's example. A locale part of its own
 * (dskdesc), loaded when the dialog first opens; desktop-shortcuts.js imports it with import().
 */
import { loadTexts, t } from '../i18n.js';

await loadTexts('dskdesc');

/** id → [description, tag word or ''] */
const WORDS = {
  'containers-desktop-icon': () => [t('dskdesc.apps', 'Install apps from the catalog and keep them up to date.'), ''],
  'storage-desktop-icon': () => [
    t('dskdesc.storage', 'Drive bays, storage pools, shared folders and cloud storage.'),
    '',
  ],
  'network-desktop-icon': () => [
    t('dskdesc.network', 'Network ports and their speed, bridges and the apps’ networks.'),
    '',
  ],
  'activity-desktop-icon': () => [
    t('dskdesc.performance', 'Processor, memory and temperatures, live and over time.'),
    t('dskdesc.b_performance', 'Load'),
  ],
  'activity-app-desktop-icon': () => [
    t('dskdesc.history', 'Sign-ins and changes, as far as your role may see them.'),
    '',
  ],
  'hardware-desktop-icon': () => [
    t('dskdesc.hardware', 'Fan profiles, quiet fan curves and the parts of the machine.'),
    t('dskdesc.b_hardware', 'Fans'),
  ],
  'ups-desktop-icon': () => [t('dskdesc.power', 'UPS battery health, time left on battery and power use.'), ''],
  'settings-desktop-icon': () => [
    t('dskdesc.security', 'Security check, sign-in rules, keys for apps and the firewall.'),
    t('dskdesc.b_security', 'Sign-in'),
  ],
  'notifications-desktop-icon': () => [
    t('dskdesc.alerts', 'Where alerts go (e-mail, Discord, Telegram, ntfy) and when.'),
    t('dskdesc.b_alerts', 'Alerts'),
  ],
};

/** A place's description and tag word in the reader's language; null for one this list doesn't hold. */
export function shortcutWords(/** @type {string} */ id) {
  const words = WORDS[/** @type {keyof typeof WORDS} */ (id)];
  if (!words) return null;
  const [desc, badge] = words();
  return { desc, badge };
}

/** The example under the web address field. */
export const addressExample = () => t('dskdesc.url_hint', 'http://homeassistant.local:8123 or https://…');
