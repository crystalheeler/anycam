// Behavioural test for the Enhanced View JS (2.6.3 live view, 2.6.5 changes).
// Loads the REAL vendored www/video-rtc.js as the base class, extracts the
// go2rtc block and the focus block from the built page script, and drives
// them with a fake clock and a stub DOM.
// Run: node tests/test_page.mjs <page.js> <video-rtc.js>   (tests/run_tests.py
// builds page.js from the real page and calls this)
import fs from 'node:fs';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';

const [pageJs, vrtcPath] = process.argv.slice(2);
let pass = 0, fail = 0;
const check = (name, cond, detail = '') => {
  if (cond) { pass++; console.log('  PASS  ' + name); }
  else { fail++; console.log('  FAIL  ' + name + (detail ? '  [' + detail + ']' : '')); }
};

// ── fake clock ───────────────────────────────────────────────────────────────
let now = 0, seq = 0;
const timers = new Map();
globalThis.setTimeout = (fn, ms) => { const id = ++seq; timers.set(id, {at: now + (ms || 0), fn, every: 0}); return id; };
globalThis.setInterval = (fn, ms) => { const id = ++seq; timers.set(id, {at: now + ms, fn, every: ms}); return id; };
globalThis.clearTimeout = globalThis.clearInterval = id => { timers.delete(id); };
function advance(ms) {
  const end = now + ms;
  for (;;) {
    let next = null;
    for (const [id, t] of timers) if (t.at <= end && (!next || t.at < next[1].at)) next = [id, t];
    if (!next) break;
    const [id, t] = next;
    now = t.at;
    if (t.every) t.at += t.every; else timers.delete(id);
    t.fn();
  }
  now = end;
}
const flush = () => new Promise(r => setImmediate(r));

// ── DOM stubs ────────────────────────────────────────────────────────────────
function el(id, extra = {}) {
  const cls = new Set();
  return Object.assign({id, style: {}, innerHTML: '', textContent: '', disabled: false,
    value: '', title: '', children: [], src: '',
    classList: {toggle(c, on) { on ? cls.add(c) : cls.delete(c); }, contains: c => cls.has(c)},
    appendChild(c) { this.children.push(c); c.parentNode = this; return c; },
    addEventListener() {}, removeAttribute(a) { if (a in this) this[a] = ''; },
    closest() { return null; }, remove() {}}, extra);
}
const DOM = {
  'focus-img': el('focus-img'), 'focus-video': el('focus-video'),
  'focus-info': el('focus-info'),
  'focus-classic-grp': el('focus-classic-grp', {style: {display: 'none'}}),
  'focus-overlay': el('focus-overlay', {style: {display: 'none'}}),
  'focus-loading': el('focus-loading', {style: {display: 'none'}}),
  'focus-loading-note': el('focus-loading-note'),
  'focus-warning': el('focus-warning', {style: {display: 'none'}}),
  'focus-warn-text': el('focus-warn-text'),
  'focus-controls': el('focus-controls', {dataset: {}}),
  // 4.5.0 (C37): the Quality menu
  'focus-quality-box': el('focus-quality-box', {style: {display: 'none'}}),
  'focus-quality': el('focus-quality', {dataset: {}}),
  // 3.4.0 (C17): the zone window
  'focus-zone-show': el('focus-zone-show', {checked: false}),
  'zone-svg': el('zone-svg', {classList: {add() {}, remove() {}, toggle() {}}, setAttribute() {},
                              setPointerCapture() {}}),
  'zone-still': el('zone-still'),
  'zone-panel': el('zone-panel', {getBoundingClientRect: () => ({left: 900, top: 56, width: 280, height: 400})}),
  'zone-hint': el('zone-hint', {classList: {toggle() {}}}), 'zone-list': el('zone-list'),
  'zone-only': el('zone-only', {checked: false}), 'zone-new': el('zone-new'),
  'zone-undo': el('zone-undo'), 'zone-close': el('zone-close'), 'zone-finish': el('zone-finish'),
  'zone-pause': el('zone-pause'), 'zone-cancel': el('zone-cancel'),
  // 3.7.0-rc2.0 (C22, D4)
  'zone-fold': el('zone-fold'), 'zone-head': el('zone-head', {setPointerCapture() {}}),
  'card-drop-line': el('card-drop-line', {style: {display: 'none'}}),
};
// 3.7.0-rc2.0: a browser's storage, for the zone window's place
const _store = {};
globalThis.localStorage = {getItem: k => (k in _store ? _store[k] : null), setItem: (k, v) => { _store[k] = String(v); }};
globalThis.innerWidth = 1200; globalThis.innerHeight = 800;
globalThis.addEventListener = () => {};
globalThis.HTMLElement = class { appendChild(c) { return c; } };
globalThis.WebSocket = {CONNECTING: 0, OPEN: 1, CLOSING: 2, CLOSED: 3};
// 3.0.1 (C10): a Chrome-like browser plays H.264 and H.265; __noH265 turns H.265 off.
globalThis.MediaSource = {isTypeSupported: t => !(globalThis.__noH265 && /hvc1|hev1/.test(t))};
globalThis.window = globalThis;
globalThis.location = {origin: 'https://ha.local'};
// HA's app panel: the page runs in its iframe.
const posted = [];
globalThis.parent = {postMessage: (msg, origin) => posted.push([msg, origin])};
// Touch-screen orientation query, flipped by the tests.
const mq = {matches: false, _l: [], addEventListener(t, f) { this._l.push(f); }};
globalThis.matchMedia = q => { mq.query = q; return mq; };
const rotate = land => { mq.matches = land; mq._l.forEach(f => f()); };
const registry = {};
globalThis.customElements = {get: n => registry[n], define: (n, c) => { registry[n] = c; }};
globalThis.document = {
  hidden: false,
  getElementById: id => DOM[id] || null,
  querySelector: () => null,
  querySelectorAll: () => [],
  createElement: tag => (registry[tag] ? new registry[tag]() : el(tag)),
  addEventListener() {},
};

// Load the real base class. It extends HTMLElement at evaluation time.
const vrtc = await import(pathToFileURL(vrtcPath).href);

// ── extract the blocks from the built page ───────────────────────────────────
const page = fs.readFileSync(pageJs, 'utf8');
const start = page.indexOf('/* ── go2rtc live view (2.6.3, Tier 2)');
const mid = page.indexOf('/* ── Focus / enhanced view');
const end = page.indexOf('/* ── Storage browser');
if (start < 0 || mid < 0 || end < 0) { console.log('could not locate the blocks'); process.exit(2); }
let block = page.slice(start, mid);
const focusBlock = page.slice(mid, end);
const importCall = "import(BASE + '/go2rtc/video-rtc.js')";
if (!block.includes(importCall)) { console.log('import call not found'); process.exit(2); }
block = block.replace(importCall, 'Promise.resolve(globalThis.__VRTC)');
globalThis.__VRTC = vrtc;

// Host globals the block expects from the rest of the page.
const calls = {toast: [], poll: [], fetch: [], keep: []};
Object.assign(globalThis, {
  BASE: '/api/hassio_ingress/TOKEN',
  showToast: (m, e) => calls.toast.push([m, !!e]),
  // Faithful to the real _startFocusBasic, whose first line sets _focusCamId.
  _startFocusBasic: (id) => { vm.runInThisContext('_focusCamId = ' + JSON.stringify(id));
                             calls.poll.push(id); return Promise.resolve(); },
  displayName: c => c.name,
  // 4.7.0 (C39, C41): the feed light and the keyframe reading live outside the block
  _kfStart: () => {}, _kfShow: () => {}, connFocusShow: () => {},
  _zoneBusy: () => false, _focusTimer: 0,        // 4.7.2 (B117): in the focus block
  laStop: () => {}, _laAsking: () => false, laNo: () => {},      // 5.0.0-rc19: in the player's part
  _focusLeaveStop: () => {},                     // 4.7.4 (B118): in the focus block
  _focusKeep: id => calls.keep.push(id),         // 5.0.0-rc2: in the focus block
  esc: s => String(s).replace(/</g, '&lt;'),
  fetch: async (url) => { calls.fetch.push(url); return {json: async () => globalThis.__nextInfo}; },
});
vm.runInThisContext('let _focusCamId = null;');
vm.runInThisContext(block);
const g = expr => vm.runInThisContext(expr);

console.log('\n[J] player class');
check('player module loads', await g('_go2rtcLoadPlayer()') === true);
const AnyCamVideo = registry['anycam-video'];
check("custom element 'anycam-video' defined", typeof AnyCamVideo === 'function');
check('AnyCamVideo extends the real VideoRTC', AnyCamVideo && AnyCamVideo.prototype instanceof vrtc.VideoRTC);
check('second load is cached, no second define', await g('_go2rtcLoadPlayer()') === true);
{
  const v = new AnyCamVideo(); const seen = [];
  v.onanycam = k => seen.push(k);
  v.wsState = WebSocket.OPEN; v.onclose();
  check('onclose: unexpected close is reported', seen.includes('close'));
  const w = new AnyCamVideo(); const seen2 = [];
  w.onanycam = k => seen2.push(k);
  w.wsState = WebSocket.CLOSED; w.onclose();
  check('onclose: intended close after WebRTC handoff is NOT reported', !seen2.includes('close'));
  const p = new AnyCamVideo(); p.oninit();
  check('oninit: blank poster set (no Android gray play icon)',
        typeof p.video.poster === 'string' && p.video.poster.startsWith('data:image/gif;base64,'));
  check('oninit: no controls, muted', p.video.controls === false && p.video.muted === true);
}

// ── session helpers ──────────────────────────────────────────────────────────
const cam = {id: 'cam1', name: 'Hikvision <PTZ>', stream_codec: 'hevc'};
let session = 100;
function mount(extra = {}) {
  calls.toast.length = calls.poll.length = 0;
  session++;
  g('_focusSession = ' + session);
  g(`_go2rtcMount('cam1', ${JSON.stringify(cam)}, ${JSON.stringify(Object.assign({stream: 's0', profile: 0, codec: 'hevc'}, extra))}, ${session})`);
  const s = g('_go2rtc');
  s.el.ondisconnect = () => { s._disconnected = true; };
  s.el.remove = () => { s._removed = true; };
  return s;
}
const ev = (k, v) => g(`_go2rtcEvent(${session}, ${JSON.stringify(k)}, ${JSON.stringify(v)})`);
const live = () => g('_go2rtc');
const declined = () => g('_go2rtcDeclined');
const loading = () => DOM['focus-loading'].style.display;

console.log('\n[K] mount');
let s = mount();
check('mount: video wrapper shown, JPEG image hidden',
      DOM['focus-video'].style.display === 'block' && DOM['focus-img'].style.display === 'none');
check('mount: player socket URL uses the ingress path + stream name',
      s.el.wsURL === 'wss://ha.local/api/hassio_ingress/TOKEN/go2rtc/ws?src=s0', s.el.wsURL);
check('mount: mode webrtc,mse, video and sound (C5)', s.el.mode === 'webrtc,mse' && s.el.media === 'video,audio');
check('mount: loading message shown', loading() === 'block');
check('info bar escapes the camera name', DOM['focus-info'].innerHTML.includes('Hikvision &lt;PTZ>'));
check('info bar says connecting before first frame', DOM['focus-info'].innerHTML.includes('connecting'));
check("info bar: no 'decoded on this device' text", !DOM['focus-info'].innerHTML.includes('decoded on this device'));

console.log('\n[L] fallback decisions before the first frame');
s = mount();
ev('open', ['mse', 'webrtc']);
ev('error', 'webrtc/offer: ICE failed');
check('WebRTC-only error does NOT fall back (MSE may still play)', live() && calls.poll.length === 0);
ev('error', 'mse: streams: codecs not matched: video:H265');
check('every attempted mode errored -> falls back', live() === null && calls.poll.length === 1);
check('codec failure IS remembered (same result on every open)', !!declined()['cam1']);
check('fallback toast is marked as an error', calls.toast.length === 1 && calls.toast[0][1] === true);
check('fallback tears down the player', s._disconnected && s._removed);
check('fallback restores the JPEG image',
      DOM['focus-img'].style.display === '' && DOM['focus-video'].style.display === 'none');
g("delete _go2rtcDeclined['cam1']");

s = mount();
ev('open', ['mse', 'webrtc']);
ev('error', 'anycam: go2rtc unreachable');
check('error naming no mode is fatal at once', live() === null && calls.poll.length === 1);
check('error naming no mode is NOT remembered', !declined()['cam1']);

s = mount();
ev('open', ['mse']);
ev('close');
check('one unexpected close before first frame: keep trying', live() !== null && calls.poll.length === 0);
ev('close');
check('second unexpected close: fall back', live() === null && calls.poll.length === 1);
check('dropped connection is NOT remembered', !declined()['cam1']);

// 3.7.2 (B39): the last picture stays while a stream starts again
{
  const v = new AnyCamVideo();
  // 4.7.0: go2rtc 1.11.0's player clears the source with removeAttribute('src')
  v.video = {videoWidth: 640, videoHeight: 360, poster: 'blank', src: 'blob:live', srcObject: null,
             removeAttribute(a) { this[a] = ''; }};
  const realCreate = document.createElement;
  const drawn = [];
  document.createElement = tag => tag === 'canvas'
    ? {getContext: () => ({drawImage: (...a) => drawn.push(a)}), toDataURL: () => 'data:image/jpeg;base64,LAST'}
    : realCreate(tag);
  v.ondisconnect();
  check('B39 a closing stream leaves its last picture as the poster',
        v.video.poster === 'data:image/jpeg;base64,LAST' && v.video.src === '' && drawn.length === 1
        && drawn[0][3] === 640 && drawn[0][4] === 360);
  v.video = {videoWidth: 0, videoHeight: 0, poster: 'blank'};
  v._keepPicture();
  check('B39 ... no picture yet: the poster stays as it was', v.video.poster === 'blank');
  v.video = {videoWidth: 3840, videoHeight: 2160, poster: 'blank'};
  drawn.length = 0;
  v._keepPicture();
  check('B39 ... a 4K picture is kept at 1280 wide', drawn[0][3] === 1280 && drawn[0][4] === 720);
  document.createElement = realCreate;
}

console.log('\n[M] watchdog (15 s since 3.7.2, B40)');
s = mount();
advance(14900);
check('no fall back at 14.9 s', live() !== null);
advance(200);
await flush(); await flush();   // 4.2.0 (B83): the cause is read first
check('falls back once 15 s pass with no video', live() === null && calls.poll.length === 1);
check('reason names the timeout', (calls.toast[0] || [''])[0].includes('no video within 15 s'));
check('B40 the message names the camera settings to change',
      (calls.toast[0] || [''])[0].includes('H.265+ or Smart Codec'));
check('B40 the add-on log is told', calls.fetch.some(u => /\/api\/live_fail$/.test(u)));
check('timeout is NOT remembered: next open tries live view again', !declined()['cam1']);

s = mount();
advance(12000);
s.el.video = {videoWidth: 0, readyState: 1, getVideoPlaybackQuality: () => ({totalVideoFrames: 0})};
ev('playing');
check('B41 Enhanced View: playing with no decoded frame does not count (Firefox MSE)',
      live() && live().played === false);
s.el.video = {videoWidth: 640, videoHeight: 360, readyState: 4, getVideoPlaybackQuality: () => ({totalVideoFrames: 1})};
ev('playing');
check('a smart-codec camera (keyframe every 12 s): first frame at 12 s plays live',
      live() && live().played === true);
check('loading message hidden on the first frame', loading() === 'none');

s = mount();
document.hidden = true;
advance(15100);
check('hidden tab: watchdog re-arms instead of failing', live() !== null);
document.hidden = false;
advance(15100);
await flush(); await flush();   // 4.2.0 (B83): the cause is read first
check('visible again: watchdog then fails normally', live() === null);

// 3.7.3 (B41): the size without a frame is not a first frame
s = mount();
s.el.video = {videoWidth: 1280, videoHeight: 720, readyState: 1,
              getVideoPlaybackQuality: () => ({totalVideoFrames: 0})};
advance(3000);
check('B41 a known size with no decoded frame is not played', live().played === false);

// 3.7.3 (B45): no picture over MSE: WebRTC, video only, then the classic view
calls.fetch.length = 0;
s = mount();
ev('open', ['mse', 'webrtc']);
ev('mode', 'MSE');
advance(15100);
const rtc = live();
check('B45 no picture over MSE in 15 s: a second player, WebRTC and video only',
      rtc && rtc !== s && rtc.rtcOnly === true && rtc.el.mode === 'webrtc' && rtc.el.media === 'video'
      && s._disconnected && calls.poll.length === 0, rtc && JSON.stringify({m: rtc.el.mode, me: rtc.el.media}));
check('B45 ... the add-on log is told', calls.fetch.some(u => /\/api\/live_fail$/.test(u)));
rtc.el.ondisconnect = () => {}; rtc.el.remove = () => {};
ev('open', ['webrtc']);
advance(15100);
await flush(); await flush();   // 4.2.0 (B83): the cause is read first
check('B45 ... no picture over WebRTC either: the classic view', live() === null && calls.poll.length === 1);
s = mount();
ev('open', ['mse', 'webrtc']);
ev('mode', 'WebRTC');
advance(15100);
await flush(); await flush();   // 4.2.0 (B83): the cause is read first
check('B45 a WebRTC session with no picture goes straight to the classic view',
      live() === null && calls.poll.length === 1);
s = mount();
ev('open', ['mse', 'webrtc']);
advance(15100);
await flush(); await flush();   // 4.2.0 (B83): the cause is read first
check('B46 no stream reached MSE (the camera failed): straight to the classic view, no WebRTC try',
      live() === null && calls.poll.length === 1);
s = mount();
ev('open', ['mse']);
advance(15100);
await flush(); await flush();   // 4.2.0 (B83): the cause is read first
check('B45 a browser without WebRTC goes straight to the classic view',
      live() === null && calls.poll.length === 1);

// 3.7.5-rc1.0 (B47, general): the browser cannot read the stream description
calls.fetch.length = 0;
s = mount();
ev('open', ['mse', 'webrtc']);
ev('decode', 'media error 4');
await flush();
check('B47 a decode error that is not about the description asks for no repair',
      !calls.fetch.some(u => /live_repair/.test(u)) && live() === s);
globalThis.__nextInfo = {switched: true};
ev('decode', 'CHUNK_DEMUXER_ERROR_APPEND_FAILED: Invalid video decoder config: codec: hevc');
await flush(); await flush(); await flush();
check('B47 a description error asks the add-on for the ffmpeg copy, then live view starts again',
      calls.fetch.some(u => /\/api\/live_repair$/.test(u)) && s._disconnected
      && calls.fetch.some(u => /\/api\/go2rtc\/focus\/cam1/.test(u)), JSON.stringify(calls.fetch));
globalThis.__nextInfo = undefined;
g('_go2rtcUnmount()');

console.log('\n[N] after the first frame');
s = mount();
ev('open', ['mse', 'webrtc']);
advance(3000);
s._f = 1;
s.el.video = {videoWidth: 640, videoHeight: 360, readyState: 4, getVideoPlaybackQuality: () => ({totalVideoFrames: s._f})};
ev('playing');
check('playing marks the session played', live() && live().played === true);
for (let i = 0; i < 40; i++) { s._f += 20; advance(1000); }
check('watchdog cleared once playing (no fall back at 43 s)', live() !== null);
ev('error', 'mse: something');
ev('close'); ev('close'); ev('close');
check('errors and closes after first frame never force classic', live() !== null && calls.poll.length === 0);
check('close after first frame shows reconnecting', live().mode === 'reconnecting');
ev('mode', 'WebRTC');
check('mode event: how it travels goes in the tooltip, not the label (C37)', live().mode === 'WebRTC'
      && DOM['focus-info'].title === 'Plays over WebRTC' && !DOM['focus-info'].innerHTML.includes('Live ('));

s = mount();
s.el.video = {videoWidth: 3840, videoHeight: 2160,
              getVideoPlaybackQuality: () => ({totalVideoFrames: s._f || 0})};
s._f = 0; advance(1000);
check('stats: no frames yet, not played', live().played === false);
s._f = 25; advance(1000);
check('stats backup: frames decoded counts as played', live().played === true);
check('stats backup: loading message hidden', loading() === 'none');
s._f = 50; advance(1000);
check('stats: fps measured as frames per second', live().fps === 25);
check('info bar shows resolution and fps', DOM['focus-info'].innerHTML.includes('3840x2160 · 25 fps'));

console.log('\n[B117] live video comes back by itself (4.7.2)');
{
  const settle = async () => { for (let i = 0; i < 6; i++) await flush(); };
  const reports = [];
  const realFetch = globalThis.fetch;
  globalThis.fetch = async (url, opts) => {
    calls.fetch.push(url);
    if (/live_fail$/.test(url)) reports.push(JSON.parse(opts.body));
    return {json: async () => globalThis.__nextInfo};
  };
  const quiet = p => { p.el.ondisconnect = () => { p._disconnected = true; }; p.el.remove = () => { p._removed = true; }; return p; };
  const frames = (p, n) => { p._f = n; p.el.video = {videoWidth: 640, videoHeight: 360, readyState: 4,
    getVideoPlaybackQuality: () => ({totalVideoFrames: p._f, droppedVideoFrames: 0})}; };
  const wrap = DOM['focus-video'], still = DOM['focus-img'];
  const down = {ok: false, reason: 'go2rtc is not running', retry: true};
  const up = {ok: true, stream: 's0', profile: 0, codec: 'h264'};

  // go2rtc restarts while Enhanced View opens
  globalThis.__nextInfo = down;
  s = mount({codec: 'h264'});
  ev('error', 'anycam: go2rtc unreachable');
  check('B117 the message says live video comes back by itself',
        live() === null && calls.poll.length === 1 && calls.toast[0][0].includes('comes back by itself'));
  g("_focusEngine = 'basic'");
  calls.toast.length = 0;
  calls.fetch.length = 0;
  advance(4900); await settle();
  check('B117 no try before 5 s', !calls.fetch.some(u => /go2rtc\/focus/.test(u)));
  advance(200); await settle();
  check('B117 5 s later it asks again; go2rtc is still down: snapshots stay, no message',
        calls.fetch.filter(u => /go2rtc\/focus/.test(u)).length === 1 && live() === null
        && still.style.display === '' && calls.toast.length === 0);
  check('B117 ... the add-on log is told', reports.at(-1).where === 'enhanced view again', JSON.stringify(reports.at(-1)));
  globalThis.__nextInfo = up;
  advance(10100); await settle();
  let t = live();
  check('B117 the next try, 10 s later, starts a player behind the snapshots',
        t && t.again && wrap.style.opacity === '0' && wrap.style.display === 'block'
        && still.style.display === '' && !calls.fetch.some(u => /snap\/focus/.test(u)));
  quiet(t);
  advance(15100); await settle();
  check('B117 ... no picture in 15 s: the player goes, snapshots stay, no message',
        live() === null && t._disconnected && t._removed && wrap.style.opacity === ''
        && still.style.display === '' && calls.toast.length === 0 && calls.poll.length === 1);
  advance(20100); await settle();
  t = quiet(live());
  frames(t, 1);
  ev('playing');
  check('B117 the first picture takes the snapshots\' place',
        live() === t && t.played && !t.again && wrap.style.opacity === '' && still.style.display === 'none'
        && g('_focusEngine') === 'go2rtc' && g('_liveAgain') === null
        && DOM['focus-info'].innerHTML.includes('640x360'));
  check('B117 ... the add-on is told, and the user',
        calls.fetch.some(u => /snap\/focus\/cam1\?engine=go2rtc$/.test(u))
        && reports.at(-1).where === 'enhanced view back' && calls.toast.length === 1 && calls.toast[0][1] === false);

  // go2rtc restarts while the video plays: the counter stops
  for (let i = 0; i < 5; i++) { t._f += 20; advance(1000); }
  ev('close');
  advance(19000); await settle();
  check('B117 playing, then 19 s with no new picture: the player reconnects by itself', live() === t);
  advance(1100); await settle();
  check('B117 ... after 20 s: snapshots, and new tries',
        live() === null && calls.poll.length === 2 && g('_liveAgain') !== null
        && calls.toast.at(-1)[0].includes('video stopped'));
  advance(5100); await settle();
  t = quiet(live());
  check('B117 ... the first of them after 5 s', t.again && t.again.tries === 1);

  // a failure that repeats ends the tries
  ev('open', ['mse', 'webrtc']);
  ev('error', 'webrtc/offer: x'); ev('error', 'mse: streams: codecs not matched: video:H265');
  await settle();
  check('B117 a codec this browser cannot play: no more tries', g('_liveAgain') === null && live() === null
        && reports.at(-1).where === 'enhanced view stop' && !!declined()['cam1']);
  g("delete _go2rtcDeclined['cam1']");

  // the camera is away: go2rtc sends an error for every mode, but that passes
  s = mount({codec: 'h264'});
  ev('open', ['mse', 'webrtc']);
  ev('error', 'mse: streams: producer reconnecting'); ev('error', 'webrtc/offer: streams: producer reconnecting');
  check('B117 every mode failed because the camera is away: not remembered, new tries',
        live() === null && !declined()['cam1'] && g('_liveAgain') !== null && calls.poll.length === 1);

  // an answer that no later try changes
  s = mount({codec: 'h264'});
  ev('error', 'anycam: x');
  globalThis.__nextInfo = {ok: false, reason: 'this camera is not an RTSP stream'};
  advance(5100); await settle();
  check('B117 the add-on says this camera has no such stream: no more tries', g('_liveAgain') === null);

  // hidden page and open zone window wait; closing ends it
  globalThis.__nextInfo = up;
  s = mount({codec: 'h264'});
  ev('error', 'anycam: x');
  calls.fetch.length = 0;
  document.hidden = true; advance(60000); await settle(); document.hidden = false;
  globalThis._zoneBusy = () => true; advance(5100); await settle(); globalThis._zoneBusy = () => false;
  check('B117 a hidden page and an open zone window: no try', !calls.fetch.some(u => /go2rtc\/focus/.test(u)));
  g('_focusSession++');
  advance(120000); await settle();
  check('B117 Enhanced View closed: no try', !calls.fetch.some(u => /go2rtc\/focus/.test(u)) && g('_liveAgain') === null);

  // tries settle at one a minute
  globalThis.__nextInfo = down;
  s = mount({codec: 'h264'});
  ev('error', 'anycam: x');
  calls.fetch.length = 0;
  for (let i = 0; i < 605; i++) { advance(1000); await settle(); }
  const n = calls.fetch.filter(u => /go2rtc\/focus/.test(u)).length;
  check('B117 a camera that stays away: 5, 10, 20, 30, then every 60 s', n === 13, String(n));

  // a step down whose way back is not available either
  s = quiet(mount({codec: 'h264'}));
  g(`_go2rtc.q = _qualityState([{profile: 0, name: 'High'}, {profile: 1, name: 'Low'}], 1, 0); _go2rtc.q.back = 0`);
  advance(15100); await settle();
  check('B117 a level with no picture, and the level before not available: snapshots, not a dead player',
        live() === null && calls.poll.length === 1 && g('_liveAgain') !== null);
  g('_liveAgainStop()');

  // two levels, and the camera is away: one way back, then snapshots
  globalThis.__nextInfo = up;
  s = quiet(mount({codec: 'h264'}));
  g(`_go2rtc.q = _qualityState([{profile: 0, name: 'High'}, {profile: 1, name: 'Low'}], 1, 0); _go2rtc.q.back = 0`);
  ev('error', 'streams: producer reconnecting'); await settle();
  t = quiet(live());
  ev('error', 'streams: producer reconnecting'); await settle();
  check('B117 the camera is away on both levels: snapshots, not the two in turns',
        t !== s && live() === null && calls.poll.length === 1 && g('_liveAgain') !== null);
  g('_liveAgainStop()');
  globalThis.__nextInfo = undefined;
  globalThis.fetch = realFetch;
}

console.log('\n[C37] automatic quality');
{
  const raw = [{profile: 0, width: 2560, height: 1440, codec: 'hevc'},
               {profile: 1, width: 704, height: 480, codec: 'h264'}];
  const lv = g(`_qualityLevels(${JSON.stringify(raw)})`);
  check('C37 levels: best first, High and Low',
        lv.length === 2 && lv[0].name === 'High' && lv[1].name === 'Low'
        && g('_qualityLabel')(lv[1]) === 'Low · 704x480', JSON.stringify(lv));
  // 4.6.0 (C21): an MJPEG stream is a level; the browser shows its pictures as they come
  const lvj = g(`_qualityLevels([{profile: 0, width: 1600, height: 1200, codec: 'mjpeg'}])`);
  check('C21 an MJPEG camera: its stream is a level, named Full',
        lvj.length === 1 && lvj[0].name === 'Full' && lvj[0].codec === 'mjpeg', JSON.stringify(lvj));
  check('B112 a codec AnyCam does not know: MJPEG is the player\'s last try; a known one: no MJPEG',
        g("_liveModeFor('')") === 'webrtc,mse,mjpeg' && g("_liveModeFor('h264')") === 'webrtc,mse');
  check('C21 ... an MJPEG picture counts as a frame; none yet does not',
        g('_videoHasFrame({anycamJpeg: {frames: 1}})') === true
        && g('_videoHasFrame({anycamJpeg: {frames: 0}, videoWidth: 0})') === false);
  globalThis.__noH265 = true; g('_h265Support = null');
  const lv1 = g(`_qualityLevels(${JSON.stringify(raw.slice(0, 2))})`);
  globalThis.__noH265 = false; g('_h265Support = null');
  check('C37 ... a browser without H.265: only the H.264 stream, named Full',
        lv1.length === 1 && lv1[0].profile === 1 && lv1[0].name === 'Full');
  const lv3 = g(`_qualityLevels([{profile: 0, codec: 'h264'}, {profile: 1, codec: 'h264'}, {profile: 2, codec: 'h264'}])`);
  check('C37 ... three levels: High, Medium, Low', lv3.map(l => l.name).join() === 'High,Medium,Low');
  const ones = n => Array(n).fill(1), zeros = n => Array(n).fill(0);
  const step = (poor, pos, wait, skip) => {
    const q = g('_qualityState')(lv3, pos, wait);
    q.poor = poor; if (skip) q.skip = skip;
    return g('_qualityStep')(q);
  };
  check('C37 9 poor seconds in 15: stays', step(zeros(6).concat(ones(9)), 0) === -1);
  check('C37 10 poor seconds in 15: one level down', step(zeros(5).concat(ones(10)), 0) === 1);
  check('C37 an intermittent link (every other second poor): stays',
        step(Array.from({length: 30}, (_, i) => i % 2), 0) === -1);
  check('C37 fewer than 15 s on a level: stays', step(ones(14), 0) === -1);
  check('C37 a level with no picture is skipped', step(ones(15), 0, 0, {1: true}) === 2);
  check('C37 on the lowest level there is nowhere lower', step(ones(15), 2) === -1);
  check('C37 60 s with at most 2 poor: one level up', step(zeros(58).concat([1, 1]), 2) === 1);
  check('C37 ... 3 poor in 60 s: stays', step(zeros(57).concat([1, 1, 1]), 2) === -1);
  check('C37 ... 59 s: stays', step(zeros(59), 2) === -1);
  check('C37 ... after a failed try the wait is longer (120 s)', step(zeros(60), 2, 120) === -1
        && step(zeros(120), 2, 120) === 1);

  // the flow: High plays, then 10 s with no new picture move it to Low
  calls.toast.length = calls.poll.length = calls.fetch.length = 0;
  session++;
  g('_focusSession = ' + session);
  g(`_go2rtcMount('cam1', ${JSON.stringify(cam)}, {stream: 's0', profile: 0, codec: 'hevc'}, ${session}, false,
                  _qualityState(_qualityLevels(${JSON.stringify(raw)}), 0, 0))`);
  const h = live();
  h.el.ondisconnect = () => { h._disconnected = true; }; h.el.remove = () => {};
  h._f = 0;
  h.el.video = {videoWidth: 2560, videoHeight: 1440, readyState: 4, poster: '',
                getVideoPlaybackQuality: () => ({totalVideoFrames: h._f, droppedVideoFrames: 0})};
  h.el._keepPicture = () => { h.el.video.poster = 'data:image/jpeg;base64,LAST'; };
  ev('playing');
  for (let i = 0; i < 20; i++) { h._f += 20; advance(1000); }
  check('C37 flow: steady High stays High', live() === h && h.q.pos === 0 && h.q.poor.every(x => x === 0));
  check('C37 ... the info bar names the level, and says automatic',
        DOM['focus-info'].innerHTML.includes('<b>High:</b> 2560x1440') && DOM['focus-info'].innerHTML.includes('automatic'));
  check('C37 ... the Quality menu: Automatic (High), then each level',
        DOM['focus-quality-box'].style.display === ''
        && DOM['focus-quality'].innerHTML.includes('Automatic (High)')
        && DOM['focus-quality'].innerHTML.includes('Low · 704x480') && DOM['focus-quality'].value === 'auto');
  globalThis.__nextInfo = {ok: true, stream: 's1', profile: 1, codec: 'h264'};
  for (let i = 0; i < 9; i++) advance(1000);
  await flush();
  check('C37 ... 9 s with no new picture: still High', live() === h);
  advance(1000);
  await flush(); await flush();
  const low = live();
  check('C37 ... the 10th poor second: Low, through go2rtc, with the last picture kept',
        low && low !== h && low.q.pos === 1 && h._disconnected && low.el.anycamPoster === 'data:image/jpeg;base64,LAST'
        && calls.fetch.some(u => /\/api\/go2rtc\/focus\/cam1\?profile=1$/.test(u)) && calls.poll.length === 0,
        JSON.stringify({pos: low && low.q.pos, fetch: calls.fetch}));
  check('C37 ... the add-on log is told', calls.fetch.some(u => /\/api\/live_diag$/.test(u)));
  // Low gives no picture: back to High, Low skipped, no Basic quality
  low.el.ondisconnect = () => {}; low.el.remove = () => {};
  globalThis.__nextInfo = {ok: true, stream: 's0', profile: 0, codec: 'hevc'};
  advance(15100);
  await flush(); await flush(); await flush();
  const back = live();
  check('C37 ... a level with no picture goes back a level and is skipped, not to Basic quality',
        back && back !== low && back.q.pos === 0 && back.q.skip[1] === true && calls.poll.length === 0,
        JSON.stringify({pos: back && back.q.pos, skip: back && back.q.skip, poll: calls.poll}));
  // chosen by hand: kept per camera, and no automatic move
  back.el.ondisconnect = () => {}; back.el.remove = () => {};
  globalThis.__nextInfo = {ok: true, stream: 's1', profile: 1, codec: 'h264'};
  g("qualitySet('1')");
  await flush(); await flush();
  const man = live();
  check('C37 a level chosen in the menu: kept for this camera in this browser, and played',
        JSON.parse(_store['anycam-quality']).cam1 === 1 && man !== back && man.q.pos === 1
        && calls.toast.some(t => t[0].includes('Low · 704x480')));
  man.el.ondisconnect = () => {}; man.el.remove = () => {};
  man._f = 0;
  man.el.video = {videoWidth: 704, videoHeight: 480, readyState: 4, poster: '',
                  getVideoPlaybackQuality: () => ({totalVideoFrames: man._f, droppedVideoFrames: 0})};
  ev('playing');
  for (let i = 0; i < 70; i++) { man._f += 20; advance(1000); }
  await flush();
  check('C37 ... a chosen level never moves by itself', live() === man && man.q.pos === 1);
  delete _store['anycam-quality'];
  globalThis.__nextInfo = undefined;
  g('_go2rtcUnmount()');
  check('C37 ... no live player: the Quality menu hides', (g('_qualityMenu()'), DOM['focus-quality-box'].style.display === 'none'));
}

console.log('\n[O] user actions');
check('3.0.1 (C20): the Classic button is gone', g('typeof focusUseClassic') === 'undefined'
      && g('typeof _go2rtcControls') === 'undefined');

g("_go2rtcDeclined['cam1'] = 'test'");
calls.fetch.length = 0;
const r = await g(`_go2rtcTryFocus('cam1', ${JSON.stringify(cam)}, _focusSession)`);
check('declined camera goes straight to classic, no server call', r === false && calls.fetch.length === 0);
g("delete _go2rtcDeclined['cam1']");
check('profile switching is gone', g('typeof _go2rtcSwitchProfile') === 'undefined');

console.log('\n[P] landscape kiosk');
check('query is landscape on a touch screen',
      mq.query === '(orientation: landscape) and (pointer: coarse)', mq.query);
const ov = DOM['focus-overlay'];
posted.length = 0;
rotate(true);
check('overlay closed: rotating does nothing', posted.length === 0 && !ov.classList.contains('focus-landscape'));
ov.style.display = 'flex';
rotate(true);
check('open + landscape: full-screen class set', ov.classList.contains('focus-landscape'));
check('open + landscape: HA asked for kiosk mode',
      posted.length === 1 && posted[0][0].type === 'home-assistant/subscribe-properties'
      && posted[0][0].kioskMode === true);
check('message targets this origin only', posted[0] && posted[0][1] === 'https://ha.local');
rotate(true);
check('no duplicate request on a repeated event', posted.length === 1);
rotate(false);
check('portrait: class removed and kiosk released',
      !ov.classList.contains('focus-landscape') && posted.length === 2
      && posted[1][0].type === 'home-assistant/unsubscribe-properties');
rotate(true);
ov.style.display = 'none';
g('_focusLandscapeSync()');
check('closing in landscape releases kiosk mode',
      posted.length === 4 && posted[3][0].type === 'home-assistant/unsubscribe-properties'
      && !ov.classList.contains('focus-landscape'));
rotate(false);

// ── B4: camera values in onclick attributes (2.6.6) ─────────────────────────
console.log('\n[T] escaping camera values in click handlers (B4)');
{
  const grab = name => {
    const i = page.indexOf('function ' + name + '(');
    let depth = 0, j = page.indexOf('{', i);
    for (let k = j; k < page.length; k++) {
      if (page[k] === '{') depth++;
      else if (page[k] === '}' && --depth === 0) return page.slice(i, k + 1);
    }
  };
  vm.runInThisContext(grab('esc') + '\n' + grab('jsArg') + '\nglobalThis.__esc = esc; globalThis.__jsArg = jsArg;');
  // What a browser does: decode the attribute's entities, then run it as JS.
  const decode = a => a.replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&lt;/g, '<')
                       .replace(/&gt;/g, '>').replace(/&amp;/g, '&');
  const got = [];
  globalThis.__f = (...a) => got.push(a);
  const hostile = ["x\\');alert(1);//", 'a"b', "O'Brien", '<script>alert(1)</script>',
                   '192.168.50.217_onvif_Prof\\ile"1', 'ch7 & more'];
  let ok = true, broke = false;
  globalThis.alert = () => { broke = true; };
  for (const h of hostile) {
    const attr = '__f(' + __jsArg('cam') + ',' + __jsArg(h) + ')';
    if (/["<>]/.test(attr)) ok = false;        // nothing that ends the attribute or opens a tag
    got.length = 0;
    try { vm.runInThisContext(decode(attr)); } catch (e) { ok = false; }
    if (!(got.length === 1 && got[0][0] === 'cam' && got[0][1] === h)) ok = false;
  }
  check('hostile names and IDs reach the handler unchanged', ok);
  check('no hostile value runs its own code', !broke);
  check("esc() also escapes single quotes", __esc("a'b") === 'a&#39;b');
  check('no card button pastes a camera value between quotes any more',
        !/\\'' \+ cam\./.test(page) && !page.includes("name.replace(/'/g"));
  check('snapshot info bar escapes the camera name', page.includes('const name = esc(displayName(cam));'));
  check('IP now in the Identity table, escaped there',
        page.includes("rows.push(['IP address', cam.ip])") && page.includes("esc(v) + '</td></tr>'"));
}

// ── live cards (2.6.6, C1) ───────────────────────────────────────────────────
console.log('\n[S] live cards');
{
  g('_focusCamId = null');
  const snaps = [], focused = [], created = [];
  globalThis.CSS = {escape: s => s};
  globalThis.startSnap = id => snaps.push(id);
  globalThis.stopSnap = () => {};          // 4.2.0 (B89): _liveModeRestart calls it
  globalThis.openFocus = id => focused.push(id);
  const cards = {};
  function drawCard(id) {   // what renderGrid does: a fresh img, placeholder and wrap
    const wrap = el('wrap-' + id);
    const img = el('img-' + id, {dataset: {snap: id}});
    wrap.appendChild(img);
    cards[id] = {wrap, img, ph: el('ph-' + id, {style: {display: 'flex'}})};
    return cards[id];
  }
  const origQS = document.querySelector, origGet = document.getElementById, origCreate = document.createElement;
  document.querySelector = sel => {
    const m = sel.match(/data-snap="([^"]+)"/); return m && cards[m[1]] ? cards[m[1]].img : null;
  };
  document.getElementById = id => (id.startsWith('ph-') && cards[id.slice(3)]) ? cards[id.slice(3)].ph : origGet(id);
  document.createElement = tag => {
    const e = origCreate(tag);
    if (tag === 'anycam-video') {
      Object.defineProperty(e, 'isConnected', {get() { return !!e.parentNode; }});
      e.style = {}; e.onconnect = () => false; e._dc = 0; e._cc = 0;
      e.disconnectedCallback = () => { e._dc++; }; e.connectedCallback = () => { e._cc++; };
      e.ondisconnect = () => { e._off = true; }; e.remove = () => { e.parentNode = null; e._removed = true; };
      created.push(e);
    }
    return e;
  };
  let cardInfo = {ok: true, stream: 'anycam_lorex_c0', codec: ''};
  const fetched = [];
  globalThis.fetch = async url => { fetched.push(url); return {json: async () => cardInfo}; };
  const cst = id => g('_cardLive')[id];

  drawCard('lorex');
  check('attach: card goes live, no snapshots', g("cardLiveAttach('lorex')") === true && snaps.length === 0);
  await flush(); await flush();
  const p = created[0];
  check('attach: asks the server which stream the card plays',
        fetched.some(u => /\/api\/go2rtc\/card\/lorex(\?|$)/.test(u)));
  check('attach: a computer asks for wide streams too (C19)',
        fetched.some(u => /\/api\/go2rtc\/card\/lorex\?wide=1$/.test(u)), JSON.stringify(fetched));
  check('player placed in the card, hidden until it plays',
        p && p.parentNode === cards.lorex.wrap && p.style.opacity === '0');
  check('player pauses off screen (visibilityThreshold set)', p.visibilityThreshold === 0.01);
  check('player socket uses the card stream', p.wsURL && p.wsURL.endsWith('/go2rtc/ws?src=anycam_lorex_c0'));
  check('loading placeholder still shown while connecting', cards.lorex.ph.style.display === 'flex');
  p.video = {videoWidth: 640, readyState: 1, getVideoPlaybackQuality: () => ({totalVideoFrames: 0})};
  g("_cardLiveEvent('lorex', _cardLive['lorex'], 'playing')");
  advance(1000);
  check('B41 card: playing and a known size with no decoded frame do not count',
        cst('lorex').played === false && p.style.opacity === '0');
  p.video = {videoWidth: 640, videoHeight: 360, readyState: 4, getVideoPlaybackQuality: () => ({totalVideoFrames: 1})};
  g("_cardLiveEvent('lorex', _cardLive['lorex'], 'playing')");
  check('first frame: player shown, placeholder hidden', p.style.opacity === '1' && cards.lorex.ph.style.display === 'none');
  drawCard('lorex');   // renderGrid rewrote the card
  g("cardLiveAttach('lorex')");
  check('redraw: the same player moves into the new card, still shown',
        created.length === 1 && p.parentNode === cards.lorex.wrap && cards.lorex.ph.style.display === 'none');
  p.onclick();
  check('clicking the live card opens Enhanced View', focused[0] === 'lorex');
  g('cardLivePauseAll(true)'); g('cardLivePauseAll(false)');
  check('Enhanced View pauses, then resumes the card', p._dc === 1 && p._cc === 1);

  cardInfo = {ok: false, reason: 'no stream small enough for a card (2560 wide)'};
  drawCard('hik');
  g("cardLiveAttach('hik')"); await flush(); await flush();
  check('server says no: card uses snapshots', snaps.includes('hik') && !cst('hik'));
  snaps.length = 0; drawCard('hik');
  check('... and stays on snapshots for this page (no retry)', g("cardLiveAttach('hik')") === false);

  cardInfo = {ok: false, reason: 'go2rtc is not running', retry: true};
  drawCard('early');
  g("cardLiveAttach('early')"); await flush(); await flush();
  check('go2rtc still starting: snapshots now, live retried later (not remembered)',
        snaps.includes('early') && g("_cardLiveOff['early'].retryAt") > 0);

  cardInfo = {ok: true, stream: 'anycam_ff_c0'};
  drawCard('ffx');
  g("cardLiveAttach('ffx')"); await flush(); await flush();
  const sx = cst('ffx');
  g("_cardLiveEvent('ffx', _cardLive['ffx'], 'open', ['mse'])");
  g("_cardLiveEvent('ffx', _cardLive['ffx'], 'error', 'mse: codecs not matched: video:H265')");
  check('browser cannot play the codec: snapshots, remembered',
        snaps.includes('ffx') && !cst('ffx') && g("_cardLiveOff['ffx'].retryAt") === 0 && sx.el._removed);

  cardInfo = {ok: true, stream: 'anycam_slow_c0'};
  drawCard('slow');
  g("cardLiveAttach('slow')"); await flush(); await flush();
  const ss = cst('slow');
  advance(31000);
  check('off screen (not connected): no give-up at 31 s', cst('slow') === ss);
  ss.el.ws = {};   // now on screen and connected
  advance(31000);
  await flush(); await flush();   // 4.2.0 (B83): the cause is read first
  check('connected, no video in 30 s: snapshots', !cst('slow') && snaps.includes('slow'));
  check('... retried after 5 minutes, not remembered for good',
        g("_cardLiveOff['slow'].retryAt") > 0 && g("cardLiveAttach('slow')") === false);
  g("_cardLiveOff['slow'].retryAt = 1");
  check('after the retry time: live again', g("cardLiveAttach('slow')") === true);
  await flush(); await flush();

  // 3.7.2 (B35): a player whose socket closed and that waits to reconnect is still trying
  cardInfo = {ok: true, stream: 'anycam_oak_c0'};
  drawCard('oak');
  g("cardLiveAttach('oak')"); await flush(); await flush();
  const so = cst('oak');
  so.el.wsState = WebSocket.CONNECTING;   // VideoRTC between a close and its reconnect
  advance(14000);
  check('B35 a player waiting to reconnect: still trying at 14 s', cst('oak') === so);
  advance(2000); await flush(); await flush();
  check('B35 ... still pictures once 15 s of trying pass', !cst('oak') && snaps.includes('oak'));
  check('B35 ... and the add-on log is told', fetched.some(u => /\/api\/live_fail$/.test(u)));
  cardInfo = {ok: true, stream: 'anycam_off_c0'};
  drawCard('off');
  g("cardLiveAttach('off')"); await flush(); await flush();
  const sf = cst('off');
  sf.el.ws = {}; sf.el.disconnectTID = 7;  // scrolled off screen: VideoRTC's 5 s wait
  advance(20000);
  check('B35 a player paused off screen does not count', cst('off') === sf);
  g("_cardLiveFail('off', _cardLive['off'], 'card removed', false)");
  delete cards.off;

  delete cards.lorex;
  g('cardLivePrune()');
  check('card removed: its player is dropped', !cst('lorex') && p._removed);

  // 4.3.1 (B97): AnyCam still checks the camera after its login: the card waits
  cardInfo = {ok: false, reason: 'checking the camera after its login', wait_ms: 3000};
  drawCard('chk');
  fetched.length = 0; snaps.length = 0;
  g("cardLiveAttach('chk')"); await flush(); await flush();
  check('B97 login check: the card waits, no still pictures, no failure report',
        cst('chk') && !cst('chk').el && !snaps.includes('chk')
        && !fetched.some(u => /\/api\/live_fail$/.test(u))
        && cards.chk.ph.textContent === g('CARD_LOGIN_CHECK_TEXT'), JSON.stringify({snaps, fetched}));
  cardInfo = {ok: true, stream: 'anycam_chk_c0'};
  fetched.length = 0;
  advance(3000); await flush(); await flush();
  check('B97 ... after 3 s it asks again and goes live',
        cst('chk') && cst('chk').el && fetched.some(u => /\/api\/go2rtc\/card\/chk/.test(u)));
  // 4.3.1 (B97): a camera that did not answer: live again after 1 minute, by a timer
  g("_cardLiveFail('chk', _cardLive['chk'], 'no video within 15 s (the camera did not answer)', false)");
  check('B97 a camera that did not answer: still pictures, retry in 1 minute',
        !cst('chk') && snaps.includes('chk')
        && Math.abs(g("_cardLiveOff['chk'].retryAt") - Date.now() - g('CARD_LIVE_BUSY_RETRY_MS')) < 1000);
  g("_cardLiveOff['chk'].retryAt = 1");   // the page's clock is the real one; the minute has passed
  advance(60200); await flush(); await flush();
  check('B97 ... the timer starts live view again', !!cst('chk') && !g("_cardLiveOff['chk']"));

  // 3.1.0 (C19): an MJPEG camera's card plays its MJPEG stream
  {
    const sockets = [], urls = [], revoked = [];
    const realWS = globalThis.WebSocket, realCreate = URL.createObjectURL, realRevoke = URL.revokeObjectURL;
    globalThis.WebSocket = class { constructor(u) { this.url = u; sockets.push(this); } close() { this.closed = true; } };
    URL.createObjectURL = b => { urls.push(b); return 'blob:' + urls.length; };
    URL.revokeObjectURL = u => revoked.push(u);
    globalThis.location.href = 'https://ha.local/api/hassio_ingress/tok/';
    const prevCreate = document.createElement;
    document.createElement = tag => {
      const e = prevCreate(tag);
      if (tag === 'img') Object.defineProperty(e, 'isConnected', {get() { return !!e.parentNode; }});
      return e;
    };
    cardInfo = {ok: true, kind: 'mjpeg', url: '/api/mjpeg/mj/ws'};
    drawCard('mj');
    g("cardLiveAttach('mj')"); await flush(); await flush();
    const sm = cst('mj'), im = sm && sm.el;
    check('C19 MJPEG card: the add-on socket opens, no go2rtc player',
          sockets.length === 1 && /^wss:\/\/ha\.local\/.*\/api\/mjpeg\/mj\/ws$/.test(sockets[0].url)
          && im && im.className === 'card-live' && im.parentNode === cards.mj.wrap && im.style.opacity === '0',
          sockets[0] && sockets[0].url);
    const j1 = {n: 1}, j2 = {n: 2}, j3 = {n: 3};
    sockets[0].onmessage({data: j1});
    sockets[0].onmessage({data: j2});
    sockets[0].onmessage({data: j3});
    check('C19 ... a picture arriving while one loads waits; only the newest waits',
          im.src === 'blob:1' && sm.next === j3 && urls.length === 1);
    im.onload();
    check('C19 ... first picture: shown, its blob freed, the newest picture next',
          im.style.opacity === '1' && cards.mj.ph.style.display === 'none'
          && revoked.includes('blob:1') && im.src === 'blob:2' && urls[1] === j3);
    g('cardLivePauseAll(true)');
    check('C19 ... Enhanced View closes the MJPEG stream', sockets[0].closed && !sm.ws);
    g('cardLivePauseAll(false)');
    check('C19 ... and opens it again after', sockets.length === 2 && sm.ws === sockets[1]);
    check('B39 an MJPEG card keeps its last picture while its stream opens again', im.src === 'blob:2');
    sockets[1].onmessage({data: 'error: no picture from the camera in 15 s'});
    check('C19 ... an error from the add-on: still pictures, retried later',
          snaps.includes('mj') && !cst('mj') && sockets[1].closed && g("_cardLiveOff['mj'].retryAt") > 0);
    document.createElement = prevCreate;
    globalThis.WebSocket = realWS; URL.createObjectURL = realCreate; URL.revokeObjectURL = realRevoke;
  }

  document.querySelector = origQS; document.getElementById = origGet; document.createElement = origCreate;
}

// ── 4.6.0 (C21): Basic quality, the card's pictures ─────────────────────────
console.log('\n[Q] Basic quality (4.6.0)');
const snap = {count: 1};
const posts = [];
Object.assign(globalThis, {
  cameras: [{id: 'cam2', name: 'Oak', status: 'ready', stream_codec: 'h264'}],
  performance: {now: () => now},
  URL: {createObjectURL: () => 'blob:x', revokeObjectURL() {}},
  _snapErrors: {},
  fetch: async (url, opts) => {
    if (url.includes('/api/go2rtc/focus/')) return {json: async () => ({ok: false, reason: 'test: basic'})};
    if (url.includes('/snapshot/')) {
      posts.push([url, 'GET']);
      const h = {'X-Frame-Count': String(snap.count)};
      return {ok: true, status: 200, headers: {get: k => h[k] ?? null}, blob: async () => 'B'};
    }
    posts.push([url, opts && opts.method]);
    return {ok: true, json: async () => ({})};
  },
});
// The harness already declared _focusCamId for the first block.
vm.runInThisContext(focusBlock.replace(/^let _focusCamId\s*=\s*null;/m, '_focusCamId = null;'));
const img = DOM['focus-img'];
async function pump(n) { for (let i = 0; i < n; i++) { advance(60); await flush(); await flush(); } }
await g("openFocus('cam2')");
await pump(3);
check('basic: loading message shown until the first picture loads', loading() === 'block');
check('basic: picture hidden meanwhile', img.style.visibility === 'hidden');
check('basic: the add-on is told to leave focus mode, so the card loop serves the camera',
      posts.some(p => p[0].endsWith('/snap/focus') && p[1] === 'DELETE')
      && !posts.some(p => /\/snap\/focus\/cam2/.test(p[0])));
check("basic: polls the card's picture, not the old focus picture",
      posts.some(p => /\/snapshot\/cam2\?t=\d+$/.test(p[0])) && !posts.some(p => /focus=1/.test(p[0])));
check('basic: frame drawn', img.src === 'blob:x');
img.naturalWidth = 640; img.naturalHeight = 360;
if (typeof img.onload === 'function') img.onload();
check('basic: first picture hides the loading message and shows the picture',
      loading() === 'none' && img.style.visibility === '');
snap.count = 2;
await pump(20);
check('snapshots: info bar says Snapshots, with the picture size',
      /<b>Snapshots:<\/b> 640x360/.test(DOM['focus-info'].innerHTML), DOM['focus-info'].innerHTML);
check('basic: the classic engine is gone from the page code',
      ['_startFocusPoll', 'setQualitySwitch', '_qualitySwitch', 'CFG_ADAPTIVE_QUALITY']
        .every(f => g('typeof ' + f) === 'undefined'));
await g('closeFocus()');
check('close: loading hidden and picture visibility reset',
      loading() === 'none' && img.style.visibility === '');
{ // 4.7.4 (B118): X closes Enhanced View with no connection to the add-on
  const realFetch = globalThis.fetch;
  let leaves = 0, aborted = 0, answer = 'hang';
  globalThis.fetch = (url, opts) => {
    if (!(url.endsWith('/snap/focus') && opts.method === 'DELETE')) return realFetch(url, opts);
    leaves++;
    if (answer === 'ok') return Promise.resolve({ok: true});
    return new Promise((_, no) => opts.signal.addEventListener('abort', () => { aborted++; no(new Error('aborted')); }));
  };
  const settle = async () => { for (let i = 0; i < 6; i++) await flush(); };
  g("document.getElementById('focus-overlay').style.display = 'flex'; _focusCamId = 'cam2'");
  g('closeFocus()');
  check('B118 the add-on does not answer: X closes Enhanced View at once',
        DOM['focus-overlay'].style.display === 'none' && g('_focusCamId') === null && leaves === 1);
  await settle(); advance(5100); await settle();
  check('B118 ... a request without an answer ends after 5 s', aborted === 1 && leaves === 1);
  answer = 'ok';
  advance(3100); await settle();
  check('B118 ... and is sent again until the add-on has it', leaves === 2 && g('_focusLeaveReq') === null);
  advance(60000); await settle();
  check('B118 ... then no more', leaves === 2);
  answer = 'hang';
  g('_focusLeave()'); await settle();
  g('_focusLeaveStop()'); await settle(); advance(60000); await settle();
  check('B118 opening Enhanced View again ends an old request', leaves === 3 && aborted === 2);
  g('_focusLeave()');
  for (let i = 0; i < 40; i++) { advance(8100); await settle(); }
  check('B118 it gives up after 20 tries', leaves === 23 && g('_focusLeaveReq') === null, String(leaves));
  // 5.0.0-rc2 (DS11): while Enhanced View is open the page says so every 5 s
  const kept = [];
  globalThis.fetch = (url, opts) => { kept.push(opts.method + ' ' + url.split('/snap/')[1]); return Promise.resolve({ok: true}); };
  g("_focusKeep('cam 2')"); advance(15100); await settle();
  check('DS11 the page keeps its camera in Enhanced View, every 5 s',
        kept.length === 3 && kept[0] === 'POST focus/cam%202?keep=1', JSON.stringify(kept));
  g('_focusLeave()'); await settle(); advance(20000); await settle();
  check('DS11 ... and stops when it closes', kept.length === 4 && kept[3] === 'DELETE focus', JSON.stringify(kept));
  globalThis.fetch = realFetch;
}
check('close: manual controls gone from the page code',
      ['focusPickRes', 'focusPickFps', 'focusResetAuto', '_loadFocusProfiles', '_applyFocusTier']
        .every(f => g('typeof ' + f) === 'undefined'));

// ── motion button state (2.6.5) ──────────────────────────────────────────────
console.log('\n[R] motion state mirrored from the server');
{
  const m0 = page.indexOf('/* ── Motion detection state');
  const m1 = page.indexOf('/* ── go2rtc live view (2.6.3, Tier 2)');
  const motionBlock = page.slice(m0, m1).replace(/^setInterval\(.*\);$/gm, '');   // top-level timers only
  const redrawn = [], sent = [];
  let server = {'ch7': {enabled: true, recording: false}};
  Object.assign(globalThis, {
    cameras: [{id: 'ch7', status: 'ready'}, {id: 'ch2', status: 'ready'}],
    updateCard: cam => redrawn.push(cam.id),
    fetch: async (url, opts) => {
      if (url.endsWith('/api/motion')) return {json: async () => server};
      sent.push([url, opts && JSON.parse(opts.body)]);
      return {json: async () => ({motion_enabled: true, recording: false})};
    },
  });
  vm.runInThisContext(motionBlock);
  await g('syncMotion(false)');
  check('page load: armed camera shows Armed (state read from the server)',
        g('_motionEnabled')['ch7'] === true && !g('_motionEnabled')['ch2']);
  check('page load: no redraw before the grid is drawn', redrawn.length === 0);
  await g("toggleMotion('ch2')");
  check('button asks for the opposite of what it shows',
        sent.length === 1 && sent[0][0].endsWith('/cameras/ch2/motion') && sent[0][1].enabled === true);
  server = {'ch7': {enabled: true, recording: true}};
  redrawn.length = 0;
  await g('syncMotion(true)');
  check('poll: recording starts -> card redrawn as REC', g('_recording')['ch7'] === true && redrawn.includes('ch7'));
  server = {};
  redrawn.length = 0;
  await g('syncMotion(true)');
  check('poll: disarmed on another device -> card redrawn', g('_motionEnabled')['ch7'] === false && redrawn.includes('ch7'));

  // 2.6.6 cog menu: live reading and read-only state; 5.0.0-rc9 (C49): marks and sections
  const ids = ['cs-peak', 'cs-peak-mark', 'cs-level', 'cs-level-val', 'cs-cooldown', 'cs-tail',
               'cs-clip', 'cs-path', 'cs-save', 'cs-reset', 'cs-global', 'cs-mode', 'cs-night-note',
               'cs-zone-peaks', 'cs-zones', 'cs-zones-only-row', 'cs-zones-only',  // 3.4.0
               'cs-turns', 'cs-turns-note', 'cs-turns-z', 'cs-turns-i',            // 5.0.0-rc16
               'cs-boost', 'cs-cog', 'cs-level-row', 'cs-level-name', 'cs-zones-edit',
               ...['m', 'z', 'i', 'r', 'f'].flatMap(k => ['cs-h-' + k, 'cs-i-' + k])];
  ids.forEach(id => { DOM[id] = el(id, {setAttribute() {}}); });
  const marks = [0, 1].map(i => Object.assign(el('mark' + i), {dataset: {cszmark: String(i)}}));
  const realAll = document.querySelectorAll;
  document.querySelectorAll = q => (q === '[data-cszmark]' ? marks : []);
  const peak = d => { g('_csPeak(' + JSON.stringify(d) + ')'); return DOM['cs-peak'].textContent; };
  const KEY = 'Biggest recent movement: records at this mark or higher';
  check('cog: not armed -> asks to arm', peak({armed: false}).startsWith('Arm this camera'));
  check('cog: armed, nothing yet', peak({armed: true, peak_level: null}).startsWith('No movement'));
  check('cog: marker placed in slider units, its number in the hover text',
        peak({armed: true, peak_level: 72}) === KEY && DOM['cs-peak-mark'].title.includes('records at 72 or higher')
        && DOM['cs-peak-mark'].style.left === ((72 - 1) / 99 * 100) + '%' && DOM['cs-peak-mark'].style.display === '');
  check('cog: too small for any setting, no marker', peak({armed: true, peak_level: 101}).includes('too small')
        && DOM['cs-peak-mark'].style.display === 'none');
  // 2.6.7 night boost: the mode line and the missed-switch note
  peak({armed: true, peak_level: 95, night: true, night_boost: 15, night_note: null});
  check('cog: night -> mode line shows +15, highlighted, no note',
        DOM['cs-mode'].textContent === 'Night mode (IR): +15'
        && DOM['cs-mode'].classList.contains('cs-night') && DOM['cs-night-note'].style.display === 'none');
  check('cog: night reading stays in slider units',
        DOM['cs-peak-mark'].style.left === ((95 - 1) / 99 * 100) + '%');
  peak({armed: true, peak_level: 60, night: false, night_boost: 15, night_note: 'No switch to night mode (IR) around sunset (19:02).'});
  check('cog: day -> plain mode line, missed-switch note shown',
        DOM['cs-mode'].textContent === 'Day mode'
        && !DOM['cs-mode'].classList.contains('cs-night')
        && DOM['cs-night-note'].style.display === '' && DOM['cs-night-note'].textContent.startsWith('No switch'));
  peak({armed: false, night: true, night_boost: 15});
  check('cog: not armed -> no mode line', DOM['cs-mode'].textContent === '');
  const fill = extra => g('_csFill(' + JSON.stringify({settings: {level: 40, cooldown: 5, tail: 3, clip: '30s',
    path: '/media/anycam'}, global: false, clip_choices: ['10s', '30s'], ...extra}) + ')');
  fill({global: true});
  check('cog: global on -> every control disabled, notice shown',
        ['cs-level', 'cs-cooldown', 'cs-tail', 'cs-clip', 'cs-path', 'cs-save', 'cs-reset'].every(id => DOM[id].disabled)
        && DOM['cs-global'].style.display === '' && DOM['cs-level-val'].textContent === 40
        && DOM['cs-cog'].classList.contains('cog-locked'));
  check('C49 ... the file length says where its value comes from',
        DOM['cs-clip'].innerHTML.includes('>30s (See App Settings Config Tab)<') && DOM['cs-clip'].innerHTML.includes('>10s<'));
  fill({});
  check('cog: global off -> controls enabled', ['cs-level', 'cs-save'].every(id => !DOM[id].disabled)
        && DOM['cs-global'].style.display === 'none' && !DOM['cs-cog'].classList.contains('cog-locked')
        && !DOM['cs-clip'].innerHTML.includes('Config Tab'));
  check('C49 no zones: "Sensitivity" for the whole picture, "Add zones"',
        DOM['cs-level-name'].textContent === 'Sensitivity' && DOM['cs-level-row'].style.display === ''
        && DOM['cs-zones-edit'].textContent === 'Add zones' && DOM['cs-zones-only-row'].style.display === 'none');
  const zones = [{name: 'Gate', points: [], level: 70, closed: true}, {name: 'Step', points: [], level: 0, closed: true}];
  fill({zones, zones_only: false});
  check('C49 with zones: the slider is the part outside them',
        DOM['cs-level-name'].textContent === 'Outside zones' && DOM['cs-level-row'].style.display === ''
        && DOM['cs-zones-edit'].textContent === 'Edit zones' && DOM['cs-zones-only-row'].style.display === '');
  peak({armed: true, peak_level: 20, zone_peaks: [{name: 'Gate', level: 62}, {name: null, level: 50}]});
  check('C49 ... each zone has its own mark, and the slider the one outside the zones',
        marks[0].style.left === '62%' && marks[0].style.display === '' && marks[1].style.display === 'none'
        && DOM['cs-peak-mark'].style.left === ((50 - 1) / 99 * 100) + '%'
        && DOM['cs-zone-peaks'].textContent === KEY && DOM['cs-peak'].textContent === '');
  DOM['cs-zones-only'].checked = true; g('csZonesOnly()');
  check('C49 detection in zones only: the overall sensitivity is hidden at once', DOM['cs-level-row'].style.display === 'none');
  DOM['cs-zones-only'].checked = false; g('csZonesOnly()');
  check('C49 ... and back when it is unchecked', DOM['cs-level-row'].style.display === '');
  fill({zones: [{...zones[0], closed: false}], zones_only: true});
  check('C49 ... an open zone does not count: the slider stays, for the whole picture',
        DOM['cs-level-row'].style.display === '' && DOM['cs-level-name'].textContent === 'Sensitivity');
  // 5.0.0-rc16: a camera that turns
  fill({zones, zones_only: false});
  g('_csTurnsFill({on: true, note: "Watching"})');
  check('PTZ switch on: zones and Ignored say that they are not used, the slider is for the whole picture',
        DOM['cs-turns'].checked === true && DOM['cs-turns-note'].textContent === 'Watching'
        && DOM['cs-turns-z'].style.display === '' && DOM['cs-turns-i'].style.display === ''
        && DOM['cs-level-name'].textContent === 'Sensitivity');
  g('_csTurnsFill({on: false})');
  check('PTZ ... off: as before', DOM['cs-turns'].checked === false && DOM['cs-turns-z'].style.display === 'none'
        && DOM['cs-level-name'].textContent === 'Outside zones');
  g('csInfo(null)');
  check('C49 the explanations start closed', ['m', 'z', 'i', 'r', 'f'].every(k => DOM['cs-h-' + k].style.display === 'none'));
  g("csInfo('z')");
  check('C49 ... and open one by one', DOM['cs-h-z'].style.display === '' && DOM['cs-h-m'].style.display === 'none');
  document.querySelectorAll = realAll;
  check('C49 Defaults also sets the feed lost alert back, and Global Settings opens the Configuration tab',
        page.includes("body: JSON.stringify({alert: 'global'})") && page.includes("await _openAppPage('config');")
        && page.includes("'/config/app/' + encodeURIComponent(slug) + '/' + tab"));
}

// 3.0.0-rc1.4 (B21): the empty page's text while a scan runs
{
  const src = name => {
    const m = page.match(new RegExp('function ' + name + '\\([^)]*\\) \\{[\\s\\S]*?\\n\\}'));
    return m ? m[0] : null;
  };
  const fnText = [src('_updateCancelBtn'), src('_setEmptyText')];
  check('empty page: both functions are in the page script', fnText.every(Boolean));
  ['scan-cancel-btn', 'empty-idle', 'empty-scanning'].forEach(id => { DOM[id] = el(id); });
  g(fnText.join('\n'));
  g('_updateCancelBtn(true)');
  check('empty page: a scan is running -> "No Cameras Found Yet", no "Click Scan Network"',
        DOM['empty-idle'].style.display === 'none' && DOM['empty-scanning'].style.display === ''
        && DOM['scan-cancel-btn'].style.display === '');
  g('_updateCancelBtn(false)');
  check('empty page: no scan running -> the "Click Scan Network" text',
        DOM['empty-idle'].style.display === '' && DOM['empty-scanning'].style.display === 'none'
        && DOM['scan-cancel-btn'].style.display === 'none');
  delete DOM['empty-idle']; delete DOM['empty-scanning'];
  let threw = false;
  try { g('_setEmptyText(true)'); } catch (e) { threw = true; }
  check('empty page: no error when the elements are not on the page', !threw);
}

console.log('\n[C10] 3.0.1 H.265 and the browser');
g('_h265Support = null');
check('C10 a Chrome-like browser: H.265 playable', g('_browserPlaysH265()') === true);
g('_h265Support = null'); globalThis.__noH265 = true;
check('C10 a browser without H.265 is detected', g('_browserPlaysH265()') === false);
check('C10 the H.264 profile is found, or -1',
      g("_h264ProfileIdx({stream_profiles: [{stream_codec: 'hevc'}, {stream_codec: 'H264'}]})") === 1
      && g("_h264ProfileIdx({stream_profiles: [{stream_codec: 'hevc'}]})") === -1);
check('C10 readable text for the H.265 error',
      g("_readableLiveError('mse: streams: codecs not matched: video:H265')") === 'this browser cannot play H.265 video'
      && g("_readableLiveError('webrtc/offer: ICE failed')") === 'the live connection could not be set up');
check('C10 the message names Chrome or Edge', /Chrome or Edge/.test(g('_h265Help()')));
check('B111 an MJPEG camera is not called H.265 when the browser lists H265',
      g("_readableLiveError('webrtc/offer: streams: codecs not matched: video:JPEG => video:VP8, video:VP9, video:H264, video:AV1, video:H265, audio:OPUS')")
        === "go2rtc could not pass this camera's MJPEG stream through");
check('B111 an H.265 camera is still named, with the browser list after =>',
      g("_readableLiveError('webrtc/offer: streams: codecs not matched: video:H265 => video:VP8, video:H264')")
        === 'this browser cannot play H.265 video');
check('B111 another camera codec gives the general text',
      g("_readableLiveError('webrtc/offer: streams: codecs not matched: video:MPEG4 => video:H264, video:H265')")
        === "this browser cannot play this camera's video format");
{
  const realFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    calls.fetch.push(url);
    const info = /profile=1/.test(url) ? {ok: true, stream: 's9h', profile: 1, codec: 'h264'}
               : /profile=0/.test(url) ? {ok: true, stream: 's9', profile: 0, codec: 'hevc'} : {};
    return {json: async () => info};
  };
  const camH = {id: 'cam9', name: 'X', stream_codec: 'hevc',
                stream_profiles: [{stream_codec: 'hevc'}, {stream_codec: 'h264'}]};
  calls.fetch.length = 0; calls.toast.length = 0;
  session++; g('_focusSession = ' + session);
  const r = await g(`_go2rtcTryFocus('cam9', ${JSON.stringify(camH)}, ${session})`);
  check('C10 Enhanced View: H.265 not playable -> the H.264 profile is requested and played',
        r === true && calls.fetch.some(u => /focus\/cam9\?profile=1/.test(u))
        && g('_go2rtc') && g('_go2rtc').stream === 's9h', JSON.stringify(calls.fetch));
  { const sx = g('_go2rtc'); if (sx) { sx.el.ondisconnect = () => {}; sx.el.remove = () => {}; } }
  g('_go2rtcUnmount()');
  calls.toast.length = 0; session++; g('_focusSession = ' + session);
  const camNo = {id: 'cam9', name: 'X', stream_profiles: [{stream_codec: 'hevc'}]};
  const r2 = await g(`_go2rtcTryFocus('cam9', ${JSON.stringify(camNo)}, ${session})`);
  check('C10 ... no H.264 stream: snapshots, with the plain message',
        r2 === false && calls.toast.some(t => /cannot play H\.265/.test(t[0]) && /snapshots/.test(t[0]) && t[1] === true));
  globalThis.fetch = realFetch;
}
globalThis.__noH265 = false; g('_h265Support = null');

console.log('\n[C5] 3.2.0 sound in live view');
{
  const box = DOM['focus-controls'];
  const fake = {el: {video: {muted: true, play: () => Promise.resolve()}, mseCodecs: ''}, played: false};
  g('_go2rtc = null'); g('_liveSoundButton()');
  check('C5 no live view: no sound button', box.innerHTML === '');
  globalThis.__g = fake; g('_go2rtc = globalThis.__g'); g('_liveSoundButton()');
  check('C5 before the first frame: the button waits, disabled', /disabled/.test(box.innerHTML) && /waiting/.test(box.innerHTML));
  fake.played = true; fake.el.mseCodecs = 'avc1.640029'; g('_liveSoundButton()');
  check('C5 a stream with no sound: disabled, and says why', /disabled/.test(box.innerHTML) && /no sound/.test(box.innerHTML));
  fake.el.mseCodecs = 'avc1.640029,mp4a.40.2'; g('_liveSoundButton()');
  check('C5 a stream with sound: the button is on, the video still muted',
        !/disabled/.test(box.innerHTML) && /Sound off/.test(box.innerHTML) && fake.el.video.muted === true);
  g('toggleLiveSound()');
  check('C5 a click turns the sound on', fake.el.video.muted === false && /Sound on/.test(box.innerHTML));
  const before = box.innerHTML; box.innerHTML = 'x'; g('_liveSoundButton()');
  check('C5 ... not redrawn every second when nothing changed', box.innerHTML === 'x');
  box.innerHTML = before;
  fake.el.mseCodecs = ''; fake.el.pc = {getReceivers: () => [{track: {kind: 'audio', readyState: 'live'}}]};
  check('C5 WebRTC sound is seen from the audio track', g('_liveHasAudio(_go2rtc)') === true);
  g('_go2rtc = null'); delete globalThis.__g;
}

console.log('\n[C17] 3.4.0 detection zones');
{
  check('C17 a square is not self-crossing; a bow tie is (answer 6)',
        g('_zoneSelfCrossing([[0,0],[1,0],[1,1],[0,1]])') === false
        && g('_zoneSelfCrossing([[0,0],[1,1],[1,0],[0,1]])') === true);
  check('C17 a quarter-picture square covers a quarter of the 128 x 96 cells',
        g('_zoneCells([[0,0],[0.5,0],[0.5,0.5],[0,0.5]])') === 64 * 48);
  const img = DOM['focus-img'];
  img.getBoundingClientRect = () => ({left: 0, top: 0, width: 1000, height: 600});
  img.naturalWidth = 1600; img.naturalHeight = 800;      // letterboxed: 1000 x 500, 50 px down
  check('C17 the picture rectangle allows for the letterbox',
        JSON.stringify(g('_zoneRect()')) === JSON.stringify({left: 0, top: 50, width: 1000, height: 500}));
  const posts = [];
  const realFetch = globalThis.fetch;
  let zonesNow = [];
  globalThis.fetch = async (url, opt) => {
    if (opt && opt.method === 'POST') { posts.push([url, JSON.parse(opt.body)]); return {ok: true, json: async () => ({})}; }
    return {ok: true, json: async () => ({settings: {level: 40}, zones: zonesNow, zones_only: false})};
  };
  g("_focusCamId = 'cam1'");
  await g('zoneEditOpen()');
  check('C17 the drawing window opens for the camera in Enhanced View',
        g('_ze') && g('_ze.camId') === 'cam1' && DOM['zone-panel'].style.display === 'flex');
  const down = (x, y, ds = {}) => g('_zoneDown')({clientX: x, clientY: y, pointerId: 1, target: {dataset: ds},
                                                 preventDefault() {}});
  down(100, 100); down(600, 100); down(600, 450);
  check('C17 each click sets a point, in picture coordinates',
        JSON.stringify(g('_ze.zones[0].points')) === JSON.stringify([[0.1, 0.1], [0.6, 0.1], [0.6, 0.8]])
        && g('_ze.drawing') === 0);
  down(108, 104);
  check('C17 a click near the first point closes the zone; it gets a name and the camera level',
        g('_ze.zones[0].closed') === true && g('_ze.zones[0].name') === 'Zone 1'
        && g('_ze.zones[0].level') === 40 && g('_ze.drawing') === null);
  down(500, 300);
  check('C17 ... a click inside a closed zone selects it, no new zone', g('_ze.sel') === 0 && g('_ze.zones.length') === 1);
  down(800, 120); down(950, 450); down(800, 450); down(950, 120);
  g('zoneCloseShape()');
  check('C17 a zone whose lines cross is not closed, and the user is told',
        g('_ze.zones[1].closed') === false && /cross/.test(DOM['zone-hint'].textContent));
  check('C17 Esc stops drawing and keeps the window open (answer 23)',
        g("zoneKey({key: 'Escape', target: {}})") === true && g('_ze.drawing') === null && g('_ze') !== null);
  down(900, 300);
  check('C17 ... a later click goes on with the open zone (requirement 5)',
        g('_ze.drawing') === 1 && g('_ze.zones[1].points.length') === 5);
  g('zoneUndo()'); g('zoneUndo()');
  check('C17 Undo removes the last points', g('_ze.zones[1].points.length') === 3);
  g('_ze.zones.splice(1, 1); _ze.drawing = null; _ze.sel = null');
  for (let i = 0; i < 5; i++) g(`_ze.zones.push({name: 'X${i}', points: [[0,0],[0.1,0],[0,0.1]], level: 5, closed: true})`);
  g('_zoneStart([0.5, 0.5])');
  check('C17 at most 6 zones (requirement 8)', g('_ze.zones.length') === 6 && /6 zones/.test(DOM['zone-hint'].textContent));
  g('_ze.zones.splice(1, 5)');
  check('C17 the window warns about a small zone (answer 8)',
        (g("_ze.zones.push({name: 'Tiny', points: [[0,0],[0.02,0],[0,0.02]], level: 5, closed: true})"), g('_zoneList()'),
         /Small: \d+ cells/.test(DOM['zone-list'].innerHTML)));
  g('_ze.zones.pop()');
  g("zoneRename(0, 'Garage')"); g("zoneLevel(0, '0')");
  check('C17 rename, and Off as a sensitivity (answer 5)', g('_ze.zones[0].name') === 'Garage' && g('_ze.zones[0].level') === 0);
  check('C17 unsaved changes keep Enhanced View open', (await g('closeFocus()'), g('_ze') !== null));
  g('zoneCancel()');
  check('C17 Cancel asks first when there are changes', g('_ze') !== null && DOM['zone-cancel'].textContent === 'Discard changes?');
  DOM['zone-only'].checked = true; g('zoneOnlyChange()');
  await g('zoneDone()');
  check('C17 Done saves every zone and the switch, then closes the window',
        posts.length === 1 && posts[0][0].endsWith('/api/cameras/cam1/motion/zones')
        && posts[0][1].zones.length === 1 && posts[0][1].zones[0].name === 'Garage'
        && posts[0][1].zones_only === true && g('_ze') === null, JSON.stringify(posts));
  await g('zoneEditOpen()');
  g('zoneCancel()');
  check('C17 Cancel with no changes closes at once', g('_ze') === null);
  await g('zoneEditOpen()');
  down(100, 100);
  g('zoneFinish(true)');
  check('C17 a double click before any line leaves no zone behind', g('_ze.zones.length') === 0);
  g('zoneCancel()'); g('zoneCancel()');
  globalThis.fetch = realFetch;
  g('_focusCamId = null');
}

console.log('\n[C22] 3.7.0-rc2.0 the zone window moves and folds');
{
  const panel = DOM['zone-panel'], head = DOM['zone-head'];
  const cls = new Set();
  panel.classList = {toggle(c, on) { on ? cls.add(c) : cls.delete(c); }, contains: c => cls.has(c)};
  g('zoneFold()');
  check('C22 the fold button folds the window to its title bar, and the browser remembers',
        cls.has('zp-folded') && DOM['zone-fold'].textContent === '▸'
        && JSON.parse(localStorage.getItem('anycam.zonePanel')).folded === true);
  g('zoneFold()');
  check('C22 ... and unfolds it', !cls.has('zp-folded') && DOM['zone-fold'].textContent === '▾');
  g('zonePanelDragStart')({clientX: 910, clientY: 60, pointerId: 1, button: 0, target: {}, preventDefault() {}});
  head.onpointermove({clientX: 410, clientY: 260});
  check('C22 the title bar drags the window', panel.style.left === '400px' && panel.style.top === '256px'
        && panel.style.right === 'auto' && panel.style.bottom === 'auto');
  head.onpointerup({clientX: 2000, clientY: 2000});
  const saved = JSON.parse(localStorage.getItem('anycam.zonePanel'));
  check('C22 ... it stays on the screen, and the place is kept for next time',
        saved.left === 1200 - 280 && saved.top === 800 - 40 && head.onpointermove === null, JSON.stringify(saved));
  panel.style = {};
  g('_zonePanelRestore()');
  check('C22 the next opening puts the window back there', panel.style.left === (1200 - 280) + 'px');
  g('zonePanelDragStart')({clientX: 0, clientY: 0, pointerId: 2, button: 0, target: {id: 'zone-fold'}, preventDefault() {}});
  check('C22 ... a press on the fold button is not a drag', head.onpointermove === null);
  panel.style = {}; delete _store['anycam.zonePanel'];

  // 5.0.0-rc5: the X, and the place on a phone
  g('zonePanelDragStart')({clientX: 0, clientY: 0, pointerId: 3, button: 0, target: {id: 'zone-x'}, preventDefault() {}});
  check('5.0.0-rc5 a press on the X is not a drag', head.onpointermove === null);
  const newZe = dirty => g(`_ze = {camId: 'cam1', zones: [], press: 0, cancelArmed: 0, dirty: ${dirty}}`);
  cls.add('zp-folded'); newZe(true); g('zoneX()');
  check('5.0.0-rc5 the X with unsaved changes unfolds the window and names Done and Cancel',
        g('_ze') !== null && !cls.has('zp-folded') && /Done.*Cancel/.test(DOM['zone-hint'].textContent));
  cls.add('zp-folded'); newZe(false); g('zoneX()');
  check('5.0.0-rc5 the X closes a folded window with no changes', g('_ze') === null && panel.style.display === 'none');
  const width = window.innerWidth;
  DOM['focus-bar'] = el('focus-bar', {offsetHeight: 108});
  panel.style = {}; delete _store['anycam.zonePanel'];
  window.innerWidth = 360; g('_zonePanelRestore()');
  check('5.0.0-rc5 on a phone the window opens above the bar', panel.style.bottom === '116px');
  window.innerWidth = width; g('_zonePanelRestore()');
  check('5.0.0-rc5 ... and on a wide screen at its usual place', panel.style.bottom === '');
  delete DOM['focus-bar']; panel.style = {}; cls.clear(); delete _store['anycam.zonePanel'];
}

console.log('\n[D3] 3.1.0 card order');
{
  const take = (a, b) => page.slice(page.indexOf(a), page.indexOf(b));
  vm.runInThisContext(take('function _stableCardKey', 'function renderGrid')
                      + take('/* ── 3.1.0 (D3)', 'function buildCard'));
  const grid = {kids: [], moves: 0,
    querySelectorAll() { return this.kids.slice(); },
    appendChild(c) { this.moves++; this.kids = this.kids.filter(k => k !== c); this.kids.push(c); c.parentNode = this; return c; },
    insertBefore(c, ref) {
      this.moves++; this.kids = this.kids.filter(k => k !== c);
      const i = ref ? this.kids.indexOf(ref) : this.kids.length;
      this.kids.splice(i, 0, c); c.parentNode = this; return c;
    }};
  const mk = (key, left) => {
    const cls = new Set();
    const c = {dataset: {stableKey: key}, parentNode: grid,
      classList: {add: (...a) => a.forEach(x => cls.add(x)), remove: (...a) => a.forEach(x => cls.delete(x)),
                  has: x => cls.has(x)},
      get nextSibling() { const k = grid.kids; return k[k.indexOf(c) + 1] || null; },
      closest() { return c; }, getBoundingClientRect: () => ({left, width: 100})};
    return c;
  };
  const A = mk('10.0.0.31:554', 0), B = mk('10.0.0.32:554', 100), C = mk('10.0.0.33:554', 200);
  grid.kids = [A, B, C];
  globalThis.cameras = [{id: 'b', ip: '10.0.0.32', port: 554}, {id: 'a', ip: '10.0.0.31', port: 554},
                        {id: 'c', ip: '10.0.0.33', port: 554}];
  g('_cardOrderApply')(grid);
  check('D3 the cards follow the order the add-on sent',
        grid.kids.map(k => k.dataset.stableKey).join() === '10.0.0.32:554,10.0.0.31:554,10.0.0.33:554');
  grid.moves = 0; g('_cardOrderApply')(grid);
  check('D3 ... and are not moved when already in order (a move restarts a live stream)', grid.moves === 0);

  const sent = [];
  const realFetch = globalThis.fetch, realQSA = document.querySelectorAll, realGet = document.getElementById;
  globalThis.fetch = async (url, opt) => { sent.push([url, opt && JSON.parse(opt.body)]); return {ok: true}; };
  document.querySelectorAll = () => [];
  document.getElementById = id => id === 'cam-grid' ? grid : realGet(id);
  document.elementFromPoint = () => C;
  const handle = {closest: () => B, setPointerCapture() {}};
  g('cardDragStart')({button: 0, pointerId: 1, preventDefault() {}}, handle);
  check('D3 drag: the card is marked while it moves', B.classList.has('drag-src'));
  grid.getBoundingClientRect = () => ({left: 0, top: 0, width: 1000, height: 400});
  handle.onpointermove({clientX: 290, clientY: 10});
  const line = DOM['card-drop-line'].style;
  check('D4 the drop place is an upright line in the gap after the card under the pointer',
        line.display === 'block' && line.left === (200 + 100 + 8 - 2) + 'px' && line.width === '4px',
        JSON.stringify(line));
  grid.moves = 0;
  handle.onpointerup({type: 'pointerup'});
  await flush();
  check('D3 drop: the card moves once, to the new place',
        grid.moves === 1 && grid.kids.map(k => k.dataset.stableKey).join() === '10.0.0.31:554,10.0.0.33:554,10.0.0.32:554');
  check('D3 ... the order goes to the add-on, and the page keeps it',
        sent.length === 1 && sent[0][0].endsWith('/api/card_order')
        && sent[0][1].order.join() === '10.0.0.31:554,10.0.0.33:554,10.0.0.32:554'
        && cameras.map(c => c.id).join() === 'a,c,b', JSON.stringify(sent));
  g('cardDragStart')({button: 0, pointerId: 2, preventDefault() {}}, handle);
  handle.onpointermove({clientX: 10, clientY: 10});
  handle.onpointercancel({type: 'pointercancel'});
  check('D3 a cancelled drag moves nothing and sends nothing', sent.length === 1 && !B.classList.has('drag-src'));
  check('D4 ... the line goes away when the drag ends', DOM['card-drop-line'].style.display === 'none');
  // one column (a phone held upright): a level line above or below the card
  grid.getBoundingClientRect = () => ({left: 0, top: 0, width: 110, height: 900});
  C.getBoundingClientRect = () => ({left: 0, top: 300, width: 100, height: 200});
  g('cardDragStart')({button: 0, pointerId: 3, preventDefault() {}}, handle);
  handle.onpointermove({clientX: 50, clientY: 450});
  const l2 = DOM['card-drop-line'].style;
  check('D4 stacked cards: a level line below the card when the pointer is in its lower half',
        l2.height === '4px' && l2.width === '100px' && l2.top === (300 + 200 + 8 - 2) + 'px'
        && g('_cardDrag.after') === true, JSON.stringify(l2));
  handle.onpointercancel({type: 'pointercancel'});
  globalThis.fetch = realFetch; document.querySelectorAll = realQSA; document.getElementById = realGet;
}

// ── 3.7.3 (B42): a still-picture card asks once per new picture ─────────────
console.log('\n[T] still-picture cards');
{
  const sStart = page.indexOf('/* ── Snapshot polling');
  const sEnd = page.indexOf('/* ── Scan cancel');
  vm.runInThisContext(page.slice(sStart, sEnd).replace(/^const /gm, 'var '));
  const asked = [], made = [], revoked = [];
  let count = '7';
  const img = el('img-x', {dataset: {snap: 'x'}});
  const ph = el('ph-x', {style: {display: 'flex'}});
  ph.querySelector = () => ({textContent: ''});
  const realQS = document.querySelector, realGet = document.getElementById, realFetch = globalThis.fetch;
  const realURL = globalThis.URL;
  document.querySelector = sel => (sel.includes('"x"') ? img : null);
  document.getElementById = id => (id === 'ph-x' ? ph : realGet(id));
  globalThis.URL = {createObjectURL: () => { made.push(1); return 'blob:' + made.length; },
                    revokeObjectURL: u => revoked.push(u)};
  globalThis.fetch = async url => { asked.push(url);
    return {ok: true, status: 200, headers: {get: k => (k === 'X-Frame-Count' ? count : null)},
            blob: async () => 'B'}; };
  g("startSnap('x')"); await flush(); await flush();
  check('B42 the first request asks for any picture (after=-1)', /\/snapshot\/x\?after=-1&t=/.test(asked[0]), asked[0]);
  img.onload();
  check('B42 ... the picture is shown, the placeholder hidden',
        img.src === 'blob:1' && img.style.display === '' && ph.style.display === 'none');
  advance(60); await flush(); await flush();
  check('B42 the next request names the picture shown (after=7)', /after=7&/.test(asked[1]), asked[1]);
  check('B42 ... the same picture again is not drawn again', made.length === 1);
  count = '8';
  advance(60); await flush(); await flush();
  img.onload();
  check('B42 a newer picture is drawn, the old blob freed',
        img.src === 'blob:2' && revoked.includes('blob:1') && /after=7&/.test(asked[2]));
  const n = asked.length;
  g("stopSnap('x')");
  advance(500); await flush(); await flush();
  check('B42 stopSnap ends the requests', asked.length === n);
  document.querySelector = realQS; document.getElementById = realGet;
  globalThis.fetch = realFetch; globalThis.URL = realURL;
}

// ── 3.8.2: B66 the log link inside HA, B62 the WebRTC report ────────────────
console.log('\n[3.8.2] log link inside HA (B66), WebRTC report (B62)');
{
  const grab = name => {
    const i = page.indexOf('function ' + name + '(');
    let depth = 0, j = page.indexOf('{', i);
    for (let k = j; k < page.length; k++) {
      if (page[k] === '{') depth++;
      else if (page[k] === '}' && --depth === 0) return page.slice(i, k + 1);
    }
  };
  vm.runInThisContext(grab('_haNavigate') + '\nglobalThis.__haNav = _haNavigate;');
  const realWindow = globalThis.window, realCE = globalThis.CustomEvent;
  globalThis.CustomEvent = class { constructor(type, init) { this.type = type; Object.assign(this, init || {}); } };
  const pushed = [], fired = [];
  const top = {location: {origin: 'https://ha.example', pathname: '/hassio/ingress/abc', search: '?x=1'},
               history: {pushState: (st, t, path) => pushed.push([st, path])},
               dispatchEvent: e => fired.push(e)};
  globalThis.window = {top, location: {origin: 'https://ha.example'}};
  const ok = __haNav('/config/app/x_camera_discovery/logs');
  check('B66 the log link navigates the HA window in place: history entry with the page it came from',
        ok === true && pushed.length === 1 && pushed[0][1] === '/config/app/x_camera_discovery/logs'
        && pushed[0][0].from === '/hassio/ingress/abc?x=1', JSON.stringify(pushed));
  check("B66 ... then tells HA's router, as HA's own navigate() does (location-changed, replace false)",
        fired.length === 1 && fired[0].type === 'location-changed' && fired[0].detail.replace === false
        && fired[0].bubbles === true && fired[0].composed === true);
  globalThis.window = {top: {get location() { throw new Error('cross-origin'); }}, location: {origin: 'https://ha.example'}};
  const cross = __haNav('/x');
  const alone = {location: {origin: 'https://ha.example'}}; alone.top = alone;
  globalThis.window = alone;
  const noParent = __haNav('/x');
  check('B66 ... another origin, or no HA window around the page: false, so the page loads the log instead',
        cross === false && noParent === false);
  globalThis.window = realWindow; globalThis.CustomEvent = realCE;
  check('B66 ... the fallback full page load is still there',
        page.includes('if (_haNavigate(path)) return;')
        && page.includes('window.top.location.href = window.top.location.origin + path'));

  vm.runInThisContext(grab('_webrtcDiagSummary') + '\nglobalThis.__diag = _webrtcDiagSummary;');
  const stats = new Map([
    ['L1', {id: 'L1', type: 'local-candidate', candidateType: 'host', protocol: 'udp', address: '192.168.50.20', port: 50000, networkType: 'wifi'}],
    ['L2', {id: 'L2', type: 'local-candidate', candidateType: 'srflx', protocol: 'udp', address: '203.0.113.9', port: 4000}],
    ['R1', {id: 'R1', type: 'remote-candidate', candidateType: 'host', protocol: 'udp', address: '10.0.0.24', port: 28555}],
    ['P1', {id: 'P1', type: 'candidate-pair', state: 'failed', localCandidateId: 'L1', remoteCandidateId: 'R1'}],
    ['P2', {id: 'P2', type: 'candidate-pair', state: 'succeeded', nominated: true, localCandidateId: 'L2', remoteCandidateId: 'R1'}],
    ['X',  {id: 'X', type: 'inbound-rtp'}]]);
  const d = __diag(stats, 'connected', 1234.4);
  check('B62 the WebRTC report lists the routes each side offered',
        d.local.join('|') === 'host/udp 192.168.50.20:50000 wifi|srflx/udp 203.0.113.9:4000'
        && d.remote.join('|') === 'host/udp 10.0.0.24:28555', JSON.stringify(d));
  check('B62 ... how the route checks fared, the route used, the outcome and the time',
        d.pairs.failed === 1 && d.pairs.succeeded === 1
        && d.selected === 'srflx/udp 203.0.113.9:4000 -> host/udp 10.0.0.24:28555'
        && d.outcome === 'connected' && d.ms === 1234);
  const many = new Map(Array.from({length: 30}, (_, i) => ['c' + i, {id: 'c' + i, type: 'local-candidate',
    candidateType: 'host', protocol: 'udp', address: '10.0.0.' + i, port: 1}]));
  check('B62 ... at most 12 routes per side are sent', __diag(many, 'failed', 5).local.length === 12);
  check('B62 both live views pass the report on, once per camera, place and outcome',
        (page.match(/kind === 'webrtc-diag'/g) || []).length === 2 && page.includes('_liveDiagSent.has(key)')
        && page.includes("this._emit('webrtc-diag'"));
}

// ── 3.8.3: C27 restore the motion and zone settings ──────────────────────────
console.log('\n[3.8.3] restore motion and zone settings (C27)');
{
  const grab = name => {
    const i = page.indexOf('function ' + name + '(');
    let depth = 0, j = page.indexOf('{', i);
    for (let k = j; k < page.length; k++) {
      if (page[k] === '{') depth++;
      else if (page[k] === '}' && --depth === 0) return page.slice(i, k + 1);
    }
  };
  vm.runInThisContext('async ' + grab('_rsDeviceCopies')
                      + '\nglobalThis.__rsDev = _rsDeviceCopies;');
  const f = (name, n) => ({name, text: async () => 'x'.repeat(n)});
  const files = [f('notes.txt', 5), f('anycam-motion-20261001-080000.json', 10), f('anycam-motion-20261003-080000.json', 10),
                 f('other.json', 10), ...Array.from({length: 25}, (_, i) => f('anycam-motion-20260901-0800' + String(i).padStart(2, '0') + '.json', 10))];
  const sent = await __rsDev(files);
  check('C27 a folder on the device: only copies are sent, newest first, at most 20',
        sent.length === 20 && sent[0].name === 'anycam-motion-20261003-080000.json'
        && sent[1].name === 'anycam-motion-20261001-080000.json' && sent.every(c => c.name.startsWith('anycam-motion-')));
  const big = await __rsDev([f('anycam-motion-2.json', 600000), f('anycam-motion-1.json', 600000)]);
  check('C27 ... and under the add-on\'s 1 MB request limit', big.length === 1 && big[0].name === 'anycam-motion-2.json');

  const els = {};
  const el = id => (els[id] = els[id] || {id, innerHTML: '', textContent: '', disabled: false, style: {}});
  const realDoc = globalThis.document;
  globalThis.document = {getElementById: el, querySelectorAll: () => []};
  vm.runInThisContext(grab('esc') + '\n' + grab('_rsWhen') + '\n' + grab('_rsChosen') + '\n' + grab('rsCount') + '\n'
                      + grab('_rsShow') + '\nglobalThis.__rsShow = _rsShow;');
  __rsShow({where: '/media/anycam/settings', copies: 3, cameras: [
    {id: 'a', name: 'Yard <cam>', found: true, saved: '2026-10-18T14:03', by: 'key', aspect_changed: false, zones: 2, custom: true, armed: true},
    {id: 'b', name: 'Gate', found: true, saved: '2026-10-17T09:00', by: 'mac', aspect_changed: true, zones: 0, custom: false, armed: false},
    {id: 'c', name: 'Shed', found: false}]});
  const html = els['rs-list'].innerHTML;
  check('C27 the dialog lists each camera with the date found, or "no saved settings"',
        html.includes('Yard &lt;cam&gt;') && html.includes('saved 2026-10-18 14:03 · settings · 2 zones · armed')
        && /disabled>.*Shed.*no saved settings/.test(html)
        && els['rs-where'].textContent === '3 copies in /media/anycam/settings: saved settings for 2 of 3 camera(s).',
        html.slice(0, 200));
  check('C27 ... says when a camera was found by MAC address, and warns when the picture shape changed',
        html.includes('found by MAC address') && html.includes('The picture shape changed'));
  globalThis.document = realDoc;
  check('C27 Restore sends the same source again with the chosen cameras, then reloads the cards',
        page.includes('JSON.stringify({..._rsSource, apply: ids})') && /closeRestore\(\);\s*loadCameras\(\);/.test(page));
  check('C27 a folder picker only where the browser has one (webkitdirectory), else a note',
        page.includes("'webkitdirectory' in document.createElement('input')") && page.includes("'rs-device-note'"));
}

// ── 3.8.4: B69 a drag out of a dialog does not close it ─────────────────────
console.log('\n[3.8.4] dialogs: a drag out does not close them (B69)');
{
  const grab = name => {
    const i = page.indexOf('function ' + name + '(');
    let depth = 0, j = page.indexOf('{', i);
    for (let k = j; k < page.length; k++) {
      if (page[k] === '{') depth++;
      else if (page[k] === '}' && --depth === 0) return page.slice(i, k + 1);
    }
  };
  vm.runInThisContext(grab('_backdropClickIgnored') + '\nglobalThis.__bdIgnored = _backdropClickIgnored;');
  const backdrop = {classList: {contains: c => c === 'modal-backdrop'}};
  const field = {classList: {contains: () => false}};
  check('B69 a press in a field released on the backdrop does not close the dialog',
        __bdIgnored(backdrop, field) === true);
  check('B69 ... a press and release on the backdrop still closes it; clicks inside are untouched',
        __bdIgnored(backdrop, backdrop) === false && __bdIgnored(field, field) === false
        && __bdIgnored(field, backdrop) === false && __bdIgnored(null, field) === false);
  check('B69 ... the press is recorded before any handler, and the click stopped in the capture phase',
        page.includes("document.addEventListener('pointerdown', e => { _pressTarget = e.target; }, true);")
        && page.includes("if (_backdropClickIgnored(e.target, _pressTarget)) e.stopPropagation(); }, true);"));
}

// ── 3.9.0-rc1.0: B81 cards paused behind Enhanced View, B62 playback numbers, C31 zone list ──
console.log('\n[3.9.0] cards stay paused behind Enhanced View (B81), playback numbers (B62)');
{
  const grab = name => {
    const i = page.indexOf('function ' + name + '(');
    let depth = 0, j = page.indexOf('{', i);
    for (let k = j; k < page.length; k++) {
      if (page[k] === '{') depth++;
      else if (page[k] === '}' && --depth === 0) return page.slice(i, k + 1);
    }
  };
  check('B81 a card player does not connect while Enhanced View is open (its own restarts included)',
        page.includes("if (typeof this.anycamHold === 'function' && this.anycamHold()) return false;")
        && page.includes("el.anycamHold = () => !!_focusCamId;"));
  check('B81 ... closing Enhanced View clears the camera before the cards resume',
        page.indexOf('_focusCamId  = null;', page.indexOf('async function closeFocus')) <
        page.indexOf('cardLivePauseAll(false);', page.indexOf('async function closeFocus')));

  vm.runInThisContext(grab('_playbackSummary') + '\nglobalThis.__play = _playbackSummary;');
  const stats = new Map([
    ['a', {type: 'inbound-rtp', kind: 'audio', packetsLost: 99}],
    ['v', {type: 'inbound-rtp', kind: 'video', frameWidth: 1280, frameHeight: 720, framesPerSecond: 19.5,
           framesReceived: 400, framesDecoded: 390, framesDropped: 10, freezeCount: 3, totalFreezesDuration: 4.2,
           packetsReceived: 5000, packetsLost: 12, jitter: 0.035, bytesReceived: 5000000}]]);
  const w = __play(stats, null, 20000);
  check('B62 WebRTC playback: size, rate, decoded and dropped, freezes, lost packets, jitter, bitrate (video only)',
        w.mode === 'WebRTC' && w.width === 1280 && w.dropped === 10 && w.freezes === 3 && w.lost === 12
        && w.jitter_ms === 35 && w.kbps === 2000 && w.seconds === 20, JSON.stringify(w));
  const video = {videoWidth: 3840, videoHeight: 2160, currentTime: 10,
                 buffered: {length: 1, end: () => 22.5},
                 getVideoPlaybackQuality: () => ({totalVideoFrames: 600, droppedVideoFrames: 4})};
  const m = __play(null, video, 20000);
  check('B62 MSE playback: decoded, dropped and how far behind live',
        m.mode === 'MSE' && m.decoded === 600 && m.dropped === 4 && m.behind_s === 12.5, JSON.stringify(m));

  const sent = [];
  const realFetch = globalThis.fetch;
  globalThis.fetch = (url, opt) => { sent.push(JSON.parse(opt.body)); return Promise.resolve({}); };
  vm.runInThisContext(grab('_livePlayReport') + '\nglobalThis.__send = _livePlayReport;');
  __send('ms', 'card', w); __send('ms', 'card', w); __send('ms', 'enhanced view', m);
  globalThis.fetch = realFetch;
  check('B62 ... one report per camera and place every 5 minutes',
        sent.length === 2 && sent[0].where === 'card' && sent[1].where === 'enhanced view'
        && sent[0].diag.kind === 'playback', JSON.stringify(sent.map(x => x.where)));
  check('B62 ... both live views send it',
        (page.match(/kind === 'play-diag'/g) || []).length === 2 && page.includes("this._emit('play-diag'"));
  check('C31 the Storage tab shows the whole zone list as hover text',
        page.includes('title="Zones, the first started it: \' + esc(f.zone) + \'"'));
  check('C32 the Cog panel offers the engine and says what the slider means for each',
        page.includes("function csEngineShow()") && page.includes("Sensitivity sets the smallest object that records"));
  check('C32 ... with the global settings on, the engine saves at once, alone',
        page.includes("body: JSON.stringify({engine: document.getElementById('cs-engine').value})")
        && page.includes("if (!camId || !_csGlobal) return;"));
  check('C32 answer 14: a camera judged from still pictures shows a warning on its card and in the cog',
        page.includes("(red ? ' \u26a0' : '')") || page.includes("(red ? ' ⚠' : '')"));
  check('D6 the scans for chosen hosts are grey until a host is checked or an address typed',
        page.includes("const none = !getSelectedIPs().length;") && page.includes("if (b) b.disabled = none || _psRunning;")
        && (page.match(/psUpdateButtons\(\);/g) || []).length >= 4);
  check('D6 ... Deeper Scan sends its mode; its cards load when it ends',
        page.includes("const body = ips.length === 1 ? {ip: ips[0], mode} : {ips, mode};")
        && page.includes("if (s.mode === 'deeper') loadCameras();"));
  check('D6 ... Rescan Entire System keeps the menu open until the first new camera, then shows the cameras',
        page.includes("if (_rescanWatch && s.running && (s.new_cameras || 0) > 0) {")
        && page.includes("if (document.getElementById('pscan-view').classList.contains('active')) {")
        && page.includes("if (!fromMenu && !document.getElementById('cameras-view').classList.contains('active'))"));
  check('D7 Back to Cameras shows in the status bar on every menu but the cameras',
        page.includes("if (back) back.style.display = (viewMap[v] && v !== 'cameras') ? '' : 'none';"));
  // 4.5.0 (C37): the Live menu (C35) is gone; MSE still jumps to the live edge
  check('C36 no Live menu: both players use WebRTC with MSE as the player\'s own fallback',
        !page.includes('liveModeNow') && !page.includes('_liveAutoCheck')
        && page.includes("const LIVE_MODE = 'webrtc,mse';")
        && page.includes("el.mode  = jpeg ? 'mjpeg' : rtcOnly ? 'webrtc' : _liveModeFor(lvCodec);")
        && page.includes("el.mode  = /jpe?g/i.test(cardCodec) ? 'mjpeg' : _liveModeFor(cardCodec);")
        && page.includes("localStorage.removeItem('anycam-live-mode')"));
  check('C35 MSE jumps to the live edge when more than 2 s behind, and the jump counts as a poor second (C37)',
        page.includes('const LIVE_BEHIND_MAX_S = 2.0;')
        && page.includes('if (end - v.currentTime > LIVE_BEHIND_MAX_S) {')
        && page.includes('this._edgeJumps = (this._edgeJumps || 0) + 1;'));
  check('C34 a recording camera gets the red border on its card and around Enhanced View',
        page.includes("_cardRecMark(cam.id, rec);") && page.includes("_focusRecMark();")
        && page.includes("(_recording[cam.id] ? ' card-rec' : '')"));
  check('C32 ... the cog warning follows the server', page.includes("dg.style.display = d.detector === 'snapshots' ? '' : 'none';"));
}

// 4.2.0 (B83): the no-video advice names the cause
{
  globalThis.__nv1 = {pc: {getStats: async () => new Map([['r', {type: 'inbound-rtp', kind: 'video', packetsReceived: 70, packetsLost: 30}]])}};
  globalThis.__nv2 = {pc: {getStats: async () => new Map([['r', {type: 'inbound-rtp', kind: 'video', packetsReceived: 100, packetsLost: 1}]])}};
  globalThis.__nv3 = {video: {buffered: {length: 0}}};
  globalThis.__nv4 = {video: {buffered: {length: 1}}};
  globalThis.__nv5 = {pc: {remoteDescription: null, getStats: async () => new Map()}};   // 4.3.1 (B97)
  const c = await Promise.all([1, 2, 3, 4].map(i => g('_noVideoCause(__nv' + i + ')')));
  check('B97 no answer from go2rtc: the camera did not answer', await g('_noVideoCause(__nv5)') === 'the camera did not answer');
  check('B97 ... the advice names the camera, not the network',
        g("_noVideoHelp('no video within 15 s (the camera did not answer)')") === g('CAMERA_BUSY_HELP')
        && !g('CAMERA_BUSY_HELP').includes('network'));
  check('B83 the cause: 30% lost; video with little loss; nothing; MSE data',
        c.join('|') === '30% of packets lost|video arrived, no picture|no video arrived|video arrived, no picture', c.join('|'));
  check('B83 ... the advice: network, codec, or both',
        g("_noVideoHelp('no video within 15 s (30% of packets lost)')") === g('NETWORK_HELP')
        && g("_noVideoHelp('no video within 15 s (video arrived, no picture)')") === g('SMART_CODEC_HELP')
        && g("_noVideoHelp('no video within 15 s (no video arrived)')") === g('NO_VIDEO_HELP')
        && g('NO_VIDEO_HELP').includes('network') && g('NO_VIDEO_HELP').includes('Smart Codec'));
}
check('B90 a player whose connection closed sends no playback report',
      page.includes('if (this.pcState === WebSocket.CLOSED && this.wsState === WebSocket.CLOSED) return;'));
check('B92 the player asks no STUN server; hls.js comes from the add-on, on demand',
      page.includes('{iceServers: []}') && page.includes("s.src = BASE + '/static/hls.min.js';")
      && !page.includes('stun:') && !page.includes('jsdelivr'));

// 4.4.0 (D10): ?embed=<id> shows one card alone, also after its login changes the id
{
  const grab2 = name => {
    const i = page.indexOf('function ' + name + '(');
    let depth = 0, j = page.indexOf('{', i);
    for (let k = j; k < page.length; k++) {
      if (page[k] === '{') depth++;
      else if (page[k] === '}' && --depth === 0) return page.slice(i, k + 1);
    }
  };
  vm.runInThisContext("var EMBED_ID = 'c2', _embedMatch = null;\n" + grab2('embedFilter')
                      + '\nglobalThis.__embed = embedFilter;');
  const list = [{id: 'c1', ip: '10.0.0.5'}, {id: 'c2', ip: '10.0.0.6', channel: 2}, {id: 'c3', ip: '10.0.0.6', channel: 3}];
  const first = globalThis.__embed(list).map(c => c.id).join(',');
  const after = globalThis.__embed([{id: 'c1', ip: '10.0.0.5'}, {id: '10.0.0.6_onvif_tok', ip: '10.0.0.6', channel: 2}])
                  .map(c => c.id).join(',');
  check('D10 the embedded page shows only its camera, also after a login gives it a new id',
        first === 'c2' && after === '10.0.0.6_onvif_tok', first + ' / ' + after);
  vm.runInThisContext("EMBED_ID = '';");
  check('D10 ... without embed every card shows', globalThis.__embed(list).length === 3);
  check('D10 the Restart bar asks first and restarts only on the button',
        page.includes("confirm('Restart Home Assistant now?") && page.includes("fetch(BASE + '/api/ha-restart', {method: 'POST'})")
        && page.includes("document.getElementById('ha-restart-bar').style.display = d.restart_needed ? '' : 'none'"));
}

// 4.7.0 (C39, C41): the feed light and the keyframe line
{
  console.log('\n[KA] 4.7.0 feed light and keyframe interval');
  const grab = name => {
    const i = page.indexOf('function ' + name + '(');
    let depth = 0, j = page.indexOf('{', i);
    for (let k = j; k < page.length; k++) {
      if (page[k] === '{') depth++;
      else if (page[k] === '}' && --depth === 0) return page.slice(i, k + 1);
    }
  };
  const at = page.indexOf('const CONN_PING_MS'), to = page.indexOf('setInterval(connTick');
  let sent = [], socks = [];
  globalThis.__WS = function (url) { this.url = url; this.readyState = 1; this.send = d => sent.push(d); this.close = () => {}; socks.push(this); };
  const setup = new Function('performance', 'document', 'WebSocket', '_wsURL', 'showToast', 'esc', 'jsArg', '_focusCamId',
    page.slice(at, to) + grab('dotClass') + grab('statusDotHTML') + 'const _feedStrip = {};' + grab('feedStripHTML')
    + 'return {connLook, connTick, connReset, statusDotHTML, feedStripHTML, _camLink, _feedStrip, _conn};');
  let clock = 1000;
  const C = setup({now: () => clock}, {hidden: false, querySelectorAll: () => []}, globalThis.__WS, p => p, () => {}, x => String(x), x => "'" + x + "'", null);
  // one answer every 2 s after this many ms (null: none)
  const run = times => { C.connReset(); socks.at(-1).onopen();
    for (const ms of times) { const n = sent.at(-1), t = clock; if (ms !== null) { clock = t + ms; socks.at(-1).onmessage({data: n}); } clock = t + 2000; C.connTick(); }
    return C.connLook('c1', clock); };
  const near = ms => { C._camLink.c1 = {ms, lost: 0, of: 5, silent: 0}; };
  near(3);
  let f = run([12, 12, 12, 12]);
  check('KA1 5.0.0-rc16 the light adds both parts: 12 ms + 3 ms is green, and a tap names both',
        f.state === 'green' && f.why === '15 ms in all. This device to AnyCam: 12 ms. AnyCam to the camera: 3 ms', JSON.stringify(f));
  near(40); f = run([12, 12, 12]);
  check('KA1 ... 12 + 40 ms is yellow though each part is fast', f.state === 'yellow', JSON.stringify(f));
  near(3); check('KA1 ... 600 ms on the device\'s part is red', run([600, 600, 600]).state === 'red');
  f = run([12, null, 12, 12]);
  check('KA1 ... an answer lost on the way to this device is yellow', f.state === 'yellow' && f.why.includes('lost or late'), JSON.stringify(f));
  f = run([12, null, null, null]);
  check('KA1 ... none for 5 s is red, and names the part', f.state === 'red' && f.why.startsWith('This device to AnyCam: no answer'), JSON.stringify(f));
  C._camLink.c1 = {ms: 3, lost: 1, of: 5, silent: 0};
  check('KA1 ... the same on the camera\'s part', run([12, 12]).state === 'yellow');
  C._camLink.c1 = {ms: null, lost: 5, of: 5, silent: 9}; f = run([12, 12]);
  check('KA1 ... and none there', f.state === 'red' && f.why === 'AnyCam to the camera: no answer for 9 s', JSON.stringify(f));
  C._camLink.c1 = {}; check('KA1 ... not measured yet: grey', run([12]).state === 'grey');
  const before = socks.length; run([12, null, null, null, null, null, null, null]);
  check('KA1 ... a silent socket is opened again, not at every tick', socks.length === before + 2, String(socks.length - before));
  near(3); run([12, 12]);
  const dot = C.statusDotHTML({id: 'c1', status: 'ready'});
  check('KA2 the dot beside the name is the light; a tap tells why without opening Enhanced View',
        dot.includes('status-dot feed-dot fl-green') && dot.includes("event.stopPropagation();connWhy('c1')"), dot);
  check('KA2 ... before a camera is logged in it shows the setup problem, as before',
        C.statusDotHTML({id: 'c1', status: 'needs_credentials'}) === '<div class="status-dot dot-warning"></div>');
  {
    // 5.0.0-rc19: a camera AnyCam knows, at a new address
    const sent = [];
    const K = new Function('_motionEnabled', 'cameras', '__sent', "let _known = [], _knownBusy = false; const BASE = '', bar = {innerHTML: ''};"
      + 'const document = {getElementById: () => bar, querySelectorAll: () => []}, showToast = () => {}, loadCameras = async () => {}, updateCard = c => __sent.push(c.id);'
      + 'const fetch = async (u, o) => { __sent.push(JSON.parse(o.body)); return {ok: true, json: async () => ({restored: [], offers: []})}; };'
      + ['esc', 'jsArg', '_knownOf', '_knownShow', 'knownHTML', 'knownCardHTML'].map(grab).join('\n') + '\n' + grab('knownAnswer').replace(/^(async )?/, 'async ')
      + '\nreturn {bar, _knownShow, knownCardHTML, knownAnswer};')({b: true}, [{id: 'a'}, {id: 'b'}, {id: 'z'}], sent);
    const o = {id: 'aa:bb', ip: '10.0.0.34', was: '10.0.0.17', login: true, names: ['Yard', '<b>Gate'], cameras: [], watched: true, old_cards: 0};
    K._knownShow([o], true);
    check('KN20 before the password: the message asks for it, with Start fresh and no Restore settings',
          K.bar.innerHTML.includes('2 cameras found at a new address: 10.0.0.34') && K.bar.innerHTML.includes('Enter the password')
          && K.bar.innerHTML.includes('Start fresh') && !K.bar.innerHTML.includes('>Restore settings<')
          && K.bar.innerHTML.includes('&lt;b&gt;Gate') && K.knownCardHTML({id: 'a'}) === '', K.bar.innerHTML);
    K._knownShow([{...o, login: false, cameras: ['a', 'b'], old_cards: 2}], true);
    check('KN21 after it: both buttons, the old cards named, and only its cards drawn again',
          K.bar.innerHTML.includes('>Restore settings<') && K.bar.innerHTML.includes('replaces the old cards') && sent.join() === 'a,b', sent.join());
    check('KN22 each card says it does not record, with its own Restore; not while detection is on, not on other cards',
          K.knownCardHTML({id: 'a'}).includes('Not recording: motion detection is off') && K.knownCardHTML({id: 'a'}).includes('>Restore<')
          && !K.knownCardHTML({id: 'b'}).includes('Not recording') && K.knownCardHTML({id: 'b'}).includes('>Restore<')
          && K.knownCardHTML({id: 'z'}) === '');
    sent.length = 0;
    await K.knownAnswer('aa:bb', 'restore', 'a'); await K.knownAnswer('aa:bb', 'restore'); await K.knownAnswer('aa:bb', 'fresh');
    check('KN23 the buttons send one camera, all of them, or Start fresh', JSON.stringify(sent.filter(x => x.id))
          === '[{"id":"aa:bb","action":"restore","cameras":["a"]},{"id":"aa:bb","action":"restore"},{"id":"aa:bb","action":"fresh"}]', JSON.stringify(sent));
  }
  check('KA2 no strip while nothing is stuck', C.feedStripHTML({id: 'c1', status: 'ready'}).includes('display:none'));
  C._feedStrip.c1 = {text: 'Full-quality stream stuck since 3:21 PM', why: 'y'};
  const strip = C.feedStripHTML({id: 'c1', status: 'ready'});
  check('KA2 a stuck stream: the strip names it, and a tap tells why', !strip.includes('display:none')
        && strip.includes('Full-quality stream stuck since 3:21 PM') && strip.includes('feedStripWhy('), strip);
  {
    const painted = [];
    vm.runInThisContext(grab('syncFeed').replace('updateCard(c)', '__painted.push(c.id)').replace('connFocusShow();', '')
      .replace("document.querySelectorAll('[data-strip]')", '[]').replace("fetch(BASE + '/api/feed')", '__feed()')
      .replace(/\bcameras\b/g, '__cams').replace('function syncFeed', 'globalThis.__sync = async function'));
    globalThis.__painted = painted;
    globalThis.__cams = [{id: 'm1', upgrade_missing: true}, {id: 'm2', upgrade_missing: true}, {id: 'm3'}];
    globalThis.__feed = async () => ({json: async () => ({m1: {missing: false}, m2: {missing: true}, m3: {missing: false}})});
    await __sync(); await __sync();
    check('KA2b video arrived: an open page repaints that card once, and no other', painted.join() === 'm1'
          && !__cams[0].upgrade_missing && __cams[1].upgrade_missing, painted.join());
  }
  vm.runInThisContext('var __kfEl = {textContent: "", style: {}};\n'
    + grab('_kfShow').replace("document.getElementById('focus-kf')", '__kfEl') + '\nglobalThis.__kf = _kfShow;');
  g('__kf("Every 2 seconds")');
  check('KA3 C41 the keyframe line reads "Detected Keyframe Interval: Every 2 seconds"',
        g('__kfEl.textContent') === 'Detected Keyframe Interval: Every 2 seconds' && g('__kfEl.style.display') === '');
  g('__kf("")');
  check('KA3 ... and hides with no answer', g('__kfEl.style.display') === 'none');
}

// ── LB. 5.0.0 (C48): the AI window asks before a download ───────────────────
{
  const box = id => DOM[id] = el(id, {checked: false, options: [], dataset: {}, scrollIntoView() {}});
  const ids = ['ai-btn', 'ai-over-bar', 'ai-miss-bar', 'ai-miss-text', 'ai-miss-btn', 'ai-modal', 'ai-on', 'ai-model', 'ai-model-note', 'ai-ask', 'ai-ask-text',
               'ai-status', 'ai-error', 'ai-objects', 'ai-raw', 'ai-boxes', 'ai-cams',
               ...['person', 'animal', 'vehicle', 'carried', 'sports', 'electronics'].flatMap(k => ['ai-obj-' + k, 'ai-alert-' + k, 'ai-conf-' + k, 'ai-pct-' + k]),
               'ai-push', 'ai-small'];
  ids.forEach(box);
  DOM['ai-modal'].classList.add = c => DOM['ai-modal'].classList.toggle(c, true);
  DOM['ai-modal'].classList.remove = c => DOM['ai-modal'].classList.toggle(c, false);
  const page = fs.readFileSync(pageJs, 'utf8');
  const part = page.slice(page.indexOf('const AI_OBJECTS = ['), page.indexOf('/* The follow-boxes: from the newest'));
  const sent = [];
  const state = {enabled: false, model: 'nanodet-320', objects: ['animal', 'person', 'vehicle'], save_raw: true,
    boxes: false, small_motion: true, alerts: [], alert_push: true,
    confidence: {person: 35, animal: 20, vehicle: 35, carried: 50, sports: 50, electronics: 50},
    models: [{id: 'nanodet-320', name: 'NanoDet 320', note: 'Fastest.'}, {id: 'yolox-tiny', name: 'YOLOX-Tiny', note: 'Slowest.'}],
    download: {state: '', done: 0, total: 0}, cameras: [], problem: null, overloaded: false, files_waiting: 0};
  let here = false;
  const reply = (status, d) => ({ok: status === 200, status, json: async () => JSON.parse(JSON.stringify(d))});
  const wasFetch = globalThis.fetch;
  globalThis.fetch = async (url, o) => {
    if (!o) return reply(200, state);
    const body = JSON.parse(o.body); sent.push(body);
    if (body.enabled && !here && !body.download) return reply(409, {need_download: true, mb: 23});
    if (body.download) state.download = {state: 'downloading', model: body.model, done: 5, total: 10};
    else Object.assign(state, body);
    return reply(200, state);
  };
  const g = src => vm.runInThisContext(src);
  g('(function(){ const BASE = "", esc = String, cameras = [], displayName = c => c.name;\n' + part
    + '\nglobalThis.__ai = {openAi, closeAi, aiSwitch, aiAnswer, aiObjects, aiAgain, aiAlerts, aiConf, aiModel, ask: () => _aiAsk}; })()');
  const A = globalThis.__ai, settle = async () => { for (let i = 0; i < 6; i++) await flush(); };
  A.openAi(); await settle();
  DOM['ai-on'].checked = true; A.aiSwitch(); await settle();
  check('LB1 C48 turning the AI on asks first, with the size', DOM['ai-ask'].style.display === 'block'
        && DOM['ai-ask-text'].textContent.includes('23 MB') && !state.enabled, DOM['ai-ask-text'].textContent);
  A.aiAnswer(false); await settle();
  check('LB1 ... Cancel turns the switch off again and downloads nothing',
        DOM['ai-on'].checked === false && DOM['ai-ask'].style.display === 'none' && !sent.some(b => b.download));
  DOM['ai-on'].checked = true; A.aiSwitch(); await settle();
  A.aiAnswer(true); await settle();
  check('LB1 ... Download starts it and shows how far it is', sent.at(-1).download === true && sent.at(-1).model === 'nanodet-320'
        && DOM['ai-status'].textContent === 'Downloading… 50%' && DOM['ai-on'].disabled, DOM['ai-status'].textContent);
  here = true; Object.assign(state, {enabled: true, download: {state: '', done: 0, total: 0}});
  A.closeAi(); A.openAi(); await settle();
  DOM['ai-on'].checked = false; A.aiSwitch(); await settle();
  DOM['ai-on'].checked = true; A.aiSwitch(); await settle();
  check('LB2 off and on again asks nothing', A.ask() === null && state.enabled && DOM['ai-ask'].style.display === 'none');
  state.overloaded = true; A.openAi(); await settle();
  check('LB3 the overload notice shows only while it lasts', DOM['ai-over-bar'].style.display === 'block'
        && DOM['ai-status'].textContent.includes('overloaded'));
  state.overloaded = false; A.openAi(); await settle();
  check('LB3 ... and goes away', DOM['ai-over-bar'].style.display === 'none');
  Object.assign(state, {missing: true, missing_mb: 23}); A.openAi(); await settle();
  check('LB5 5.0.0-rc9 missing AI files: a notice with the size, and no download by itself',
        DOM['ai-miss-bar'].style.display === 'block' && DOM['ai-miss-text'].textContent.includes('23 MB')
        && DOM['ai-status'].textContent.includes('missing') && !sent.slice(-1)[0].download);
  A.aiAgain(); await settle();
  check('LB5 ... its button starts the download', sent.at(-1).download === true && sent.at(-1).model === 'nanodet-320');
  Object.assign(state, {missing: false, download: {state: '', done: 0, total: 0}}); A.openAi(); await settle();
  check('LB5 ... and the notice goes away', DOM['ai-miss-bar'].style.display === 'none');
  // 5.0.0-rc9 (C50): alerts and confidence
  check('LB6 C50 each type shows its confidence, and no alert at first', DOM['ai-pct-person'].textContent === '35%'
        && DOM['ai-conf-animal'].value === 20 && !DOM['ai-alert-person'].checked && DOM['ai-alert-sports'].disabled);
  DOM['ai-alert-person'].checked = true; A.aiAlerts(); await settle();
  check('LB6 ... its Alert box is stored', JSON.stringify(sent.at(-1)) === '{"alerts":["person"]}' && DOM['ai-alert-person'].checked);
  DOM['ai-conf-person'].value = '47'; A.aiConf(DOM['ai-conf-person'], false);
  A.openAi(); await settle();
  check('LB6 ... a slider keeps its place while it is dragged', DOM['ai-pct-person'].textContent === '47%'
        && DOM['ai-conf-person'].value === '47' && !('confidence' in sent.at(-1)));
  A.aiConf(DOM['ai-conf-person'], true); await settle();
  check('LB6 ... and is stored when let go', JSON.stringify(sent.at(-1)) === '{"confidence":{"person":47}}');
  // 5.0.0-rc18: another model shows its own confidences, and the menu follows what is offered
  state.models.splice(1, 1, {id: 'nanodet-trained-custom', name: 'NanoDet-trained-custom', note: ''});
  state.confidence = {...state.confidence, person: 50}; A.openAi(); await settle();
  check('LB7 the menu follows the models, also when their number stays', DOM['ai-model'].innerHTML.includes('trained-custom')
        && !DOM['ai-model'].innerHTML.includes('YOLOX'));
  check('LB7 ... and the sliders show the positions of the model in use', DOM['ai-pct-person'].textContent === '50%'
        && DOM['ai-conf-person'].value === 50 && !DOM['ai-conf-person'].disabled);
  here = false; globalThis.fetch = (f => async (u, o) => o && JSON.parse(o.body).model && !JSON.parse(o.body).download
    ? reply(409, {need_download: true, mb: 6}) : f(u, o))(globalThis.fetch);
  DOM['ai-model'].value = 'nanodet-trained-custom'; A.aiModel(); await settle();
  check('LB7 ... they rest while another model is asked for', A.ask() !== null && DOM['ai-conf-person'].disabled);
  A.aiAnswer(false); await settle();
  check('LB7 ... and work again after Cancel', !DOM['ai-conf-person'].disabled);
  Object.assign(state, {missing: true, own_missing: true, missing_mb: 0}); A.openAi(); await settle();
  check('LB7 an own model without its files: no download button', DOM['ai-miss-btn'].style.display === 'none'
        && DOM['ai-miss-text'].textContent.includes('ai-models'));
  Object.assign(state, {missing: false, own_missing: false}); A.openAi(); await settle();
  const n = sent.length;
  ['person', 'animal', 'vehicle', 'carried', 'sports', 'electronics'].forEach(k => { DOM['ai-obj-' + k].checked = false; });
  A.aiObjects(DOM['ai-obj-person']); await settle();
  check('LB4 the last object cannot be turned off', DOM['ai-obj-person'].checked && sent.length === n
        && DOM['ai-error'].textContent.startsWith('Choose at least one'));
  A.closeAi();
  globalThis.fetch = wasFetch;
}

// ── 5.0.0-rc10 (C51): the player's boxes ─────────────────────────────────────
{
  const from = page.indexOf('/* ── The player ('), to = page.indexOf('/* ── Storage browser');
  const ctx = vm.createContext({AI_KIND_NAME: {}, esc: s => String(s), document: {addEventListener() {}, getElementById: () => null}});
  vm.runInContext(page.slice(from, to), ctx);
  const car = {kind: 'vehicle', finds: [[2, .6, .1, .1, .2, .2, 0], [3, .8, .3, .1, .4, .2, 1], [9, .7, .5, .1, .6, .2, 1]]};
  check('PL1 a box moves evenly between two checks', from > 0 && Math.abs(ctx.plAt(car.finds, 2.5)[1] - .2) < 1e-9);
  check('PL1 ... shows nothing before the first, long after the last, or in a long gap',
        [1.9, 4, 9.9].every(t => ctx.plAt(car.finds, t) === null) && ctx.plAt(car.finds, 9.3)[0] === .7);
  check('PL2 the bar marks when something counted', JSON.stringify(ctx.plMarks([car])) === '[[3,3],[9,9]]'
        && JSON.stringify(ctx.plMarks([{finds: [[1, 1, 0, 0, 1, 1, 0]]}])) === '[]');
  check('PL3 what stood still gets no box, what moves does', ctx.plSvg([car], 2.4, 100, 100) === ''
        && ctx.plSvg([car], 3.2, 100, 100).includes('>Vehicle 80%') && !page.includes('pl-still'));
}

// ── 5.0.0 (C52): Ignore ───────────────────────────────────────────────────────
{
  const from = page.indexOf('/* ── The player ('), to = page.indexOf('/* ── Storage browser');
  const doms = {}, sent = [], opened = [];
  let answer = null, ok = true;
  const node = id => doms[id] ??= el(id, {querySelector: () => null, setAttribute() {}, focus() {}, load() {},
    scrollIntoView() {}, getBoundingClientRect: () => ({left: 0, top: 0, width: 1000, height: 500})});
  const ctx = vm.createContext({AI_KIND_NAME: {}, BASE: '', esc: String, URLSearchParams, setTimeout() {}, clearTimeout() {},
    cameras: [{id: 'c1', name: 'Porch'}], displayName: c => c.name, openCamSettings: id => opened.push(id),
    fetch: async (u, o) => { sent.push([o.method, u, o.body && JSON.parse(o.body)]); return {ok, json: async () => answer}; },
    document: {addEventListener() {}, getElementById: node, createElement: () => ({})}});
  vm.runInContext(page.slice(from, to), ctx);
  const run = code => vm.runInContext(code, ctx);
  const flag = [0, .1, .1, .5], ign = {camera: 'c1', share: .4, items: []};
  const objs = [{kind: 'person', finds: [[1, .5, ...flag, 1], [2, .5, 0, .12, .1, .5, 1]]},
                {kind: 'person', finds: [[1, .9, .5, .2, .6, .8, 1]]}, {kind: 'vehicle', finds: [[1, .9, ...flag, 1]]}];
  const over = ctx.ignOver([0, 0, .2, .2], [.1, 0, .3, .2]);
  check('IG1 the shared part of two boxes, as the server counts it', Math.abs(over - 1 / 3) < 1e-9 && ctx.ignOver(flag, [.5, .5, 1, 1]) === 0);
  const left = ctx.ignSift(objs, {...ign, items: [{id: 'a', kind: 'person', box: flag}]});
  check('IG2 older recordings: only that type in that spot loses its box, and the file\'s own data stays',
        left[0].finds.every(f => f[6] === 0) && left[1].finds[0][6] === 1 && left[2].finds[0][6] === 1 && objs[0].finds[0][6] === 1);
  const at = (x, y) => ctx.plBoxAt([objs[0], objs[1]], 1, x, y, 1000, 500);
  check('IG3 a click finds the box under it, a small one also just beside it, and nothing elsewhere',
        at(50, 100).box[0] === 0 && at(550, 300).box[0] === .5 && at(300, 300) === null
        && ctx.plBoxAt([{kind: 'animal', finds: [[1, .9, .5, .5, .51, .52, 1]]}], 1, 490, 262, 1000, 500).kind === 'animal');
  run('_pl = {objs: null, raw: null, path: "Porch/Porch-20261231-101500-person.mp4", list: [], at: -1, bad: false}');
  ctx.o = objs; ctx.i = ign;
  run('_pl.raw = o; _plIgnored(_pl, i)');
  const v = node('pl-video');
  let played = 0, paused = 0;
  Object.assign(v, {currentTime: 1, paused: false, play() { played++; }, pause() { paused++; this.paused = true; }});
  run('plTap({clientX: 550, clientY: 300})');
  check('IG4 a click on a box while it plays pauses and asks, with the warning',
        paused === 1 && doms['pl-ask'].style.display === '' && doms['pl-ctl'].style.display === 'none'
        && doms['pl-ask-title'].textContent === 'Ignore this person here?' && doms['pl-ask-text'].textContent.includes('on Porch')
        && doms['pl-ask-care'].textContent.includes('a real person') && !sent.length);
  run('plIgnoreNo()');
  check('IG4 ... Cancel sends nothing', !sent.length && doms['pl-ask'].style.display === 'none');
  run('plTap({clientX: 550, clientY: 300})');
  ok = false; answer = {error: 'no room'};
  await ctx.plIgnore();
  check('IG5 a refusal is shown and nothing is taken as ignored', doms['pl-ask-error'].textContent === 'Not saved: no room'
        && doms['pl-ask'].style.display === '' && run('_pl.objs[1].finds[0][6]') === 1);
  ok = true; answer = {...ign, added: 'x1', items: [{id: 'x1', kind: 'person', box: [.5, .2, .6, .8]}]};
  await ctx.plIgnore();
  const post = sent.at(-1);
  check('IG6 Ignore sends the type, the box and the recording; its box goes at once',
        post[0] === 'POST' && post[2].kind === 'person' && post[2].box[0] === .5 && post[2].path.startsWith('Porch/')
        && run('_pl.objs[1].finds[0][6]') === 0 && doms['pl-hint'].innerHTML.includes('Person ignored here.'));
  answer = ign;
  await ctx.plIgnoreUndo();
  check('IG7 Undo removes it and the box is back', sent.at(-1)[0] === 'DELETE' && sent.at(-1)[1].includes('id=x1')
        && run('_pl.objs[1].finds[0][6]') === 1);
  run('_pl.ign = {camera: null, share: .4, items: []}; plTap({clientX: 550, clientY: 300}); _plState()');
  check('IG8 a recording of a camera that is gone: a click only plays or pauses',
        played === 1 && doms['pl-ask'].style.display === 'none' && doms['pl-hint'].innerHTML === '');
}

// ── 5.0.0-rc19 (C52): Ignore in the live view ────────────────────────────────
{
  const from = page.indexOf('/* The follow-boxes:'), to = page.indexOf('/* ── Storage browser');
  const doms = {}, sent = [], opened = [], toasts = [], timers = [];
  let answer = {}, polled = {}, ok = true;
  const node = id => doms[id] ??= el(id, {tagName: id === 'la-still' ? 'CANVAS' : 'DIV', querySelector: () => null,
    setAttribute() {}, focus() {}, getContext: () => ({drawImage() {}})});
  const ctx = vm.createContext({AI_KIND_NAME: {}, AI_IDLE_MS: 1000, AI_POLL_MS: 250, BASE: '', esc: String, URLSearchParams,
    _aiTimer: 0, _aiStateTimer: 0, aiLoad() {}, _ze: null, _zoneShow: null, _focusCamId: 'c1', _ai: {enabled: true, boxes: true},
    setTimeout(f) { timers.push(f); }, clearTimeout() {}, showToast: m => toasts.push(m), window: {addEventListener() {}},
    _zoneRect: () => ({left: 100, top: 50, width: 1000, height: 500}), _zoneMedia: () => ({el: {}, w: 960, h: 480}),
    cameras: [{id: 'c1', name: 'Porch'}], displayName: c => c.name, openCamSettings: id => opened.push(id),
    fetch: async (u, o) => {
      if (!o) return {ok: true, json: async () => polled};
      sent.push([o.method, u, o.body && JSON.parse(o.body)]); return {ok, json: async () => answer}; },
    document: {hidden: false, addEventListener() {}, getElementById: node,
      createElement: () => ({getContext: () => ({drawImage() {}}), toDataURL: () => 'data:image/jpeg;base64,AA=='})}});
  vm.runInContext(page.slice(from, to), ctx);
  const run = code => vm.runInContext(code, ctx);
  ctx.closeFocus = () => { run('laStop()'); run('_focusCamId = null'); };
  const at = (x, y, on = true) => ({clientX: x, clientY: y, target: {closest: () => on ? {} : null}});
  const shown = id => doms[id] && doms[id].style.display !== 'none';
  const box = {id: 1, kind: 'person', score: .6, box: [0, .1, .1, .6], active: true};
  polled = {fps: 7, ignore: true, boxes: [box, {...box, id: 2, box: [.5, .1, .6, .6], active: false}]};
  await ctx._aiPoll();
  check('IL1 a live box shows the hint', shown('la-hint') && !shown('la-ask') && doms['ai-svg'].innerHTML.includes('Person') === false
        && doms['ai-svg'].innerHTML.includes('person 60%'));
  ctx.laTap(at(900, 400)); ctx.laTap(at(650, 200)); ctx.laTap(at(120, 200, false));
  check('IL1 ... a click beside it, on one that is not drawn, or on a button does nothing', !shown('la-ask'));
  ctx.laDown(at(120, 200));
  polled = {fps: 7, ignore: true, boxes: []};
  await ctx._aiPoll();
  ctx.laTap(at(120, 200));
  check('IL2 a box that goes between finger down and up still counts', shown('la-ask') && shown('la-still') && !sent.length
        && doms['la-ask-title'].textContent === 'Ignore this person here?' && doms['la-ask-care'].textContent.includes('a real person')
        && doms['la-ask-text'].textContent.includes('on Porch'));
  polled = {fps: 7, ignore: true, boxes: [{...box, box: [.7, .1, .8, .6]}]};
  await ctx._aiPoll();
  check('IL3 that moment stays while the panel is open', shown('la-ask') && doms['ai-svg'].innerHTML.includes('la-sel')
        && !doms['ai-svg'].innerHTML.includes('700'));
  ctx.laNo();
  check('IL4 Cancel sends nothing and the live boxes come back', !sent.length && !shown('la-ask') && !shown('la-still')
        && (await ctx._aiPoll(), doms['ai-svg'].innerHTML.includes('person 60%')));
  ctx.laTap(at(850, 200));
  ok = false; answer = {error: 'no room'};
  await ctx.laIgnore();
  check('IL5 a refusal is shown in the panel', shown('la-ask') && doms['la-ask-error'].textContent === 'Not saved: no room');
  ok = true; answer = {camera: 'c1', share: .4, items: [], added: 'x1'};
  await ctx.laIgnore();
  const post = sent.at(-1);
  check('IL6 Ignore sends the camera, the type, the box and a small picture', post[0] === 'POST' && post[2].camera === 'c1'
        && post[2].kind === 'person' && post[2].box[0] === .7 && post[2].pic.startsWith('data:image/jpeg') && !('path' in post[2])
        && shown('la-told') && !shown('la-ask') && doms['la-told-text'].textContent === 'Person ignored here.');
  await ctx.laUndo();
  check('IL7 Undo removes it', sent.at(-1)[0] === 'DELETE' && sent.at(-1)[1].includes('id=x1') && !shown('la-told'));
  ctx.laTap(at(850, 200));
  run('_focusCamId = "c2"');
  const before = polled;
  polled = {fps: 7, ignore: true, boxes: []};
  await ctx._aiPoll();
  check('IL8 another camera: the panel goes', !shown('la-ask') && !shown('la-hint'));
  run('_focusCamId = "c1"');
  polled = {...before, ignore: false};
  await ctx._aiPoll();
  ctx.laTap(at(850, 200));
  check('IL9 a camera that turns: no panel, and it says why', !shown('la-ask') && toasts.length === 1 && toasts[0].includes('turns'));
  polled = {...polled, ignore: true};
  await ctx._aiPoll();
  ctx.laTap(at(850, 200)); await ctx.laIgnore(); ctx.laList();
  check('IL10 See the list closes Enhanced View and opens the camera settings', opened[0] === 'c1' && !shown('la-told'));
  const f = page.indexOf('function ignFrom('), c2 = vm.createContext({Date});
  vm.runInContext(page.slice(f, page.indexOf('\n}', f) + 2), c2);
  check('IL11 the list says it came from the live view, and when', c2.ignFrom('', new Date(2027, 0, 2, 10, 5) / 1000) === 'From the live view, 10:05 AM, 1/2'
        && c2.ignFrom('Porch-20261231-101500', 5) === 'From the 10:15 AM recording, 12/31' && c2.ignFrom('', 0) === '');
}

// ── 5.0.0-rc11: an alert's link when AnyCam was not open yet ─────────────────
{
  // the real order: the link is read while the script still runs, the player's part comes later
  const from = page.indexOf('function _alertLink()'), mid = page.indexOf('/* The follow-boxes:');
  const p0 = page.indexOf('/* ── The player ('), p1 = page.indexOf('/* ── Storage browser');
  const later = [], fetched = [], loc = {origin: 'http://ha', pathname: '/app/x/recording/cam_20261230-092000'};
  const top = {location: loc, history: {state: null, replaceState(a, b, to) { loc.pathname = to; }}, addEventListener() {}};
  const ctx = vm.createContext({AI_KIND_NAME: {}, BASE: '', esc: String, setTimeout: fn => later.push(fn), clearTimeout() {},
    fetch: u => { fetched.push(u); return new Promise(() => {}); },
    document: {addEventListener() {}, getElementById: id => el(id, {querySelector: () => null, setAttribute() {}, focus() {}, pause() {}, load() {}})}});
  ctx.window = {top, location: {origin: 'http://ha'}, addEventListener() {}};
  let err = null;
  try { vm.runInContext(page.slice(from, mid) + '\n' + page.slice(p0, p1), ctx); later.splice(0).forEach(f => f()); }
  catch (e) { err = e; }
  await flush();
  check('PL4 Watch recording with AnyCam not open yet: it looks for the recording', from > 0 && !err && loc.pathname === '/app/x'
        && fetched.some(u => u.includes('/api/storage/find?rec=cam_20261230-092000')), String(err || JSON.stringify(fetched)));
}

// ── 5.0.0-rc13: AnyCam was updated while the page was open ───────────────────
{
  const from = page.indexOf('function noticeUpdate('), code = page.slice(from, page.indexOf('\n}', from) + 2);
  const run = (version, open, kept = {}) => {
    const bar = {style: {display: 'none'}}, shut = {style: {display: 'none'}}, out = {loads: 0, bar};
    const ctx = vm.createContext({PAGE_VERSION: '1', location: {reload() { out.loads++; }},
      sessionStorage: {getItem: k => kept[k] ?? null, setItem(k, v) { kept[k] = v; }},
      document: {getElementById: id => id === 'update-bar' ? bar : id === open ? {style: {display: 'flex'}} : shut,
                 querySelector: () => open === 'window' ? {} : null}});
    vm.runInContext(code, ctx);
    ctx.noticeUpdate(version);
    return out;
  };
  const same = run('1'), old = run(undefined), after = run('2');
  check('PU1 the page loads again after an update, and only then', from > 0 && !same.loads && !old.loads && after.loads === 1);
  check('PU2 ... not while a recording, a live view or a window is open: there is a button',
        ['pl-overlay', 'focus-overlay', 'window'].every(w => { const r = run('2', w); return !r.loads && r.bar.style.display === ''; }));
  const kept = {};
  run('2', '', kept);
  const again = run('2', '', kept);
  check('PU3 ... and never in a circle', !again.loads && again.bar.style.display === '' && run('3', '', kept).loads === 1);
}

console.log(`\n${pass}/${pass + fail} passed`);
process.exit(fail ? 1 : 0);
