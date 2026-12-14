/** The timeline's extras: seek preview pictures (a trickplay WebVTT), chapter marks and "Skip intro". */

const XYWH = /#xywh=(\d+),(\d+),(\d+),(\d+)$/;
const TIME = /(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})/;

function seconds(stamp) {
  const m = TIME.exec(stamp || '');
  if (!m) return NaN;
  return (Number(m[1]) || 0) * 3600 + Number(m[2]) * 60 + Number(m[3]) + Number(m[4].padEnd(3, '0')) / 1000;
}

/** A trickplay WebVTT (cue text "sprite.jpg#xywh=0,0,160,90") to [{start, end, url, x, y, w, h}]. */
export function parseThumbVtt(text, base = '') {
  const out = [];
  const blocks = String(text || '')
    .replace(/\r\n?/g, '\n')
    .split(/\n{2,}/);
  for (const block of blocks) {
    const lines = block.split('\n');
    const at = lines.findIndex((l) => l.includes('-->'));
    if (at < 0 || !lines[at + 1]) continue;
    const [a, b] = lines[at].split('-->');
    const ref = lines[at + 1].trim();
    const m = XYWH.exec(ref);
    const file = m ? ref.slice(0, m.index) : ref;
    let url = file;
    if (!/^(\/|https?:)/.test(file) && base) url = base.slice(0, base.lastIndexOf('/') + 1) + file;
    if (!url.startsWith('/')) continue; // only pictures from this server
    out.push({
      start: seconds(a),
      end: seconds(b),
      url,
      x: m ? Number(m[1]) : 0,
      y: m ? Number(m[2]) : 0,
      w: m ? Number(m[3]) : 0,
      h: m ? Number(m[4]) : 0,
    });
  }
  return out.filter((c) => Number.isFinite(c.start) && Number.isFinite(c.end));
}

export function thumbAt(list, time) {
  if (!list || !list.length) return null;
  return (
    list.find((c) => time >= c.start && time < c.end) || (time >= list[list.length - 1].start ? list.at(-1) : null)
  );
}

export function chaptersOf(info) {
  const list = Array.isArray(info && info.chapters) ? info.chapters : [];
  return list
    .filter((c) => c && Number.isFinite(Number(c.start)))
    .map((c) => ({ start: Number(c.start), end: Number(c.end) || 0, title: String(c.title || '') }));
}

export function chapterAt(chapters, time) {
  return chapters.find((c) => time >= c.start && (c.end ? time < c.end : true)) || null;
}

const INTRO = /^(intro|opening|op|opening credits|vorspann|générique|generique|introducción|片头)$/i;

export const isIntro = (title) => INTRO.test(String(title || '').trim());

/**
 * The intro being played, when it has an end to skip to. An intro marked by hand (range = the file's
 * details' `intro`, source "marked") is the only one; without one, a chapter named as the intro, else
 * one found by comparing the season's episodes (source "found").
 */
export function introAt(chapters, time, range = null) {
  const r = range && Number(range.end) > Number(range.start) ? range : null;
  const inRange = r && time >= r.start && r.end > time + 1 ? r : null;
  if (r && r.source === 'marked') return inRange;
  const c = chapterAt(chapters, time);
  return (c && isIntro(c.title) && c.end > time + 1 ? c : null) || inRange;
}

/** Marks for the scrub bar: [{pct, title}] (not the first chapter at 0). */
export function chapterMarks(chapters, duration) {
  if (!duration) return [];
  return chapters
    .filter((c) => c.start > 0.5 && c.start < duration)
    .map((c) => ({ pct: Math.round((c.start / duration) * 1000) / 10, title: c.title }));
}
