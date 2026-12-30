/**
 * Deterministic local Natural Language Quick Add parser for Calendar (Wave 2).
 *
 * 100% local, zero network calls, zero ReDoS (strict bounded length <= 240 chars and
 * simple anchored/non-backtracking token patterns). Examples:
 *   - "Dentist tomorrow 3pm"
 *   - "Team standup every Mon 9:30am for 30m"
 *   - "Dinner Fri 7pm-9pm at Mario's"
 *   - "Call Mom May 14 11am"
 *   - "Pay rent monthly on 2026-06-01"
 */

const MAX_INPUT = 240;

const MONTHS = {
  jan: 1,
  january: 1,
  feb: 2,
  february: 2,
  mar: 3,
  march: 3,
  apr: 4,
  april: 4,
  may: 5,
  jun: 6,
  june: 6,
  jul: 7,
  july: 7,
  aug: 8,
  august: 8,
  sep: 9,
  sept: 9,
  september: 9,
  oct: 10,
  october: 10,
  nov: 11,
  november: 11,
  dec: 12,
  december: 12,
};

// Map lowercase day token -> [JS getDay() 0=Sun..6=Sat, RFC5545 BYDAY code]
const WEEKDAYS = {
  sun: [0, 'SU'],
  sunday: [0, 'SU'],
  mon: [1, 'MO'],
  monday: [1, 'MO'],
  tue: [2, 'TU'],
  tues: [2, 'TU'],
  tuesday: [2, 'TU'],
  wed: [3, 'WE'],
  weds: [3, 'WE'],
  wednesday: [3, 'WE'],
  thu: [4, 'TH'],
  thur: [4, 'TH'],
  thurs: [4, 'TH'],
  thursday: [4, 'TH'],
  fri: [5, 'FR'],
  friday: [5, 'FR'],
  sat: [6, 'SA'],
  saturday: [6, 'SA'],
};

function pad2(n) {
  return String(Math.max(0, Math.floor(n))).padStart(2, '0');
}

/** @param {Date} d */
function isoDate(d) {
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
}

/** @param {Date} d @param {number} days */
/** Builds a local Date only if (y, mo, dy) is an exact valid calendar date (no rollover). */
function validLocalDate(y, mo, dy) {
  if (!Number.isInteger(y) || !Number.isInteger(mo) || !Number.isInteger(dy)) return null;
  if (mo < 1 || mo > 12 || dy < 1 || dy > 31) return null;
  const d = new Date(y, mo - 1, dy);
  if (d.getFullYear() !== y || d.getMonth() !== mo - 1 || d.getDate() !== dy) return null;
  return d;
}

function addDaysDate(d, days) {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate() + days);
}

/** @param {number} mins */
function fmtTime(mins) {
  const clamped = Math.max(0, Math.min(23 * 60 + 59, Math.round(mins)));
  return `${pad2(Math.floor(clamped / 60))}:${pad2(clamped % 60)}`;
}

/**
 * Parses a single time token like "3pm", "9:30am", "15:00", "noon", "midnight".
 * @param {string} hStr
 * @param {string} mStr
 * @param {string} mer
 * @returns {number | null} minutes since midnight
 */
function toMinutes(hStr, mStr, mer) {
  let h = Number(hStr);
  const m = mStr ? Number(mStr) : 0;
  if (!Number.isFinite(h) || !Number.isFinite(m) || m < 0 || m > 59) return null;
  const ap = (mer || '').toLowerCase();
  if (ap === 'pm') {
    if (h < 1 || h > 12) return null;
    if (h < 12) h += 12;
  } else if (ap === 'am') {
    if (h < 1 || h > 12) return null;
    if (h === 12) h = 0;
  } else if (h < 0 || h > 23) {
    return null;
  }
  return h * 60 + m;
}

/** Next calendar date matching JS weekday (0=Sun..6=Sat); if forceNext, skips today/this week. */
function nextWeekday(ref, targetDow, forceNext = false) {
  const cur = ref.getDay();
  let diff = (targetDow - cur + 7) % 7;
  if (diff === 0 && forceNext) diff = 7;
  else if (forceNext && diff < 7) diff += 7;
  return addDaysDate(ref, diff);
}

/**
 * Parses a free-form natural language event phrase deterministically.
 *
 * @param {string} rawInput
 * @param {Date} [refDate]
 * @returns {{
 *   valid: boolean,
 *   title: string,
 *   date: string,
 *   end_date: string,
 *   time: string,
 *   end_time: string,
 *   all_day: boolean,
 *   location: string,
 *   repeat: { freq: string, every: number, days: string[], until: string, count: number },
 * }}
 */
export function parseQuickEvent(rawInput, refDate = new Date()) {
  const input = String(rawInput || '')
    .slice(0, MAX_INPUT)
    .trim();
  const base = new Date(refDate.getFullYear(), refDate.getMonth(), refDate.getDate());
  const emptyRepeat = { freq: '', every: 1, days: [], until: '', count: 0 };

  if (!input) {
    return {
      valid: false,
      title: '',
      date: isoDate(base),
      end_date: isoDate(base),
      time: '',
      end_time: '',
      all_day: true,
      location: '',
      repeat: emptyRepeat,
    };
  }

  let work = input;
  let targetDate = null;
  let startMin = null;
  let endMin = null;
  let durationMin = null;
  let location = '';
  const repeat = { ...emptyRepeat, days: [] };

  // 1. Extract location ("at <Place>" or "@ <Place>") near the end when NOT a clock time
  // Non-backtracking: match last occurrence of " at " or " @ " followed by non-time text
  const locMatch = work.match(/(?:^|\s)(?:at|@)\s+([^@\n]{2,80})$/i);
  if (locMatch) {
    const candidate = locMatch[1].trim();
    const looksLikeTime = /^(?:\d{1,2}(?::\d{2})?\s*(?:am|pm)?|noon|midnight)\b/i.test(candidate);
    if (!looksLikeTime && candidate.length >= 2) {
      location = candidate.replace(/[.,;]+$/, '').trim();
      work = work.slice(0, locMatch.index).trim();
    }
  }

  // 2. Extract recurrence ("every day", "daily", "every weekday", "every Mon, Wed", "every week", "weekly", "monthly", "yearly")
  const recDayList = work.match(
    /\bevery\s+((?:mon(?:day)?|tue(?:s(?:day)?)?|wed(?:s|nesday)?|thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)(?:\s*(?:,|and|&)\s*(?:mon(?:day)?|tue(?:s(?:day)?)?|wed(?:s|nesday)?|thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?))*)\b/i
  );
  if (recDayList) {
    const tokens = recDayList[1]
      .toLowerCase()
      .split(/[\s,&]+/)
      .filter(Boolean);
    const codes = [];
    let firstDow = null;
    for (const tok of tokens) {
      if (tok === 'and') continue;
      const entry = WEEKDAYS[tok];
      if (entry) {
        if (firstDow === null) firstDow = entry[0];
        if (!codes.includes(entry[1])) codes.push(entry[1]);
      }
    }
    if (codes.length) {
      repeat.freq = 'weekly';
      repeat.days = codes;
      if (targetDate === null && firstDow !== null) targetDate = nextWeekday(base, firstDow, false);
      work = `${work.slice(0, recDayList.index)} ${work.slice(recDayList.index + recDayList[0].length)}`.trim();
    }
  } else {
    const recSimple = work.match(
      /\b(?:every\s+(day|weekday|weekdays|week|month|year)|(daily|weekly|monthly|yearly))\b/i
    );
    if (recSimple) {
      const kw = (recSimple[1] || recSimple[2] || '').toLowerCase();
      if (kw === 'day' || kw === 'daily') {
        repeat.freq = 'daily';
      } else if (kw === 'weekday' || kw === 'weekdays') {
        repeat.freq = 'weekly';
        repeat.days = ['MO', 'TU', 'WE', 'TH', 'FR'];
      } else if (kw === 'week' || kw === 'weekly') {
        repeat.freq = 'weekly';
      } else if (kw === 'month' || kw === 'monthly') {
        repeat.freq = 'monthly';
      } else if (kw === 'year' || kw === 'yearly') {
        repeat.freq = 'yearly';
      }
      work = `${work.slice(0, recSimple.index)} ${work.slice(recSimple.index + recSimple[0].length)}`.trim();
    }
  }

  // 3. Extract duration ("for 30m", "for 45 min", "for 1.5h", "for 2 hours")
  const durMatch = work.match(/\bfor\s+(\d+(?:\.\d+)?)\s*(h|hr|hrs|hour|hours|m|min|mins|minute|minutes)\b/i);
  if (durMatch) {
    const val = Number(durMatch[1]);
    const unit = durMatch[2].toLowerCase();
    if (Number.isFinite(val) && val > 0) {
      durationMin = unit.startsWith('h') ? Math.round(val * 60) : Math.round(val);
      durationMin = Math.max(15, Math.min(12 * 60, durationMin));
    }
    work = `${work.slice(0, durMatch.index)} ${work.slice(durMatch.index + durMatch[0].length)}`.trim();
  }

  // 4. Extract time range ("7pm-9pm", "9:30am - 10:15am", "14:00 to 15:30")
  const rangeMatch = work.match(
    /\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*(?:-|–|—|\bto\b)\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b/i
  );
  if (rangeMatch && (rangeMatch[3] || rangeMatch[6] || rangeMatch[2] || rangeMatch[5])) {
    const merEnd = rangeMatch[6] || '';
    const merStart = rangeMatch[3] || merEnd;
    const s = toMinutes(rangeMatch[1], rangeMatch[2] || '', merStart);
    const e = toMinutes(rangeMatch[4], rangeMatch[5] || '', merEnd);
    if (s !== null && e !== null) {
      startMin = s;
      endMin = e > s ? e : Math.min(23 * 60 + 59, s + 60);
      work = `${work.slice(0, rangeMatch.index)} ${work.slice(rangeMatch.index + rangeMatch[0].length)}`.trim();
    }
  }

  // 5. Extract single time ("3pm", "9:30am", "15:00", "noon", "midnight")
  if (startMin === null) {
    const namedTime = work.match(/\b(?:at\s+)?(noon|midnight)\b/i);
    if (namedTime) {
      startMin = namedTime[1].toLowerCase() === 'noon' ? 12 * 60 : 0;
      work = `${work.slice(0, namedTime.index)} ${work.slice(namedTime.index + namedTime[0].length)}`.trim();
    } else {
      const singleTime = work.match(
        /\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b|\b(?:at\s+)?([01]?\d|2[0-3]):([0-5]\d)\b/i
      );
      if (singleTime) {
        const s = singleTime[3]
          ? toMinutes(singleTime[1], singleTime[2] || '', singleTime[3])
          : toMinutes(singleTime[4], singleTime[5], '');
        if (s !== null) {
          startMin = s;
          work = `${work.slice(0, singleTime.index)} ${work.slice(singleTime.index + singleTime[0].length)}`.trim();
        }
      }
    }
  }

  // 6. Extract date: ISO YYYY-MM-DD (reject impossible dates like 2026-02-30)
  const isoMatch = work.match(/\b(?:on\s+)?(\d{4})-(\d{2})-(\d{2})\b/i);
  if (isoMatch) {
    const d = validLocalDate(Number(isoMatch[1]), Number(isoMatch[2]), Number(isoMatch[3]));
    if (d) {
      targetDate = d;
      work = `${work.slice(0, isoMatch.index)} ${work.slice(isoMatch.index + isoMatch[0].length)}`.trim();
    }
  }

  // 7. Extract date: relative ("today", "tomorrow", "tmrw")
  if (targetDate === null) {
    const relMatch = work.match(/\b(today|tomorrow|tmrw)\b/i);
    if (relMatch) {
      const kw = relMatch[1].toLowerCase();
      targetDate = kw === 'today' ? base : addDaysDate(base, 1);
      work = `${work.slice(0, relMatch.index)} ${work.slice(relMatch.index + relMatch[0].length)}`.trim();
    }
  }

  // 8. Extract date: Month Day ("May 14", "May 14, 2027") or Day Month ("14 May")
  if (targetDate === null) {
    const mdMatch = work.match(
      /\b(?:on\s+)?(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b/i
    );
    const dmMatch = !mdMatch
      ? work.match(
          /\b(?:on\s+)?(\d{1,2})(?:st|nd|rd|th)?\s+(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)(?:,?\s+(\d{4}))?\b/i
        )
      : null;
    const m = mdMatch || dmMatch;
    if (m) {
      const monthName = (mdMatch ? m[1] : m[2]).toLowerCase();
      const dayNum = Number(mdMatch ? m[2] : m[1]);
      const yearNum = m[3] ? Number(m[3]) : base.getFullYear();
      const mo = MONTHS[monthName];
      if (mo) {
        let d = validLocalDate(yearNum, mo, dayNum);
        if (d && !m[3] && d < base) {
          d = validLocalDate(yearNum + 1, mo, dayNum);
        }
        if (d) {
          targetDate = d;
          work = `${work.slice(0, m.index)} ${work.slice(m.index + m[0].length)}`.trim();
        }
      }
    }
  }

  // 9. Extract date: Weekday ("Fri", "next Monday", "on Wed")
  if (targetDate === null) {
    const dowMatch = work.match(
      /\b(?:(next|this)\s+|on\s+)?(mon(?:day)?|tue(?:s(?:day)?)?|wed(?:s|nesday)?|thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)\b/i
    );
    if (dowMatch) {
      const qual = (dowMatch[1] || '').toLowerCase();
      const entry = WEEKDAYS[dowMatch[2].toLowerCase()];
      if (entry) {
        targetDate = nextWeekday(base, entry[0], qual === 'next');
        work = `${work.slice(0, dowMatch.index)} ${work.slice(dowMatch.index + dowMatch[0].length)}`.trim();
      }
    }
  }

  // 10. Clean leftover dangling prepositions/punctuation from title
  const title = work
    .replace(/\s+/g, ' ')
    .replace(/^(?:on|at|for)\s+/i, '')
    .replace(/\s+(?:on|at|for)$/i, '')
    .replace(/^[-,:;]+|[-,:;]+$/g, '')
    .trim();

  const resolvedDate = isoDate(targetDate || base);
  const allDay = startMin === null;
  let finalStart = '';
  let finalEnd = '';
  if (!allDay && startMin !== null) {
    finalStart = fmtTime(startMin);
    const resolvedEnd = endMin !== null ? endMin : Math.min(23 * 60 + 59, startMin + (durationMin || 60));
    finalEnd = fmtTime(Math.max(startMin + 15, resolvedEnd));
  }

  return {
    valid: Boolean(title),
    title,
    date: resolvedDate,
    end_date: resolvedDate,
    time: finalStart,
    end_time: finalEnd,
    all_day: allDay,
    location,
    repeat,
  };
}
