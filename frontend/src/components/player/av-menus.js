/** The sound-track and quality menus. A new sound track restarts the stream at the same second
 *  (&audio=N), except where the browser switches tracks itself (Safari's audioTracks) or the NAS's
 *  HLS stream carries every track (all audio tracks in one stream: hls.js switches at once). */
import { t } from '../../i18n.js';
import { audioPlaysHere, codecName } from '../media-support.js';
import { closeMenu, openMenu } from './menu.js';
import { formatDuration } from '../media-support.js';
import { chapterAt } from './timeline.js';
import { AUDIO_DELAY_MAX_MS, AUDIO_DELAY_MIN_MS } from './night.js';
import { savePrefs } from './prefs.js';
import { audioTracks, defaultAudio } from './plan.js';
import { langName, normLang } from './subtitles.js';

export function channelsName(n) {
  if (n === 1) return t('player.mono', 'Mono');
  if (n === 2) return t('player.stereo', 'Stereo');
  if (n === 6) return '5.1';
  if (n === 8) return '7.1';
  return n ? t('player.channels', '{n, plural, one {# channel} other {# channels}}', { n }) : '';
}

export function trackLabel(a, i) {
  const name = langName(a.language) || t('player.track_n', 'Track {n}', { n: i + 1 });
  const parts = [name, a.title || '', channelsName(a.channels), codecName(a.codec)].filter(Boolean);
  // a title such as "Stereo" says what the channel count says: show it once
  return parts.filter((p, i) => parts.findIndex((x) => x.toLowerCase() === p.toLowerCase()) === i).join(' · ');
}

/** The track the person picked last time in this language, else the file's default. */
export function initialAudio(tracks, prefs) {
  const want = prefs && prefs.audioLang;
  const hit = want ? tracks.find((a) => normLang(a.language) === want) : null;
  return hit || defaultAudio(tracks);
}

/** The browser's own audio tracks (Safari) can switch without a restart when they match the file's. */
function nativeSwitch(media, tracks, pos) {
  const list = /** @type {any} */ (media).audioTracks;
  if (!list || list.length !== tracks.length) return false;
  for (let i = 0; i < list.length; i++) list[i].enabled = i === pos;
  return true;
}

export function switchAudio(P, a) {
  const tracks = audioTracks(P.info);
  const pos = tracks.indexOf(a);
  Object.assign(P.prefs, savePrefs({ audioLang: normLang(a.language) || null }));
  P.setAudio(a);
  const instant = P.plan.kind === 'hls' && Boolean(P.hlsAudio?.(a));
  if (instant || ((P.plan.kind === 'direct' || P.plan.kind === 'hls') && nativeSwitch(P.media, tracks, pos))) {
    P.announce(t('player.audio_now', 'Sound: {name}', { name: trackLabel(a, pos) }));
    return;
  }
  P.replan({ audio: a.index });
  P.announce(t('player.audio_now', 'Sound: {name}', { name: trackLabel(a, pos) }));
}

export function audioMenu(P, btn, focusKey = null) {
  const tracks = audioTracks(P.info);
  const current = P.currentAudio();
  const items = tracks.map((a, i) => ({
    label: trackLabel(a, i),
    hint: audioPlaysHere(a.codec, P.probe) ? '' : t('player.converted', 'converted'),
    checked: current === a,
    onSelect: () => switchAudio(P, a),
  }));
  const sections = tracks.length ? [{ title: t('player.audio', 'Sound track'), items }] : [];
  if (tracks.some((a) => (a.channels || 0) > 2)) {
    sections.push({
      title: t('player.surround_title', 'When this Kiboto converts the sound'),
      items: [
        {
          label: t('player.surround', 'Keep surround sound (5.1)'),
          checked: Boolean(P.prefs.surround),
          onSelect: () => {
            Object.assign(P.prefs, savePrefs({ surround: !P.prefs.surround }));
            if (P.plan.kind === 'live' || P.plan.kind === 'hls') P.replan({ channels: P.prefs.surround ? 6 : null });
          },
        },
      ],
    });
  }
  sections.push({ title: t('player.night_title', 'Night mode'), items: [nightItem(P)] });
  if (typeof P.nudgeAudioDelay === 'function') {
    const ms = Math.max(AUDIO_DELAY_MIN_MS, Number(P.audioDelayMs?.() || 0));
    const msText = ms > 0 ? `+${ms} ms` : '0 ms';
    const reopen = (key, fn) => () => {
      fn();
      closeMenu();
      audioMenu(P, btn, key);
    };
    const atMin = ms <= AUDIO_DELAY_MIN_MS;
    const atMax = ms >= AUDIO_DELAY_MAX_MS;
    const syncItems = [
      {
        label: t('player.audio_sync_earlier', '50 ms earlier'),
        hint: msText,
        radio: false,
        key: 'async-earlier',
        keepOpen: true,
        disabled: atMin,
        title: atMin ? t('player.audio_sync_min', 'Audio delay is already at 0 ms') : '',
        onSelect: reopen(ms - 50 <= AUDIO_DELAY_MIN_MS ? 'async-later' : 'async-earlier', () => P.nudgeAudioDelay(-50)),
      },
      {
        label: t('player.audio_sync_later', '50 ms later'),
        hint: msText,
        radio: false,
        key: 'async-later',
        keepOpen: true,
        disabled: atMax,
        title: atMax ? t('player.audio_sync_max', 'Audio delay is at the 1000 ms maximum') : '',
        onSelect: reopen(ms + 50 >= AUDIO_DELAY_MAX_MS ? 'async-earlier' : 'async-later', () => P.nudgeAudioDelay(50)),
      },
    ];
    if (ms > 0) {
      syncItems.push({
        label: t('player.sync_zero', 'Reset timing'),
        hint: '',
        radio: false,
        key: 'async-zero',
        keepOpen: true,
        disabled: false,
        title: '',
        onSelect: reopen('async-later', () => P.nudgeAudioDelay(0)),
      });
    }
    sections.push({ title: t('player.audio_sync_title', 'Audio sync'), items: syncItems });
  }
  openMenu(btn, P.root, sections, t('player.audio', 'Sound track'), focusKey);
}

/** Interactive Chapters popover: jump directly to any chapter with current-chapter indicator. */
export function chaptersMenu(P, btn) {
  const list = P.chapters || [];
  if (!list.length) return;
  const active = chapterAt(list, P.now());
  const items = list.map((ch, i) => {
    const label = ch.title || t('player.chapter_n', 'Chapter {n}', { n: i + 1 });
    return {
      label,
      hint: formatDuration(Math.max(0, Math.floor(ch.start || 0))),
      checked: active === ch,
      onSelect: () => {
        P.seekTo(ch.start);
        P.announce(t('player.chapter_now', 'Chapter: {name}', { name: label }));
      },
    };
  });
  openMenu(btn, P.root, [{ title: t('player.chapters', 'Chapters'), items }], t('player.chapters', 'Chapters'));
}

/** Night mode's switch: loud scenes quieter, voices clearer; kept with the person's account. */
export function nightItem(P) {
  return {
    label: t('player.night', 'Quieter loud scenes, clearer voices'),
    checked: Boolean(P.prefs.night),
    onSelect: () => {
      Object.assign(P.prefs, savePrefs({ night: !P.prefs.night }));
      P.setNight(P.prefs.night);
      P.announce(P.prefs.night ? P.nightLine() : t('player.night_off', 'Night mode is off.'));
    },
  };
}

export function qualityLabel(q) {
  return (
    {
      auto: t('player.q_auto', 'Automatic'),
      original: t('player.q_original', 'Original'),
      1080: '1080p',
      720: '720p',
      phone: t('player.q_phone', 'Phone (small)'),
    }[q] || q
  );
}

export function qualityMenu(P, btn) {
  const cur = P.choice.q || 'auto';
  const items = ['auto', 'original', '1080', '720', 'phone'].map((q) => ({
    label: qualityLabel(q),
    checked: cur === q,
    onSelect: () => {
      Object.assign(P.prefs, savePrefs({ quality: q === 'auto' ? null : q }));
      P.replan({ q: q === 'auto' ? null : q });
      P.announce(t('player.quality_now', 'Quality: {q}', { q: qualityLabel(q) }));
    },
  }));
  openMenu(btn, P.root, [{ title: t('player.quality', 'Quality'), items }], t('player.quality', 'Quality'));
}
