// A11-PERF-9: Kib's streamed reply is drawn ten times a second at most, not once a token; the thinking
// text is added to, not escaped and replaced whole.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { appendLines, framePainter } from '../components/management/stream-paint.js';
import { sendAiChatMessage } from '../components/management.js';

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  delete window.__forceAiStreamingTest;
  document.body.innerHTML = '';
});

describe('framePainter', () => {
  it('draws the first change at once and the next ones together, ten times a second at most', () => {
    vi.useFakeTimers();
    let clock = 1000;
    const paint = vi.fn();
    const p = framePainter(paint, () => clock);
    p.queue();
    expect(paint).toHaveBeenCalledTimes(1);
    clock += 40;
    p.queue();
    p.queue();
    vi.advanceTimersByTime(59);
    expect(paint).toHaveBeenCalledTimes(1);
    clock += 60;
    vi.advanceTimersByTime(1);
    expect(paint).toHaveBeenCalledTimes(2);
    clock += 500; // a quiet while: the next change is drawn at once
    p.queue();
    expect(paint).toHaveBeenCalledTimes(3);
  });

  it('flush draws what waits now and only once; cancel forgets it', () => {
    vi.useFakeTimers();
    const paint = vi.fn();
    const p = framePainter(paint);
    p.flush(); // nothing waits
    expect(paint).not.toHaveBeenCalled();
    p.queue();
    p.queue();
    p.flush();
    expect(paint).toHaveBeenCalledTimes(2);
    vi.advanceTimersByTime(500);
    expect(paint).toHaveBeenCalledTimes(2); // the timer it waited for draws nothing more
    p.queue();
    p.queue();
    p.cancel();
    p.cancel();
    vi.advanceTimersByTime(500);
    expect(paint).toHaveBeenCalledTimes(3);
  });
});

describe('appendLines', () => {
  it('adds text with a line break for each new line, as the escaped text showed it', () => {
    const el = document.createElement('div');
    appendLines(el, 'a <b>');
    appendLines(el, '\nnext');
    appendLines(el, '');
    expect(el.textContent).toBe('a <b>next');
    expect(el.querySelectorAll('br')).toHaveLength(1);
    expect(el.querySelector('b')).toBeNull();
  });
});

/** A stream that sends its chunks one read each, then ends. */
function stream(chunks) {
  const enc = new TextEncoder();
  let i = 0;
  return {
    getReader() {
      return {
        read: () =>
          Promise.resolve(i < chunks.length ? { value: enc.encode(chunks[i++]), done: false } : { done: true }),
        cancel() {},
      };
    },
  };
}

describe('the streamed reply', () => {
  it('draws hundreds of tokens a few times, not once each, and ends with the whole answer', async () => {
    document.body.innerHTML = `
      <textarea id="ai-chat-input"></textarea>
      <button id="btn-ai-chat-send"></button>
      <button id="btn-ai-chat-stop" hidden></button>
      <div id="ai-chat-messages-list"></div>`;
    window.__forceAiStreamingTest = true;
    const words = Array.from({ length: 300 }, (_, i) => `w${i} `);
    const think = Array.from({ length: 50 }, (_, i) => `t${i}${i % 10 === 9 ? '\n' : ' '}`);
    const chunk =
      think.map((tok) => `event: think\ndata: ${JSON.stringify({ token: tok })}\n\n`).join('') +
      words.map((tok) => `event: token\ndata: ${JSON.stringify({ token: tok })}\n\n`).join('');
    vi.spyOn(window, 'fetch').mockResolvedValue(/** @type {any} */ ({ ok: true, status: 200, body: stream([chunk]) }));
    let replyWrites = 0;
    const desc = Object.getOwnPropertyDescriptor(Element.prototype, 'innerHTML');
    vi.spyOn(Element.prototype, 'innerHTML', 'set').mockImplementation(function (v) {
      if (/** @type {Element} */ (this).classList?.contains('ai-chat-reply-body')) replyWrites += 1;
      desc.set.call(this, v);
    });
    const res = await sendAiChatMessage('tell me a story');
    expect(res.reply).toBe(words.join(''));
    // the first token at once, the rest when the stream ended: never 300 redraws
    expect(replyWrites).toBeLessThanOrEqual(3);
    const list = document.getElementById('ai-chat-messages-list');
    expect(list.textContent).toContain('w299');
    const thought = list.querySelector('.ai-thought-content');
    expect(thought.textContent).toBe(think.join('').replace(/\n/g, ''));
    expect(thought.querySelectorAll('br')).toHaveLength(5);
  });
});
