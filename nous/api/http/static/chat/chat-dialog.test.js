/* =================================================================
   chat-dialog tests — dialog_request (Pi extension_ui_request) renders
   through N.Core.showDialog and answers POST /api/chat/<persona>/dialog.
   Covers: select (number stripped from label, original option posted),
   confirm いいえ, Esc cancel.
   ================================================================= */
import { loadCore, loadFile } from '../core/load-core.js';

const instances = [];
let N;

function tick() {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

function dialogCall() {
  return N.Core.api.mock.calls.find((c) => String(c[0]).indexOf('/dialog') !== -1);
}

function dialogBody() {
  const call = dialogCall();
  return call ? JSON.parse(call[1].body) : null;
}

function lastDialogOverlay() {
  const all = document.querySelectorAll('.confirm-overlay');
  return all[all.length - 1];
}

beforeAll(() => {
  loadCore();
  loadFile('sse.js');
  loadFile('modal.js');
  globalThis.DOMPurify = { sanitize: (html) => String(html) };
  globalThis.CSS = { escape: (s) => String(s) };
  N = window.Nous;
  window.S = { persona: 'p1' };
  N.Core.toast = vi.fn();
  N.Core.api = vi.fn();
  N.Chat = {
    state: { messages: [], streaming: false, attachments: [] },
    markdown: { render: (s) => '<p>' + s + '</p>' },
    history: { getSessionId: () => 'main', restore: vi.fn() },
  };
  for (const f of ['send/render.js', 'send/turn.js', 'send/pending.js', 'send/turn-events.js']) {
    loadFile('../chat/' + f);
  }
});

beforeEach(() => {
  document.body.innerHTML = '<div id="chat-messages"></div><div id="chat-status"></div>';
  window.S.persona = 'p1';
  N.Core._sseStreams = {};
  N.Core.api.mockReset();
  N.Core.api.mockResolvedValue({ resolved: true });
  N.Core.toast.mockClear();
  vi.stubGlobal('EventSource', class {
    constructor(url) {
      this.url = url;
      this._listeners = {};
      this.close = vi.fn();
      instances.push(this);
    }
    addEventListener(ev, fn) { (this._listeners[ev] = this._listeners[ev] || []).push(fn); }
    removeEventListener() {}
    emit(ev, data, id) {
      (this._listeners[ev] || []).forEach((fn) => fn({ data, lastEventId: id }));
    }
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

let seq = 0;
function chatStream() {
  instances.length = 0;
  seq = 0;
  N.Core.connectSSE('p1');
  return instances.find((s) => s.url.indexOf('/api/chat/p1/events') === 0);
}

function emit(es, evt) {
  seq += 1;
  es.emit('message', JSON.stringify(evt), String(seq));
}

describe('chat hub — dialog_request', () => {
  it('select renders number-stripped labels and posts the original option', async () => {
    const es = chatStream();
    emit(es, {
      type: 'dialog_request',
      id: 'd1',
      method: 'select',
      title: '色を選ぶ',
      message: 'どれにする？',
      options: ['1. Red — 赤を選ぶ', '2. Blue — 青を選ぶ'],
      timeout: 120,
    });
    await tick();
    const btns = lastDialogOverlay().querySelectorAll('.dialog-option');
    expect(btns.length).toBe(2);
    expect(btns[0].textContent).toBe('Red — 赤を選ぶ');
    expect(btns[0].dataset.value).toBe('1. Red — 赤を選ぶ');
    btns[0].click();
    await tick();
    expect(dialogCall()[0]).toBe('/api/chat/p1/dialog');
    expect(dialogCall()[1].method).toBe('POST');
    expect(dialogBody()).toEqual({ id: 'd1', value: '1. Red — 赤を選ぶ' });
  });

  it('confirm posts confirmed:false on いいえ', async () => {
    const es = chatStream();
    emit(es, {
      type: 'dialog_request',
      id: 'd2',
      method: 'confirm',
      title: '確認',
      message: '続けていい？',
      timeout: 120,
    });
    await tick();
    const no = lastDialogOverlay().querySelector('#dialog-no-btn');
    expect(no).toBeTruthy();
    no.click();
    await tick();
    expect(dialogBody()).toEqual({ id: 'd2', confirmed: false });
  });

  it('Esc posts cancelled:true', async () => {
    const es = chatStream();
    emit(es, {
      type: 'dialog_request',
      id: 'd3',
      method: 'select',
      title: '色を選ぶ',
      message: 'どれにする？',
      options: ['1. Red'],
      timeout: 120,
    });
    await tick();
    const overlay = lastDialogOverlay();
    overlay.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await tick();
    expect(dialogBody()).toEqual({ id: 'd3', cancelled: true });
  });
});
