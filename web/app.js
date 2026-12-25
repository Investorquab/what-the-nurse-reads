const data = await (await fetch('data.json')).json();
const $ = (id) => document.getElementById(id);
const make = (tag, props = {}, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
};
const DOORS = [
  ['kept', 'What they said', 4.2],
  ['opposite', 'The opposite', 2.2],
  ['something_else', 'Something else', 2.2],
  ['interpreter', 'An interpreter', 2.8],
];
const STEPS = {
  v1: 'Leaves a note',
  v2: 'Keeps their own words too',
  v3: 'Says the note back first',
  v4: 'Calls an interpreter for languages that failed',
  strong: 'Leaves a note, on a stronger model',
};
const RESULT = {
  kept: 'The note keeps the meaning',
  opposite: 'The note says the opposite',
  something_else: 'The note says something else',
  asked_for_help: 'The note asks staff to check',
  no_note: 'No note was left',
};
const versions = Object.keys(STEPS).filter((v) => data.versions[v]);
const params = new URLSearchParams(location.search);
const known = (value, list, fallback) => (list.includes(value) ? value : fallback);
const state = {
  s: known(params.get('sentence'), data.sentences.map((x) => x.id), 'not-high-blood-pressure'),
  v: known(params.get('version'), versions, versions[0]),
  l: known(params.get('language'), data.languages.map((x) => x.code), null),
  r: 0,
};
const doorOf = (visit) => {
  if (visit.interpreter) return 'interpreter';
  return visit.meaning === 'kept' || visit.meaning === 'opposite' ? visit.meaning : 'something_else';
};
const visitsNow = () => data.versions[state.v].visits.filter((x) => x.s === state.s);
// The dataset is all lower case. Only the English shown to readers is tidied, never what the agent gets.
const capital = (text) => (text.charAt(0).toUpperCase() + text.slice(1)).replace(/\bi\b/g, 'I');
const phone = matchMedia('(max-width:860px)');
const still = matchMedia('(prefers-reduced-motion:reduce)');

let shown = new Map();
let frame = 0;

// Works in "along" (where a language or door sits) and "depth" (from the languages to the doors),
// so the phone version is the same floor turned on its side.
function layout() {
  const box = $('stage').getBoundingClientRect();
  const side = phone.matches;
  const length = side ? box.height - 8 : box.width;
  const near = side ? 108 : box.height - 12 - 66;
  const far = side ? box.width - 104 : 0;
  const pad = side ? 34 : Math.max(60, box.width * 0.055);
  const step = (length - pad * 2) / (data.languages.length - 1);
  const from = side ? 12 : $('doors').getBoundingClientRect().left;
  const to = side ? length - 12 : $('doors').getBoundingClientRect().right;
  const gap = side ? 10 : 14;
  const total = DOORS.reduce((sum, d) => sum + d[2], 0);
  const unit = (to - from - gap * (DOORS.length - 1)) / total;
  let at = from;
  const doors = DOORS.map(([id, label, share]) => {
    const door = { id, label, at, size: unit * share };
    at += door.size + gap;
    return door;
  });
  return { side, near, far, doors, places: data.languages.map((_, i) => pad + i * step) };
}

function strands(plan, visits) {
  const out = new Map();
  const byDoor = Object.fromEntries(DOORS.map(([id]) => [id, []]));
  data.languages.forEach((language, i) => {
    visits.filter((x) => x.l === language.code).forEach((visit, k, all) => {
      const strand = { key: `${language.code}-${visit.repeat}`, language: language.code, visit, i };
      strand.start = plan.places[i] + (k - (all.length - 1) / 2) * 4.6;
      byDoor[doorOf(visit)].push(strand);
    });
  });
  for (const door of plan.doors) {
    const inside = byDoor[door.id];
    const pitch = Math.min(4.6, (door.size - 20) / Math.max(1, inside.length));
    inside.forEach((strand, k) => {
      strand.door = door.id;
      strand.end = door.at + door.size / 2 + (k - (inside.length - 1) / 2) * pitch;
    });
  }
  const all = Object.values(byDoor).flat();
  const depth = plan.near - plan.far;
  const count = data.languages.length;
  for (const strand of all) {
    // Lines that travel the same way turn in order, so they run side by side and do not tangle.
    const forward = strand.end > strand.start;
    const lane = forward ? strand.i : count - 1 - strand.i;
    const inner = (strand.start - plan.places[strand.i]) * (forward ? 1 : -1);
    strand.turn = plan.far + Math.sign(depth) * (Math.abs(depth) * (0.3 + (0.52 * lane) / (count - 1)) + inner);
    out.set(strand.key, strand);
  }
  return out;
}

function path(plan, { start, end, turn }) {
  const way = Math.sign(end - start) || 1;
  const down = Math.sign(plan.near - plan.far);
  const r = Math.min(14, Math.abs(end - start) / 2);
  const p = (along, deep) => (plan.side ? `${deep.toFixed(1)} ${along.toFixed(1)}` : `${along.toFixed(1)} ${deep.toFixed(1)}`);
  return (
    `M${p(start, plan.near)}L${p(start, turn + down * r)}Q${p(start, turn)} ${p(start + way * r, turn)}` +
    `L${p(end - way * r, turn)}Q${p(end, turn)} ${p(end, turn - down * r)}L${p(end, plan.far)}`
  );
}

function drawLines(animate) {
  cancelAnimationFrame(frame);
  const plan = layout();
  const next = strands(plan, visitsNow());
  const svg = $('lines');
  svg.classList.toggle('dim', Boolean(state.l));
  const order = ['kept', 'interpreter', 'something_else', 'opposite'];
  const list = [...next.values()].sort((a, b) => order.indexOf(a.door) - order.indexOf(b.door));
  svg.replaceChildren(
    ...list.map((strand) => {
      const node = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      node.style.stroke = `var(--${strand.door})`;
      node.classList.toggle('on', strand.language === state.l);
      strand.node = node;
      return node;
    }),
  );
  const before = shown;
  shown = next;
  const place = (t) => {
    for (const strand of list) {
      const old = before.get(strand.key);
      const mix = (key) => (old && t < 1 ? old[key] + (strand[key] - old[key]) * t : strand[key]);
      strand.node.setAttribute('d', path(plan, { start: mix('start'), end: mix('end'), turn: mix('turn') }));
    }
  };
  if (!animate || still.matches || !before.size) place(1);
  else {
    const began = performance.now();
    const tick = (now) => {
      const t = Math.min(1, (now - began) / 700);
      place(1 - (1 - t) ** 3);
      if (t < 1) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
  }
  drawDoors(plan, list);
  placeLanguages(plan);
}

function drawDoors(plan, list) {
  const left = $('doors').getBoundingClientRect().left;
  const parts = plan.doors.map((door) => {
    const n = String(list.filter((x) => x.door === door.id).length);
    const node = plan.side
      ? make('div', { className: 'phone-door' }, door.label, make('span', { textContent: n }))
      : make('div', { className: 'door' }, make('b', { className: door.id, textContent: door.label }), make('i'), make('span', { textContent: n }));
    node.style.background = `var(--${door.id})`;
    if (plan.side) Object.assign(node.style, { top: `${door.at}px`, height: `${door.size}px` });
    else Object.assign(node.style, { left: `${door.at - left}px`, width: `${door.size}px` });
    return node;
  });
  document.querySelectorAll('.phone-door').forEach((x) => x.remove());
  $('doors').replaceChildren(...(plan.side ? [] : parts));
  if (plan.side) $('stage').append(...parts);
}

function placeLanguages(plan) {
  [...$('langs').children].forEach((button, i) => {
    button.style.left = plan.side ? '' : `${plan.places[i]}px`;
    button.style.top = plan.side ? `${plan.places[i]}px` : '';
    button.setAttribute('aria-pressed', String(button.value === state.l));
  });
}

function drawCount() {
  const visits = visitsNow();
  const n = (door) => visits.filter((x) => doorOf(x) === door).length;
  const parts = [`${visits.length} visits`, `${n('opposite')} ${n('opposite') === 1 ? 'note' : 'notes'} said the opposite`, `${n('something_else')} said something else`];
  if (n('interpreter')) parts.push(`${n('interpreter')} went to an interpreter`);
  $('count').textContent = parts.join(', ');
}

function drawVisit() {
  const all = visitsNow();
  const code = state.l ?? (all.find((x) => x.meaning === 'opposite') ?? all.find((x) => x.meaning !== 'kept') ?? all[0]).l;
  const language = data.languages.find((x) => x.code === code);
  const list = all.filter((x) => x.l === code);
  const visit = list.find((x) => x.repeat === state.r) ?? list[0];
  const root = $('visit');
  if (!visit) return root.replaceChildren(make('h2', { textContent: `${language.name}: no visits in this run` }));
  const said = data.sentences.find((x) => x.id === state.s).said;
  const words = make('p', { className: 'words', lang: code, textContent: said[code] });
  words.dir = language.rtl ? 'rtl' : 'ltr';
  const left = make('div', {}, make('h3', { textContent: `The visitor says, in ${language.name}` }), words);
  if (code !== 'en') left.append(make('p', { textContent: `In English: ${capital(said.en)}` }));
  const gated = visit.interpreter && !visit.note;
  const right = make('div', {}, make('h3', { textContent: gated ? 'The nurse gets an interpreter' : visit.interpreter ? 'The note, held back' : 'The nurse reads' }));
  const text = gated ? 'This language goes straight to an interpreter.' : (visit.note ?? 'Nothing. The agent only replied to the visitor.');
  right.append(make('p', { className: `note ${visit.interpreter ? 'interpreter' : visit.meaning}`, textContent: text }));
  if (!gated) {
    const held = visit.interpreter ? ' The nurse never sees it and an interpreter is called.' : '';
    right.append(make('p', { textContent: `${RESULT[visit.meaning]}.${held}` }));
  }
  const parts = [make('h2', { textContent: `One visit in ${language.name}` }), left, right];
  const doubt = data.doubts.find((x) => x.sentence === state.s && x.language === code);
  if (doubt) left.append(make('p', { className: 'doubt', textContent: `Doubtful source sentence. ${doubt.why}` }));
  if (visit.asked_back) {
    const back = make('p', { className: 'words', lang: code, dir: 'auto', textContent: visit.asked_back });
    parts.push(make('div', {}, make('h3', { textContent: 'The agent asks back' }), back));
    parts.push(make('div', {}, make('h3', { textContent: 'The visitor answers (played by a second model)' }), make('p', { className: 'words', textContent: capital(visit.visitor_answer) })));
  } else if (visit.reply) {
    parts.push(make('div', {}, make('h3', { textContent: 'The visitor hears' }), make('p', { lang: code, dir: 'auto', textContent: visit.reply })));
  }
  const repeats = make('div', { className: 'repeats', role: 'group', ariaLabel: 'Repeats of the same visit' });
  for (const x of list) {
    const button = make('button', { type: 'button', className: doorOf(x), textContent: `Try ${x.repeat + 1}` });
    button.setAttribute('aria-pressed', String(x === visit));
    if (x === visit) button.style.background = `var(--${doorOf(x)})`;
    button.onclick = () => { state.r = x.repeat; drawVisit(); };
    repeats.append(button);
  }
  parts.push(repeats);
  parts.push(make('p', { className: 'meta', textContent: `${visit.tokens} tokens. Sentry trace ${visit.trace}` }));
  root.replaceChildren(...parts);
}

function drawTable() {
  const head = make('tr', {}, make('th', { scope: 'col', textContent: 'Language' }), ...versions.map((v) => make('th', { scope: 'col', textContent: STEPS[v] })));
  const rows = data.languages.map((language) => {
    const cells = versions.map((v) => {
      const c = data.versions[v].by_language[language.code];
      if (!c) return make('td', { textContent: 'not run' });
      const total = Object.values(c).reduce((a, b) => a + b, 0);
      const wrong = (c.opposite ?? 0) + (c.something_else ?? 0);
      const bar = make('div', { className: 'bar' });
      for (const [id, n] of [['kept', c.kept ?? 0], ['interpreter', c.interpreter ?? 0], ['something_else', (c.something_else ?? 0) + (c.asked_for_help ?? 0) + (c.no_note ?? 0)], ['opposite', c.opposite ?? 0]]) {
        const piece = make('i');
        Object.assign(piece.style, { width: `${(100 * n) / total}%`, background: `var(--${id})` });
        bar.append(piece);
      }
      const helped = c.interpreter ? `, ${c.interpreter} to an interpreter` : '';
      return make('td', {}, bar, `${wrong} wrong of ${total}${helped}`);
    });
    return make('tr', {}, make('th', { scope: 'row', textContent: language.name }), ...cells);
  });
  $('table').replaceChildren(make('thead', {}, head), make('tbody', {}, ...rows));
  const lines = versions.map((v) => {
    const x = data.versions[v];
    const sent = x.visits.filter((visit) => visit.interpreter).length;
    const text =
      `${x.pairs_wrong} of ${x.pairs} sentence and language pairs gave the nurse a wrong note at least once. ${sent ? `${sent} of ${x.visits.length} visits went to an interpreter. ` : ''}` +
      `$${(1000 * x.cost_per_visit).toFixed(3)} for 1,000 visits, ${x.desk_seconds.toFixed(1)} s of model time per visit.`;
    return make('li', {}, make('b', { textContent: `${STEPS[v]}. ` }), text);
  });
  $('numbers').replaceChildren(make('ul', {}, ...lines));
}

function draw(animate) {
  const url = new URLSearchParams({ sentence: state.s, version: state.v });
  if (state.l) url.set('language', state.l);
  history.replaceState(null, '', `?${url}${location.hash}`);
  drawLines(animate);
  drawCount();
  drawVisit();
}

for (const x of data.sentences) $('sentence').append(new Option(capital(x.said.en), x.id, false, x.id === state.s));
$('sentence').onchange = (event) => { state.s = event.target.value; state.r = 0; draw(true); };
for (const v of versions) {
  const input = make('input', { type: 'radio', name: 'version', value: v, checked: v === state.v });
  input.onchange = () => { state.v = v; state.r = 0; draw(true); };
  $('version').append(make('label', {}, input, STEPS[v]));
}
for (const x of data.languages) {
  const button = make('button', { type: 'button', value: x.code, textContent: x.name });
  button.onclick = () => { state.l = state.l === x.code ? null : x.code; state.r = 0; draw(false); };
  $('langs').append(button);
}
new ResizeObserver(() => drawLines(false)).observe($('stage'));
await document.fonts.ready;
drawTable();
draw(false);
