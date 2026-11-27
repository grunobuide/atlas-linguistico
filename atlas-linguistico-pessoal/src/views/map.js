import { api } from '../api/client.js';
import { escapeHtml, tutorMark } from '../components/LinguisticDatum.js';
import { formHtml } from './topics.js';
import { STATES, dateLink, sessionsFor, why } from './memory.js';
import { ICON, evBadge } from '../components/ui.js';
import { t, tn } from '../i18n/index.js';

/**
 * Mapa de conhecimento (Fase 21): temas de exploração, lições, pontos das lições e competências,
 * ligados pelo que o código já sabe que leva a quê (servidor: atlas/learn/knowledge_map.py). O
 * estado de cada nó vem da memória; nada bloqueia e nada pontua.
 *
 * O desenho é calculado aqui. Cada grupo (um percurso de tema, um livro de curso, os temas soltos,
 * as competências) é uma ilha: os passos de um percurso em fila; as lições de um livro em fila, com
 * os pontos de cada uma embaixo; os temas soltos e as competências em grade. As ilhas de uma língua
 * ficam lado a lado, e as línguas uma embaixo da outra. Arrastar (ou rolar) move o mapa; Ctrl e a
 * roda (ou os botões) aproximam; de longe, só os marcadores. A lista mostra o mesmo e é a vista
 * padrão no celular.
 */

const COLW = 220;
const ROWH = 34;
const LABEL_H = 34;
const GAP_X = 64;
const GAP_Y = 52;
const LANG_GAP = 76;
const PER_ROW = 6; // lições (ou passos) por fila
const GRID_COLS = 4; // temas soltos e competências
const REGION_W = 1320;
const INDENT = 22; // os pontos, embaixo da lição
const K_MIN = 0.2;
const K_MAX = 2.4;
const LABELS_FROM = 0.55; // abaixo disso, só os marcadores
const MODE_KEY = 'atlas.map.view';

const FILL = { nearby: 'f0', presented: 'f1', aided: 'f2', demonstrated: 'f3', retrieved: 'f4' };
const SHAPE = { topic: '', lesson: 'sq', point: 'sq', skill: 'pl' };
const EV_KEYS = ['presented', 'aided', 'demonstrated', 'retrieved'];

const view = {
  el: null,
  nav: null,
  data: null,
  byId: new Map(),
  members: new Map(),
  groupsById: new Map(),
  langs: new Map(),
  out: new Map(),
  inc: new Map(),
  lang: '',
  group: '',
  mode: 'map',
  sel: null,
  q: '',
  k: 1,
  x: 0,
  y: 0,
  layout: null,
  touched: false // o estudante já moveu o mapa: um novo tamanho não o reenquadra
};

const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const fold = (s) => String(s || '').normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();

function stateInfo(state) {
  if (state === 'nearby') return { label: t('Nearby'), desc: t('Close to what you have explored, not built or met yet.') };
  return STATES()[state] || STATES().presented;
}

function kindName(n) {
  if (n.kind === 'skill') return t('skill');
  if (n.kind === 'lesson') return t('lesson');
  if (n.kind === 'point') return `${t('lesson point')} · ${n.kind_label}`;
  return n.topic_id ? t('topic') : t('path step');
}

function groupTitle(g) {
  if (g.kind === 'path') return `${t('Path')}: ${g.title}`;
  if (g.kind === 'course') return g.more ? `${g.title} · ${tn('{n} more lesson in the book', '{n} more lessons in the book', g.more)}` : g.title;
  if (g.kind === 'skills') return t('Skills');
  return t('Other topics');
}

function langName(code) {
  return view.langs.get(code)?.name || code;
}

function storedMode() {
  try {
    const v = localStorage.getItem(MODE_KEY);
    return v === 'map' || v === 'list' ? v : '';
  } catch {
    return '';
  }
}

function saveMode(v) {
  try {
    localStorage.setItem(MODE_KEY, v);
  } catch {
    /* o navegador recusou: a vista vale só agora */
  }
}

// ---------------------------------------------------------------- os dados

function index(data) {
  view.byId = new Map(data.nodes.map((n) => [n.id, n]));
  view.groupsById = new Map(data.groups.map((g) => [g.id, g]));
  view.langs = new Map(data.languages.map((l) => [l.code, l]));
  view.members = new Map(data.groups.map((g) => [g.id, []]));
  for (const n of data.nodes) view.members.get(n.group)?.push(n);
  view.out = new Map();
  view.inc = new Map();
  for (const e of data.edges) {
    if (!view.byId.has(e.from) || !view.byId.has(e.to)) continue;
    if (!view.out.has(e.from)) view.out.set(e.from, []);
    if (!view.inc.has(e.to)) view.inc.set(e.to, []);
    view.out.get(e.from).push(e);
    view.inc.get(e.to).push(e);
  }
}

function visibleGroups() {
  return view.data.groups.filter(
    (g) => (!view.lang || g.lang === view.lang) && (!view.group || g.id === view.group) && view.members.get(g.id)?.length
  );
}

function matches(n) {
  if (!view.q) return true;
  const q = fold(view.q);
  return fold(n.title).includes(q) || fold(n.heading).includes(q) || (n.forms || []).some((f) => fold(f).includes(q));
}

// ---------------------------------------------------------------- o desenho

function layoutGroup(g, nodes) {
  const pos = new Map();
  let w = 0;
  let h = 0;
  const put = (n, x, y) => {
    pos.set(n.id, [x, y + ROWH / 2]);
    w = Math.max(w, x + COLW);
    h = Math.max(h, y + ROWH);
  };
  if (g.kind === 'course') {
    const lessons = nodes.filter((n) => n.kind === 'lesson');
    const under = new Map(lessons.map((l) => [l.id, []]));
    for (const n of nodes) {
      if (n.kind === 'lesson') continue;
      const parent = (view.inc.get(n.id) || []).find((e) => under.has(e.from));
      (parent ? under.get(parent.from) : under.get(lessons[0]?.id))?.push(n);
    }
    let y = 0;
    for (let r = 0; r * PER_ROW < lessons.length; r++) {
      const row = lessons.slice(r * PER_ROW, (r + 1) * PER_ROW);
      let depth = 0;
      row.forEach((l, i) => {
        put(l, i * COLW, y);
        under.get(l.id).forEach((p, j) => put(p, i * COLW + INDENT, y + (j + 1) * ROWH));
        depth = Math.max(depth, under.get(l.id).length);
      });
      y += (depth + 1) * ROWH + 30;
    }
  } else if (g.kind === 'path') {
    nodes.forEach((n, i) => put(n, (i % PER_ROW) * COLW, Math.floor(i / PER_ROW) * ROWH * 2));
  } else {
    nodes.forEach((n, i) => put(n, (i % GRID_COLS) * COLW, Math.floor(i / GRID_COLS) * ROWH));
  }
  return { pos, w, h };
}

function layout() {
  const pos = new Map();
  const labels = [];
  const byLang = new Map();
  for (const g of visibleGroups()) {
    if (!byLang.has(g.lang)) byLang.set(g.lang, []);
    byLang.get(g.lang).push(g);
  }
  let y = 0;
  let W = 0;
  for (const [, groups] of byLang) {
    const blocks = groups.map((g) => ({ g, ...layoutGroup(g, view.members.get(g.id)) }));
    const maxW = Math.max(REGION_W, ...blocks.map((b) => b.w));
    let x = 0;
    let rowH = 0;
    for (const b of blocks) {
      if (x > 0 && x + b.w > maxW) {
        x = 0;
        y += rowH + GAP_Y;
        rowH = 0;
      }
      labels.push({ x, y, g: b.g });
      for (const [id, [nx, ny]] of b.pos) pos.set(id, [x + nx, y + LABEL_H + ny]);
      W = Math.max(W, x + b.w);
      x += b.w + GAP_X;
      rowH = Math.max(rowH, LABEL_H + b.h);
    }
    y += rowH + LANG_GAP;
  }
  view.layout = { pos, labels, W: Math.max(W, 1), H: Math.max(y - LANG_GAP, 1) };
}

const anchor = (n, [x, y]) => [x + (n.kind === 'skill' ? 11 : 6.5), y];

/** A linha de uma ligação: na mesma fila, um arco por cima dos nomes; da lição aos pontos, a
 * espinha à esquerda deles; o resto, uma curva. */
function edgePath(e) {
  const P = view.layout.pos;
  const a = view.byId.get(e.from);
  const b = view.byId.get(e.to);
  const [ax, ay] = anchor(a, P.get(e.from));
  const [bx, by] = anchor(b, P.get(e.to));
  if (e.kind === 'point' && Math.abs(bx - ax - INDENT) < 1 && by > ay) return `M${ax} ${ay + 7}V${by}H${bx - 7}`;
  if (Math.abs(by - ay) < 1 && bx > ax) return `M${ax} ${ay - 7}C${ax + 20} ${ay - 30} ${bx - 20} ${by - 30} ${bx} ${by - 7}`;
  const dy = (by - ay) / 2;
  return `M${ax} ${ay}C${ax} ${ay + dy} ${bx} ${by - dy} ${bx} ${by}`;
}

function markHtml(n, extra = '') {
  return `<span class="nm ${SHAPE[n.kind] || ''} ${FILL[n.state] || 'f1'}${extra}" aria-hidden="true"></span>`;
}

function nodeHtml(n, [x, y]) {
  const st = stateInfo(n.state);
  const on = view.sel === n.id;
  const cls = ['nd', n.state === 'nearby' ? 'far' : '', on ? 'sel' : '', view.q ? (matches(n) ? 'hit' : 'dim') : '']
    .filter(Boolean)
    .join(' ');
  return `<button class="${cls}" data-m="sel" data-id="${escapeHtml(n.id)}" style="left:${x}px;top:${y}px" aria-pressed="${on}"
      aria-label="${escapeHtml(`${n.title} · ${kindName(n)} · ${st.label}`)}" title="${escapeHtml(n.title)}">${markHtml(n)}<span class="lb" dir="auto">${escapeHtml(n.title)}</span></button>`;
}

function mapHtml() {
  const L = view.layout;
  const edges = view.data.edges.filter((e) => L.pos.has(e.from) && L.pos.has(e.to));
  const lines = edges
    .map((e) => {
      const a = view.byId.get(e.from);
      const b = view.byId.get(e.to);
      const cls = ['ed', b.state === 'nearby' || a.state === 'nearby' ? 'near' : '', a.group !== b.group ? 'cross' : '',
        view.sel && (e.from === view.sel || e.to === view.sel) ? 'on' : ''].filter(Boolean).join(' '); // prettier-ignore
      return `<path d="${edgePath(e)}" class="${cls}" data-a="${escapeHtml(e.from)}" data-b="${escapeHtml(e.to)}"/>`;
    })
    .join('');
  const labels = L.labels
    .map(({ x, y, g }) => `<span class="rg" style="left:${x}px;top:${y}px" dir="auto">${escapeHtml(`${langName(g.lang)} · ${groupTitle(g)}`)}</span>`)
    .join('');
  const nodes = [...L.pos].map(([id, p]) => nodeHtml(view.byId.get(id), p)).join('');
  const dots = [...L.pos]
    .map(([id, [x, y]]) => `<circle cx="${x + 6}" cy="${y}" r="${Math.max(L.W, L.H) / 170}" class="${view.byId.get(id).state === 'nearby' ? 'far' : ''}"/>`)
    .join('');
  return `<div class="mapw" tabindex="0" role="application"
      aria-label="${escapeHtml(t('Knowledge map. Use the arrow keys to move between nodes and Enter to open one; + and − zoom, 0 fits the map.'))}">
    <div class="map-grid" aria-hidden="true"></div>
    <div class="map-stage" style="width:${L.W}px;height:${L.H}px">
      <svg class="map-edges" width="${L.W}" height="${L.H}" viewBox="0 0 ${L.W} ${L.H}" aria-hidden="true">${lines}</svg>
      ${labels}${nodes}
    </div>
    <div class="mtools">
      <button class="mtool" data-m="zoom-in" aria-label="${escapeHtml(t('Zoom in'))}" title="${escapeHtml(t('Zoom in'))}">${ICON.plus}</button>
      <button class="mtool" data-m="zoom-out" aria-label="${escapeHtml(t('Zoom out'))}" title="${escapeHtml(t('Zoom out'))}"><svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" aria-hidden="true"><path d="M2.5 6h7"/></svg></button>
      <button class="mtool" data-m="fit" aria-label="${escapeHtml(t('Fit to screen'))}" title="${escapeHtml(t('Fit to screen'))}"><svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" aria-hidden="true"><path d="M1.5 4.5v-3h3M7.5 1.5h3v3M10.5 7.5v3h-3M4.5 10.5h-3v-3"/></svg></button>
    </div>
    <svg class="minimap" viewBox="0 0 ${L.W} ${L.H}" preserveAspectRatio="xMidYMid meet" aria-hidden="true">${dots}<rect class="mm-view" x="0" y="0" width="0" height="0"/></svg>
  </div>`;
}

// ---------------------------------------------------------------- mover e aproximar

const mapBox = () => view.el.querySelector('.mapw')?.getBoundingClientRect();

function applyTransform() {
  const w = view.el.querySelector('.mapw');
  const stage = w?.querySelector('.map-stage');
  if (!stage) return;
  stage.style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.k})`;
  stage.style.setProperty('--k', view.k);
  w.classList.toggle('far-out', view.k < LABELS_FROM);
  const grid = w.querySelector('.map-grid');
  if (grid) {
    grid.style.backgroundSize = `${120 * view.k}px ${120 * view.k}px`;
    grid.style.backgroundPosition = `${view.x}px ${view.y}px`;
  }
  const box = w.getBoundingClientRect();
  const r = w.querySelector('.mm-view');
  r?.setAttribute('x', -view.x / view.k);
  r?.setAttribute('y', -view.y / view.k);
  r?.setAttribute('width', box.width / view.k);
  r?.setAttribute('height', box.height / view.k);
  let inView = 0;
  for (const [, [x, y]] of view.layout.pos) {
    const sx = x * view.k + view.x;
    const sy = y * view.k + view.y;
    if (sx >= -20 && sx <= box.width && sy >= 0 && sy <= box.height) inView++;
  }
  countLine(inView);
}

function fit({ first = false } = {}) {
  const box = mapBox();
  const L = view.layout;
  if (!box || !L.pos.size) return;
  const pad = 36;
  const k = clamp(Math.min((box.width - pad * 2) / L.W, (box.height - pad * 2) / L.H), K_MIN, 1.1);
  if (first && k < LABELS_FROM) {
    // muitos nós: começa legível, no canto do primeiro grupo; "Ajustar" mostra tudo
    Object.assign(view, { k: 0.9, x: pad, y: pad / 2 });
  } else {
    Object.assign(view, { k, x: (box.width - L.W * k) / 2, y: Math.max(pad / 2, (box.height - L.H * k) / 2) });
  }
  applyTransform();
}

function zoomAt(f, cx, cy) {
  view.touched = true;
  const k = clamp(view.k * f, K_MIN, K_MAX);
  const r = k / view.k;
  Object.assign(view, { x: cx - (cx - view.x) * r, y: cy - (cy - view.y) * r, k });
  applyTransform();
}

function zoomCenter(f) {
  const box = mapBox();
  if (box) zoomAt(f, box.width / 2, box.height / 2);
}

function centerOn(id) {
  const p = view.layout?.pos.get(id);
  const box = mapBox();
  if (!p || !box) return;
  if (view.k < LABELS_FROM) view.k = 0.9;
  view.touched = true;
  Object.assign(view, { x: box.width / 2 - (p[0] + 80) * view.k, y: box.height / 2 - p[1] * view.k });
  applyTransform();
}

function ensureVisible(id) {
  const p = view.layout?.pos.get(id);
  const box = mapBox();
  if (!p || !box) return;
  const sx = p[0] * view.k + view.x;
  const sy = p[1] * view.k + view.y;
  if (view.k < LABELS_FROM || sx < 24 || sx > box.width - 200 || sy < 24 || sy > box.height - 24) centerOn(id);
}

/** O nó mais perto na direção da seta (para quem navega pelo teclado). */
function nearest(from, key) {
  const P = view.layout.pos;
  const [sx, sy] = P.get(from) || [0, 0];
  const horiz = key === 'ArrowLeft' || key === 'ArrowRight';
  const sign = key === 'ArrowRight' || key === 'ArrowDown' ? 1 : -1;
  let best = null;
  let score = Infinity;
  for (const [id, [x, y]] of P) {
    if (id === from) continue;
    const along = (horiz ? x - sx : y - sy) * sign;
    if (along <= 2) continue;
    const s = along + Math.abs(horiz ? y - sy : x - sx) * 2.5;
    if (s < score) [best, score] = [id, s];
  }
  return best;
}

function wireMap() {
  const w = view.el.querySelector('.mapw');
  if (!w) return;
  let drag = null;
  w.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || e.target.closest('.nd, .mtools, .minimap')) return;
    drag = { id: e.pointerId, x: e.clientX, y: e.clientY, vx: view.x, vy: view.y, moved: false };
    w.setPointerCapture(e.pointerId);
  });
  w.addEventListener('pointermove', (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    const dx = e.clientX - drag.x;
    const dy = e.clientY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < 3) return;
    drag.moved = true;
    view.touched = true;
    w.classList.add('dragging');
    Object.assign(view, { x: drag.vx + dx, y: drag.vy + dy });
    applyTransform();
  });
  const end = () => {
    drag = null;
    w.classList.remove('dragging');
  };
  w.addEventListener('pointerup', end);
  w.addEventListener('pointercancel', end);
  w.addEventListener(
    'wheel',
    (e) => {
      e.preventDefault();
      view.touched = true;
      const box = w.getBoundingClientRect();
      if (e.ctrlKey || e.metaKey) zoomAt(Math.exp(-e.deltaY * 0.01), e.clientX - box.left, e.clientY - box.top);
      else {
        Object.assign(view, { x: view.x - e.deltaX, y: view.y - e.deltaY });
        applyTransform();
      }
    },
    { passive: false }
  );
  w.addEventListener('keydown', (e) => {
    if (e.key === '+' || e.key === '=') return zoomCenter(1.25);
    if (e.key === '-' || e.key === '−') return zoomCenter(0.8);
    if (e.key === '0') return fit();
    if (!e.key.startsWith('Arrow')) return;
    e.preventDefault();
    const from = e.target.closest('.nd')?.dataset.id || view.sel;
    const to = from ? nearest(from, e.key) : [...view.layout.pos.keys()][0];
    if (to) select(to, { focus: true, reveal: true });
  });
  // o tamanho do mapa muda (a janela, a folha de estilos que chega depois): reenquadra ou recalcula
  const ro = new ResizeObserver(() => {
    if (!w.isConnected) return ro.disconnect();
    if (view.touched) applyTransform();
    else fit({ first: true });
  });
  ro.observe(w);
  const mm = w.querySelector('.minimap');
  mm?.addEventListener('click', (e) => {
    const pt = mm.createSVGPoint();
    Object.assign(pt, { x: e.clientX, y: e.clientY });
    const p = pt.matrixTransform(mm.getScreenCTM().inverse());
    const box = w.getBoundingClientRect();
    view.touched = true;
    Object.assign(view, { x: box.width / 2 - p.x * view.k, y: box.height / 2 - p.y * view.k });
    applyTransform();
  });
}

// ---------------------------------------------------------------- o painel do nó

function nodeLink(n) {
  return `<li><button data-m="sel" data-id="${escapeHtml(n.id)}" class="flex items-center gap-2 text-left small hover:text-[var(--accent)]">${markHtml(n, ' sm')}<span dir="auto">${escapeHtml(n.title)}</span></button></li>`;
}

function relList(title, nodes) {
  const seen = new Set();
  const items = nodes.filter((n) => n && !seen.has(n.id) && seen.add(n.id));
  return items.length ? `<div class="flex flex-col gap-1.5"><p class="small muted">${title}</p><ul class="flex flex-col gap-1">${items.map(nodeLink).join('')}</ul></div>` : '';
}

function nearbyText(n) {
  if (n.kind === 'skill') return t('No answers of yours for this skill yet.');
  if (n.kind === 'point') return t('It comes with its lesson: read the lesson to meet it.');
  if (n.kind === 'lesson') return t('Not prepared yet. Preparing it copies the texts and the vocabulary from the book.');
  if (n.status === 'building') return t('Being built from the books.');
  if (n.status === 'error') return t('Building it failed. Open the topic to try again.');
  return t('Not built yet. The path builds it from the books when you get there.');
}

function skillHtml(n) {
  const s = n.stats;
  const parts = [
    tn('{n} answer', '{n} answers', s.answers),
    s.first && t('{n} first try', { n: s.first }),
    s.hint && t('{n} with the hint', { n: s.hint }),
    s.wrong && t('{n} to review', { n: s.wrong }),
    s.open && tn('{n} open answer', '{n} open answers', s.open)
  ].filter(Boolean);
  return `<p class="small ink2">${escapeHtml(n.desc)}</p>
    ${s.answers || s.open ? `<p class="small">${parts.join(' · ')}</p>` : ''}
    <p class="small muted">${tn('Same rule as the topics, over the answers in every topic of the language: {n} example right on the first try, without a hint. Open answers show practice with help.', 'Same rule as the topics, over the answers in every topic of the language: {n} examples right on the first try, without a hint. Open answers show practice with help.', view.data.evidence_min)}</p>`;
}

function evidenceHtml(n) {
  const st = stateInfo(n.state);
  const badge = evBadge(n.state, st.label, { title: st.desc });
  if (n.kind === 'skill') return `${badge}${skillHtml(n)}`;
  if (n.state === 'nearby') {
    const tutor = n.why ? `<p class="small" style="color: var(--tutor)">${tutorMark()}${escapeHtml(n.why)}</p>` : '';
    return `${badge}<p class="small ink2">${nearbyText(n)}</p>${tutor}`;
  }
  if (n.kind === 'point') {
    const sum = n.summary ? `<p class="small" style="color: var(--tutor)">${tutorMark()}${escapeHtml(n.summary)}</p>` : '';
    const how = n.point_kind === 'grammar' ? ` ${t('Investigate it from the path to gather evidence of its own.')}` : '';
    return `${badge}<p class="small ink2">${t('Presented with its lesson, which you have read.')}${how}</p>${sum}`;
  }
  if (!n.counts) return badge;
  const per = sessionsFor(n);
  const states = STATES();
  const lines = EV_KEYS.filter((k) => per[k].length)
    .map((k) => `<p class="flex flex-wrap items-baseline gap-x-2 gap-y-1">${evBadge(k, states[k].label)}<span>${per[k].slice(-3).map(dateLink).join('')}</span></p>`)
    .join('');
  const text = n.kind === 'lesson' && n.state === 'presented' ? t('Read the lesson or practise its vocabulary to start recording evidence.') : why(n);
  const due = n.due ? `<p class="small" style="color: var(--almost)">${escapeHtml(t('{n} to review now', { n: n.due }))}</p>` : '';
  return `${badge}<p class="small ink2">${escapeHtml(text)}</p>${due}${lines ? `<div class="flex flex-col gap-1.5">${lines}</div>` : ''}`;
}

function actions(n) {
  const out = [];
  if (n.kind === 'skill') out.push(['language', n.lang, t('Language profile')]);
  else if (n.kind === 'point') out.push(['path', n.path_id, t('Open the lesson in the path')]);
  else if (n.kind === 'lesson') {
    if (n.topic_id) out.push(['topic', n.topic_id, t('Open the lesson')]);
    out.push(['path', n.path_id, t('Open the path')]);
  } else {
    if (n.topic_id) out.push(['topic', n.topic_id, t('Open the topic')]);
    if (n.path_id) out.push(['path', n.path_id, t('Open the path')]);
  }
  if (n.due) out.push(['review', n.lang, t('Review')]);
  return out
    .map(([m, id, label], i) => `<button data-m="${m}" data-id="${escapeHtml(String(id))}" class="btn ${i ? '' : 'primary'} sm">${escapeHtml(label)}</button>`)
    .join('');
}

function detailHtml(n) {
  const lg = view.langs.get(n.lang) || { code: n.lang, dir: 'ltr' };
  const forms = (n.forms || []).length
    ? `<p class="flex flex-wrap items-baseline gap-x-2.5 gap-y-1" ${lg.dir === 'rtl' ? 'dir="rtl"' : ''}>${n.forms.map((f) => formHtml(f, lg.dir, 'text-[20px]', lg.code)).join('<span class="muted" aria-hidden="true">·</span>')}</p>`
    : '';
  const inc = (view.inc.get(n.id) || []).map((e) => view.byId.get(e.from));
  const out = (view.out.get(n.id) || []).map((e) => view.byId.get(e.to));
  const rel =
    n.kind === 'skill'
      ? relList(t('Exercised in'), (n.exercised || []).map((id) => view.byId.get(id)))
      : relList(t('Builds on'), inc.filter((x) => x.state !== 'nearby')) +
        relList(t('Leads to'), out.filter((x) => x.state !== 'nearby')) +
        relList(t('Nearby, not met yet'), [...inc, ...out].filter((x) => x.state === 'nearby'));
  return `${forms}
    <div class="flex flex-col gap-2">${evidenceHtml(n)}</div>
    ${rel}
    <div class="flex flex-wrap gap-2">${actions(n)}</div>`;
}

function panelHtml(n) {
  if (!n) {
    return `<div class="p-5 flex flex-col gap-3">
      <p class="small ink2">${t('Choose a node to see the evidence behind it and what it leads to.')}</p>
      <p class="small muted">${t('Nothing here is locked or scored: every node opens, and you can start anywhere.')}</p>
    </div>`;
  }
  return `<div class="p-5 flex flex-col gap-4">
    <div class="flex flex-col gap-1.5">
      <p class="eyebrow">${escapeHtml(`${langName(n.lang)} · ${kindName(n)}`)}</p>
      <h2 class="h2" dir="auto">${escapeHtml(n.title)}</h2>
    </div>
    ${detailHtml(n)}
  </div>`;
}

// ---------------------------------------------------------------- a lista

function listHtml() {
  const byLang = new Map();
  for (const g of visibleGroups()) {
    const items = view.members.get(g.id).filter(matches);
    if (!items.length) continue;
    if (!byLang.has(g.lang)) byLang.set(g.lang, []);
    byLang.get(g.lang).push([g, items]);
  }
  if (!byLang.size) return `<p class="small muted">${t('Nothing matches.')}</p>`;
  return [...byLang]
    .map(
      ([lang, groups]) => `<section class="flex flex-col">
        <h2 class="eyebrow pb-1">${escapeHtml(langName(lang))}</h2>
        ${groups
          .map(
            ([g, items]) => `<div class="flex flex-col pt-4">
              <p class="small font-medium pb-1.5" dir="auto">${escapeHtml(groupTitle(g))}</p>
              <ul class="border-t border-rule">${items.map(rowHtml).join('')}</ul>
            </div>`
          )
          .join('')}
      </section>`
    )
    .join('');
}

function rowHtml(n) {
  const on = view.sel === n.id;
  const st = stateInfo(n.state);
  const indent = n.kind === 'point' || n.point ? ' pl-6' : '';
  return `<li class="border-b border-rule${on ? ' bg-sunk' : ''}">
    <button data-m="sel" data-id="${escapeHtml(n.id)}" aria-expanded="${on}" class="ml-row${indent}">
      ${markHtml(n)}<span class="flex-1 min-w-0${n.state === 'nearby' ? ' muted' : ''}" dir="auto">${escapeHtml(n.title)}</span>
      <span class="small muted shrink-0">${escapeHtml(st.label)}</span>
    </button>
    ${on ? `<div class="flex flex-col gap-4 px-3 pb-5 pt-1">${detailHtml(n)}</div>` : ''}
  </li>`;
}

// ---------------------------------------------------------------- a tela

function countLine(inView) {
  const el = view.el.querySelector('#map-count');
  if (!el || !view.layout) return;
  const total = view.layout.pos.size;
  el.textContent = view.mode === 'map' && inView !== undefined ? `${tn('{n} node', '{n} nodes', total)} · ${t('{n} in view', { n: inView })}` : tn('{n} node', '{n} nodes', total);
}

function legendHtml() {
  const states = ['nearby', ...EV_KEYS].map((k) => evBadge(k, stateInfo(k).label, { title: stateInfo(k).desc })).join('');
  return `<div class="flex flex-wrap items-center gap-x-5 gap-y-2 small ink2">
      <span class="inline-flex items-center gap-1.5"><span class="nm" aria-hidden="true"></span>${t('topic')}</span>
      <span class="inline-flex items-center gap-1.5"><span class="nm sq" aria-hidden="true"></span>${t('lesson or lesson point')}</span>
      <span class="inline-flex items-center gap-1.5"><span class="nm pl" aria-hidden="true"></span>${t('skill')}</span>
      <span class="muted" aria-hidden="true">·</span>
      ${states}
    </div>
    <p class="small muted">${t('Solid line: leads to (the steps of a path, the order of the lessons, the points of a lesson). Dashed: to something nearby, not met yet.')} ${
      view.mode === 'map' ? t('Drag or scroll to move; Ctrl and the wheel, or the buttons, zoom in and out.') : ''
    }</p>`;
}

function renderBody() {
  const body = view.el.querySelector('#map-body');
  if (!body) return;
  layout();
  if (view.mode === 'list') {
    body.innerHTML = `<div class="max-w-[760px]">${listHtml()}</div>`;
    countLine();
    return;
  }
  body.innerHTML = `<div class="flex flex-wrap gap-5 items-start">
      <div class="flex-[999_1_640px] min-w-0">${mapHtml()}</div>
      <aside id="map-panel" class="card flex-[1_1_300px] md:max-w-[380px]" aria-live="polite">${panelHtml(view.byId.get(view.sel))}</aside>
    </div>`;
  view.touched = false;
  wireMap();
  fit({ first: true });
  if (view.sel && view.layout.pos.has(view.sel)) ensureVisible(view.sel);
}

function renderShell() {
  const { el, data } = view;
  if (!data.nodes.length) {
    el.innerHTML = `<div class="flex flex-col gap-4 max-w-[640px]">
      <h1 class="h1">${t('Map')}</h1>
      <p class="ink2">${t('The map fills in as you build topics and follow paths: each one becomes a node, joined to what it leads to.')}</p>
      <p><button data-m="home" class="btn primary">${t('Build the first topic')}</button></p>
    </div>`;
    return;
  }
  const langs = data.languages;
  const focus =
    langs.length > 1
      ? `<span class="small muted">${t('Focus')}</span>
        <div class="seg sm" role="group" aria-label="${escapeHtml(t('Focus on a language'))}">
          <button data-m="lang" data-id="" aria-pressed="${!view.lang}">${t('All languages')}</button>
          ${langs.map((l) => `<button data-m="lang" data-id="${escapeHtml(l.code)}" aria-pressed="${view.lang === l.code}">${escapeHtml(l.name)}</button>`).join('')}
        </div>`
      : '';
  const ways = data.groups.filter((g) => (g.kind === 'path' || g.kind === 'course') && (!view.lang || g.lang === view.lang));
  const pathSel = ways.length
    ? `<label for="map-path" class="small muted">${t('Path')}</label>
      <select id="map-path" class="field sm plain !w-auto max-w-[280px]">
        <option value="">${t('All')}</option>
        ${ways.map((g) => `<option value="${escapeHtml(g.id)}" ${view.group === g.id ? 'selected' : ''}>${escapeHtml(`${langs.length > 1 && !view.lang ? `${langName(g.lang)} · ` : ''}${g.title}`)}</option>`).join('')}
      </select>`
    : '';
  el.innerHTML = `<div class="flex flex-col gap-5">
    <div class="flex flex-wrap gap-4 justify-between items-end">
      <div class="flex flex-col gap-2 max-w-[640px]">
        <h1 class="h1">${t('Map')}</h1>
        <p class="ink2">${t('Linguistic phenomena, lesson points and skills, joined by what the app knows leads to what. Nothing is locked: start anywhere.')}</p>
      </div>
      <div class="flex flex-wrap gap-2.5 items-center">
        <div class="relative">
          <span class="absolute left-3 top-1/2 -translate-y-1/2 muted pointer-events-none">${ICON.search}</span>
          <label for="map-find" class="sr-only">${t('Find a node')}</label>
          <input id="map-find" type="search" class="field plain !pl-9 w-[240px] max-w-full" placeholder="${escapeHtml(t('Find a topic or point'))}" value="${escapeHtml(view.q)}" autocomplete="off">
        </div>
        <div class="seg" role="group" aria-label="${escapeHtml(t('View'))}">
          <button data-m="mode" data-id="map" aria-pressed="${view.mode === 'map'}">${t('Map')}</button>
          <button data-m="mode" data-id="list" aria-pressed="${view.mode === 'list'}">${t('List')}</button>
        </div>
      </div>
    </div>
    <div class="flex flex-wrap gap-3 items-center">
      ${focus}
      ${pathSel}
      <span id="map-count" class="small muted md:ml-auto" aria-live="polite"></span>
    </div>
    <div id="map-body"></div>
    <div id="map-legend" class="flex flex-col gap-2 border-t border-rule pt-4">${legendHtml()}</div>
  </div>`;
  renderBody();
}

/** Escolhe um nó: no mapa, destaca-o com as ligações e mostra o painel; na lista, abre a linha. */
function select(id, { focus = false, reveal = false } = {}) {
  const n = id ? view.byId.get(id) : null;
  if (n && !view.layout.pos.has(id)) {
    // fora do foco escolhido: volta a mostrar tudo
    Object.assign(view, { lang: '', group: '', q: view.mode === 'list' ? '' : view.q, sel: id });
    renderShell();
    if (view.mode === 'map') centerOn(id);
    return;
  }
  view.sel = id;
  if (view.mode === 'list') {
    if (n && view.q && !matches(n)) {
      view.q = ''; // um vizinho que a busca escondia
      const input = view.el.querySelector('#map-find');
      if (input) input.value = '';
    }
    renderBody();
    const row = id && view.el.querySelector(`.ml-row[data-id="${CSS.escape(id)}"]`);
    row?.focus({ preventScroll: true });
    if (reveal) row?.scrollIntoView({ block: 'nearest' });
    return;
  }
  view.el.querySelectorAll('.nd.sel').forEach((b) => {
    b.classList.remove('sel');
    b.setAttribute('aria-pressed', 'false');
  });
  const btn = id ? view.el.querySelector(`.nd[data-id="${CSS.escape(id)}"]`) : null;
  btn?.classList.add('sel');
  btn?.setAttribute('aria-pressed', 'true');
  view.el.querySelectorAll('.map-edges path').forEach((p) => p.classList.toggle('on', !!id && (p.dataset.a === id || p.dataset.b === id)));
  const panel = view.el.querySelector('#map-panel');
  if (panel) panel.innerHTML = panelHtml(n);
  if (reveal) ensureVisible(id);
  if (focus) btn?.focus({ preventScroll: true });
}

function onClick(e) {
  const b = e.target.closest('[data-m]');
  if (!b) return;
  const { m, id } = b.dataset;
  const nav = view.nav;
  if (m === 'sel') {
    const inMap = b.classList.contains('nd');
    if (view.mode === 'list' && b.classList.contains('ml-row') && id === view.sel) return select(null);
    return select(id, { reveal: !inMap, focus: !inMap });
  }
  if (m === 'mode') {
    view.mode = id;
    saveMode(id);
    renderShell();
    view.el.querySelector(`[data-m="mode"][data-id="${id}"]`)?.focus();
  } else if (m === 'lang') {
    Object.assign(view, { lang: id, group: '' });
    renderShell();
    view.el.querySelector(`[data-m="lang"][data-id="${CSS.escape(id)}"]`)?.focus();
  } else if (m === 'zoom-in') zoomCenter(1.25);
  else if (m === 'zoom-out') zoomCenter(0.8);
  else if (m === 'fit') fit();
  else if (m === 'topic') nav.topic(Number(id));
  else if (m === 'path') nav.path(Number(id));
  else if (m === 'language') nav.language(id);
  else if (m === 'review') nav.review({ lang: id });
  else if (m === 'home') nav.home();
}

function onInput(e) {
  if (e.target.id !== 'map-find') return;
  view.q = e.target.value.trim();
  if (view.mode === 'list') {
    const body = view.el.querySelector('#map-body');
    if (body) body.innerHTML = `<div class="max-w-[760px]">${listHtml()}</div>`;
    return;
  }
  view.el.querySelectorAll('.nd').forEach((b) => {
    const n = view.byId.get(b.dataset.id);
    b.classList.toggle('hit', !!view.q && matches(n));
    b.classList.toggle('dim', !!view.q && !matches(n));
  });
}

function onKeydown(e) {
  if (e.target.id !== 'map-find' || e.key !== 'Enter') return;
  e.preventDefault();
  const first = [...(view.layout?.pos.keys() || [])].map((id) => view.byId.get(id)).find((n) => view.q && matches(n));
  if (first) select(first.id, { focus: view.mode === 'map', reveal: true });
}

function onChange(e) {
  if (e.target.id !== 'map-path') return;
  view.group = e.target.value;
  renderShell();
  view.el.querySelector('#map-path')?.focus();
}

export async function mountMap(el, nav) {
  const narrow = typeof matchMedia === 'function' && matchMedia('(max-width: 767px)').matches;
  Object.assign(view, { el, nav, data: null, sel: null, q: '', mode: storedMode() || (narrow ? 'list' : 'map') });
  el.innerHTML = `<p class="small muted">${t('Loading…')}</p>`;
  el.onclick = onClick;
  el.oninput = onInput;
  el.onchange = onChange;
  el.onkeydown = onKeydown;
  try {
    view.data = await api('/api/map');
  } catch (err) {
    el.innerHTML = `<div class="alert miss">${escapeHtml(err.message)}</div>`;
    return;
  }
  index(view.data);
  if (!view.langs.has(view.lang)) view.lang = '';
  if (!view.groupsById.has(view.group)) view.group = '';
  renderShell();
}
