// Confere os catálogos da interface (npm run i18n):
// - cada frase de t(), tn() e data-i18n* tem tradução em pt e em es, com os mesmos {campos};
// - nenhum catálogo traz frase que o código não usa;
// - sobra de português fora de t() (letras com acento ou palavras comuns), fora dos comentários.
// Sai com erro se algo falta.

import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('..', import.meta.url));
const src = join(root, 'src');

function files(dir) {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    if (statSync(p).isDirectory()) return files(p);
    return p.endsWith('.js') && !/i18n[\\/](pt|es)\.js$/.test(p) ? [p] : []; // os catálogos não
  });
}

const STR = String.raw`(['"\x60])((?:\\.|(?!\1)[^\\])*)\1`;
const T_CALL = new RegExp(String.raw`\bt\(\s*` + STR, 'g');
const TN_CALL = new RegExp(String.raw`\btn\(\s*` + STR + String.raw`\s*,\s*` + STR.replace('\\1', '\\3').replace('\\1', '\\3'), 'g');
const ATTR = /data-i18n(?:-aria|-placeholder|-title)?="([^"]+)"/g;

const unescape = (s) => s.replace(/\\(u\{?[0-9a-fA-F]+\}?|.)/g, (_, c) => (c[0] === 'u' ? String.fromCodePoint(parseInt(c.replace(/[u{}]/g, ''), 16)) : c === 'n' ? '\n' : c));

const used = new Map(); // frase → {plural, where}
const problems = [];

function use(msg, plural, where) {
  if (msg.includes('${')) return problems.push(`${where}: frase com \${...} em t(): ${msg}`);
  if (!used.has(msg)) used.set(msg, { plural, where });
}

const lineOf = (text, index) => text.slice(0, index).split('\n').length;

const sources = [...files(src), join(root, 'index.html')];
for (const file of sources) {
  const text = readFileSync(file, 'utf8');
  const rel = relative(root, file);
  for (const m of text.matchAll(TN_CALL)) {
    use(unescape(m[2]), unescape(m[4]), `${rel}:${lineOf(text, m.index)}`);
  }
  for (const m of text.matchAll(T_CALL)) use(unescape(m[2]), null, `${rel}:${lineOf(text, m.index)}`);
  for (const m of text.matchAll(ATTR)) use(m[1], null, `${rel}:${lineOf(text, m.index)}`);
}

const fields = (s) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort().join(',');

for (const code of ['pt', 'es']) {
  const catalog = (await import(`../src/i18n/${code}.js`)).default;
  for (const [msg, { plural, where }] of used) {
    const value = catalog[msg];
    if (value === undefined) problems.push(`${code}: falta (${where}): ${JSON.stringify(msg)}`);
    else if (plural !== null) {
      if (!Array.isArray(value) || value.length !== 2) problems.push(`${code}: plural sem [um, vários]: ${msg}`);
      // no plural, uma forma pode omitir campos ("uma gravação"), mas não inventar outros
      else if (value.some((v) => fields(v).split(',').some((f) => f && !`,${fields(msg)},${fields(plural)},`.includes(`,${f},`))))
        problems.push(`${code}: campos diferentes: ${msg}`);
    } else if (typeof value !== 'string') problems.push(`${code}: devia ser texto: ${msg}`);
    else if (fields(value) !== fields(msg)) problems.push(`${code}: campos diferentes: ${msg} → ${value}`);
  }
  for (const msg of Object.keys(catalog)) if (!used.has(msg)) problems.push(`${code}: frase que o código não usa: ${JSON.stringify(msg)}`);
}

// sobra de português: tira comentários e as frases já em t()/tn()
const PT = /[ãõçÃÕÇáéíóúâêôàÁÉÍÓÚÂÊÔ]|\b(não|você|para|uma|ainda|pelo|pela|das|dos|nas|nos|este|esta|isso|aqui|sem|mais|lição|tema)\b/i;
let leftovers = 0;
for (const file of sources) {
  const rel = relative(root, file);
  const text = readFileSync(file, 'utf8')
    .replace(/<!--[\s\S]*?-->/g, (m) => m.replace(/[^\n]/g, ' '))
    .replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '))
    .replace(T_CALL, (m) => m.replace(/[^\n]/g, ' '))
    .replace(TN_CALL, (m) => m.replace(/[^\n]/g, ' '))
    .replace(ATTR, (m) => m.replace(/[^\n]/g, ' '));
  text.split(/\r?\n/).forEach((line, i) => {
    const code = line.replace(/(^|[^:'"\x60\\])\/\/.*$/, '$1');
    if (PT.test(code) && !/i18n-ok/.test(line)) {
      leftovers++;
      problems.push(`português? ${rel}:${i + 1}: ${code.trim().slice(0, 140)}`);
    }
  });
}

for (const p of problems) console.log(p);
console.log(`\n${used.size} frases; ${problems.length} problemas (${leftovers} linhas com português fora de t()).`);
process.exit(problems.length ? 1 : 0);
