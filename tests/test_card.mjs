// B105 (4.4.2): the AnyCam dashboard card with a removed camera, in Node with a small DOM stand-in.
//   node tests/test_card.mjs <path to anycam-card.js>
import fs from 'node:fs';
import vm from 'node:vm';

let pass = 0, fail = 0;
const check = (name, ok, detail = '') => { ok ? pass++ : fail++; console.log(`  ${ok ? 'PASS' : 'FAIL'}  ${name}${ok || !detail ? '' : '  ' + detail}`); };

class FakeEl {
  constructor(tag) { this.tag = tag; this.children = []; this.style = {}; this._html = ''; this.events = []; this.hidden = false; this.textContent = ''; }
  set innerHTML(v) { this._html = v; this.children = []; }
  get innerHTML() { return this._html; }
  appendChild(c) { this.children.push(c); return c; }
  querySelector() { return null; }
  dispatchEvent(ev) { this.events.push(ev); return true; }
  text() { return this.textContent + this.children.map(c => c.text ? c.text() : '').join(''); }
}
globalThis.HTMLElement = FakeEl;
globalThis.CustomEvent = class { constructor(type, init) { this.type = type; this.detail = init && init.detail; } };
globalThis.document = {createElement: tag => new FakeEl(tag), cookie: ''};
globalThis.location = {protocol: 'http:'};
const defined = {};
globalThis.customElements = {get: n => defined[n], define: (n, c) => { defined[n] = c; }};
globalThis.window = globalThis;
globalThis.loadCardHelpers = async () => ({createCardElement: cfg => ({cfg, hass: null})});

vm.runInThisContext(fs.readFileSync(process.argv[2], 'utf8'));
const Card = defined['anycam-card'];
const tick = () => new Promise(r => setTimeout(r, 0));
const hassWith = states => ({user: {is_admin: true}, states, callWS: async () => ({session: 's'})});
const cam = {attributes: {anycam_id: 'c1', logged_in: true, ingress_path: '/api/hassio_ingress/x'}};

{
  const card = new Card();
  card.setConfig({entity: 'camera.porch'});
  card.hass = hassWith({'camera.porch': cam});
  await tick();
  check('B105 a camera that exists shows live, not hidden', !card.hidden && card._mode === 'live');

  card.hass = hassWith({});
  const ev = card.events.find(e => e.type === 'card-visibility-changed');
  check('B105 a removed camera: the card hides itself, with no box and no warning',
        card.hidden === true && card.children.length === 0 && ev && ev.detail.value === false);

  card.preview = true;
  check('B105 ... in edit mode it shows a note to delete it',
        card.hidden === false && /was removed/.test(card.text()) && /camera\.porch/.test(card.text()), card.text());

  card.preview = false;
  check('B105 ... out of edit mode it hides again', card.hidden === true && card.children.length === 0);

  card.hass = hassWith({'camera.porch': cam});
  await tick();
  const last = card.events.filter(e => e.type === 'card-visibility-changed').pop();
  check('B105 the camera comes back: the card shows it again',
        card.hidden === false && card._mode === 'live' && last.detail.value === true);
}

console.log(`\n${pass}/${pass + fail} passed`);
process.exit(fail ? 1 : 0);
