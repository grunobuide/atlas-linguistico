"""Grava o vídeo de lançamento sozinho, seguindo as cenas de docs/launch/video.md.

    uv run --no-project --with playwright python docs/launch/record_video.py

O script sobe o Isogloss numa cópia de data/video/base.db (só a coleção aberta, com o tema já
montado e conferido; ver video.md), abre o Edge sem janela, segue as cenas digitando e clicando
como uma pessoa e grava a tela quadro a quadro. As respostas do tutor são as de verdade, do
modelo configurado no banco. Os trechos em que a tela espera o tutor ficam acelerados no vídeo,
com um aviso na própria tela.

No fechamento, o script para antes de corrigir o tutor: grava closing.json com os itens do
balanço e espera um correction.json ({"key": "introduced:1", "text": "..."}) ao lado, escrito
por quem lê o balanço ({"discard": true} descarta a gravação). Essa espera sai do vídeo. Com
--no-correction, a cena só mostra o botão.

No fim, o ffmpeg monta, na pasta da gravação (data/video/out/AAAAMMDD-HHMMSS/):
- isogloss.mp4: o vídeo sem legendas, para narrar por cima;
- isogloss-captions.mp4: o mesmo, com as legendas na imagem;
- isogloss.srt: as legendas à parte (YouTube e afins).
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import random
import sqlite3
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
VIDEO = ROOT / "data" / "video"
WIDTH, HEIGHT, SCALE = 1440, 810, 4 / 3  # 1920 × 1080
FPS = 30
FAST = 1.2  # quanto dura no vídeo uma espera pelo tutor
TOPIC = "Broken Plural"

# as legendas, na ordem do vídeo: cada uma entra com a ação que explica (a narração do roteiro)
CAPTIONS = {
    "plan": "Tell Isogloss how much time you have today and what you feel like doing.",
    "suggest": "It suggests what to study next, and tells you why.",
    "topic": "Open a topic: Arabic broken plurals, built from real grammar sources.",
    "summary": "The AI tutor writes the summary, and it is clearly labeled as unverified.",
    "examples": "Below it, only verified examples: each one was found on a real source page.",
    "source": "One click opens the original page, right in the app.",
    "credits": "Every source is credited with its authors and license, so you always know where an example comes from.",
    "investigate": "Now the fun part. Instead of memorizing a rule, you discover it in real data.",
    "describe": "Compare singulars and plurals, and describe the pattern in your own words.",
    "hypothesis": "No multiple choice: you write your own hypothesis, the way a linguist would.",
    "feedback": "The AI tutor reads your hypothesis and responds to your reasoning, not just the answer.",
    "hint": "Stuck? Ask for a hint. It’s there when you need it, and your record notes that you used it.",
    "predict": "Then put your rule to the test: predict the plurals of words you haven’t seen yet.",
    "checked": "Your predictions are checked against the book itself, not against the AI’s opinion.",
    "verdict": "The book confirms one prediction and corrects the other.",
    "closing": "At the end, no score: a record of what you actually figured out.",
    "formulated": "First: the rules you worked out yourself, quoted from your answers.",
    "presented": "Then: what the tutor showed you that you haven’t put into words yet.",
    "correct": "Spot a mistake by the tutor? Correct it right there.",
    "remember": "Your correction is saved, and the tutor takes it into account in your next sessions on this topic.",
    "memory": "Memory shows what you really know, topic by topic, backed by your own answers.",
    "aided": "This topic is “practiced with help”: worked on, but not yet on your own.",
    "demonstrated": "To reach “demonstrated”, you need three examples right on the first try, without a hint.",
    "library": "Isogloss comes with a free, openly licensed collection: Wikipedia, Tatoeba and Universal Dependencies.",
    "books": "Want more? Add your own books. Your library stays on your computer.",
    "install": "Free and open source. Get the code, then start it with a single command.",
    "platforms": "It runs on Windows, macOS and Linux, with a local model or the cloud model you choose.",
    "cta": "Try it free. The link is in the description.",
}

# as respostas do estudante, para a investigação preparada no tema (etapas: observar, testar)
ANSWERS = [
    "The root consonants stay in order and the vowels change around them: ʼaḥmar → ḥumr keeps ḥ-m-r, "
    "ʻaṭšān → ʻiṭāš keeps ʻ-ṭ-š. So the plural is a new vowel pattern on the root, not an ending. "
    "yad → ʼaydin also adds ʼa- at the start.",
    "yawm → ʼaywām, on the pattern ʼaCCāC of yad → ʼaydin. baḥr → buḥūr, CuCūC, keeping the root b-ḥ-r.",
]

OVERLAY_JS = r"""
(() => {
  const install = () => {
    if (document.getElementById('__cursor')) return;
    const css = document.createElement('style');
    css.textContent = `html { scrollbar-width: none } ::-webkit-scrollbar { display: none }
      #__cursor { position: fixed; left: 0; top: 0; z-index: 2147483647; pointer-events: none; transform: translate(-60px, -60px); }
      #__ring { position: fixed; left: 0; top: 0; width: 34px; height: 34px; margin: -17px 0 0 -17px; border-radius: 50%;
        background: rgba(15, 98, 96, .28); z-index: 2147483646; pointer-events: none; opacity: 0; }
      #__ring.on { animation: __ring .45s ease-out; }
      @keyframes __ring { from { opacity: 1; transform: scale(.4) } to { opacity: 0; transform: scale(1.4) } }
      #__badge { position: fixed; top: 74px; left: 50%; transform: translateX(-50%); z-index: 2147483645; pointer-events: none;
        font: 500 14px/1 Inter, system-ui, sans-serif; color: #fff; background: rgba(20, 24, 28, .86);
        padding: 9px 14px; border-radius: 999px; letter-spacing: .01em; display: none; }`;
    document.documentElement.appendChild(css);
    const c = document.createElement('div');
    c.id = '__cursor';
    c.innerHTML = '<svg width="24" height="28" viewBox="0 0 24 28"><path d="M3 2 L3 22 L8.2 17.2 L11.8 25.4 L15.2 23.9 L11.6 15.9 L18.6 15.9 Z" fill="#15191d" stroke="#fff" stroke-width="1.7" stroke-linejoin="round"/></svg>';
    const ring = document.createElement('div');
    ring.id = '__ring';
    const badge = document.createElement('div');
    badge.id = '__badge';
    document.documentElement.append(c, ring, badge);
    document.documentElement.spellcheck = false;  // o corretor do navegador sublinharia a transliteração
    const at = (e) => { c.style.transform = `translate(${e.clientX - 3}px, ${e.clientY - 2}px)`; ring.style.left = e.clientX + 'px'; ring.style.top = e.clientY + 'px'; };
    addEventListener('mousemove', at, true);
    addEventListener('mousedown', (e) => { at(e); ring.classList.remove('on'); void ring.offsetWidth; ring.classList.add('on'); }, true);
  };
  window.__badge = (text) => { const b = document.getElementById('__badge'); if (!b) return; b.textContent = text || ''; b.style.display = text ? 'block' : 'none'; };
  const ease = (k) => (k < .5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2);
  window.__scrollBy = (dy, ms, sel) => new Promise((done) => {
    const el = (sel && document.querySelector(sel)) || document.scrollingElement;
    const y0 = el.scrollTop, t0 = performance.now();
    const step = (now) => { const k = Math.min(1, (now - t0) / ms); el.scrollTop = y0 + dy * ease(k); k < 1 ? requestAnimationFrame(step) : done(); };
    requestAnimationFrame(step);
  });
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', install); else install();
})();
"""

FONTS = (
    '<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500'
    '&family=Noto+Serif:ital,wght@0,400;0,500;1,400&display=swap" rel="stylesheet">'
)

TITLE_HTML = f"""<!doctype html><html><head><meta charset="utf-8">{FONTS}<style>
  body {{ margin: 0; height: 100vh; display: grid; place-items: center; background: #f7f5f0; color: #15191d; font-family: Inter, sans-serif; }}
  main {{ text-align: center; }}
  h1 {{ font: 500 80px/1 'Noto Serif', serif; margin: 0 0 24px; letter-spacing: -.01em; }}
  p {{ margin: 0; font-size: 28px; font-weight: 500; color: #15191d; }}
  .sub {{ margin-top: 16px; font-size: 20px; font-weight: 400; color: #4a5056; }}
  .small {{ margin-top: 30px; font-size: 15px; font-weight: 500; color: #0f6260; letter-spacing: .08em; text-transform: uppercase; }}
</style></head><body><main>
  <h1>Isogloss</h1>
  <p>Learn languages the way a linguist does.</p>
  <p class="sub">Work out the rules yourself from real examples, with an AI tutor that shows its sources.</p>
  <p class="small">Free · Open source · Runs on your computer</p>
</main></body></html>"""

TERMINAL_HTML = f"""<!doctype html><html><head><meta charset="utf-8">{FONTS}<style>
  body {{ margin: 0; height: 100vh; display: grid; place-items: center; background: #f7f5f0; font-family: Inter, sans-serif; }}
  .term {{ width: 940px; border-radius: 12px; background: #15191d; box-shadow: 0 18px 50px rgba(0,0,0,.18); overflow: hidden; }}
  .bar {{ height: 34px; background: #23282d; display: flex; gap: 8px; align-items: center; padding: 0 14px; }}
  .bar i {{ width: 12px; height: 12px; border-radius: 50%; background: #4b5157; }}
  pre {{ margin: 0; padding: 22px 26px 30px; min-height: 230px; font: 400 19px/1.65 'IBM Plex Mono', monospace; color: #e6e8ea; white-space: pre-wrap; }}
  .p {{ color: #7fc8c2; }} .o {{ color: #aab1b7; }}
  .end {{ position: fixed; inset: 0; display: grid; place-items: center; background: #f7f5f0; opacity: 0; transition: opacity .8s; }}
  .end.on {{ opacity: 1; }}
  .end h1 {{ font: 500 68px/1 'Noto Serif', serif; margin: 0 0 18px; color: #15191d; text-align: center; }}
  .end p {{ margin: 0; text-align: center; }}
  .end .tag {{ font: 500 24px Inter, sans-serif; color: #15191d; }}
  .end .url {{ display: inline-block; margin: 30px 0 34px; padding: 14px 26px; border-radius: 10px; background: #0f6260;
    color: #fff; font: 500 26px 'IBM Plex Mono', monospace; }}
  .end .small {{ font: 16px/1.6 Inter, sans-serif; color: #7a8086; }}
</style></head><body>
  <div class="term"><div class="bar"><i></i><i></i><i></i></div><pre id="out"></pre></div>
  <div class="end" id="end"><div><h1>Isogloss</h1><p class="tag">Learn languages the way a linguist does.</p>
    <p><span class="url">github.com/grunobuide/isogloss</span></p>
    <p class="small">Free and open source (AGPL-3.0) · Windows, macOS and Linux</p>
    <p class="small">Open collection: Wikipedia (CC BY-SA 4.0) · Tatoeba (CC BY 2.0 FR) · Universal Dependencies (CC BY-SA)</p>
  </div></div>
<script>
  const out = document.getElementById('out');
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const add = (cls, text) => {{ const s = document.createElement('span'); s.className = cls; s.textContent = text; out.appendChild(s); return s; }};
  async function typeCmd(cmd) {{
    add('p', '~ $ ');
    const s = add('', '');
    for (const ch of cmd) {{ s.textContent += ch; await sleep(28 + Math.random() * 40); }}
    await sleep(380); out.appendChild(document.createTextNode('\\n'));
  }}
  window.__clone = async () => {{
    await typeCmd('git clone https://github.com/grunobuide/isogloss.git && cd isogloss');
    add('o', "Cloning into 'isogloss'...\\n"); await sleep(900);
    return true;
  }};
  window.__start = async () => {{
    await typeCmd('uv run --directory server isogloss start');
    await sleep(700);
    add('o', 'Isogloss at http://127.0.0.1:8000/  (Ctrl+C to quit)\\n  database: data/atlas.db\\n');
    await sleep(2800);
    return true;
  }};
</script></body></html>"""


# ------------------------------------------------------------------ gravação


class Recorder:
    """Os quadros do screencast (com a hora de cada um) e as marcas da gravação: legendas,
    esperas aceleradas e trechos cortados."""

    def __init__(self, page: Page, frames: Path):
        self.page, self.dir = page, frames
        frames.mkdir(parents=True)
        self.frames: list[tuple[float, str]] = []
        self.marks: list[tuple[float, str, str]] = []
        self.fast = False
        self.cdp = page.context.new_cdp_session(page)
        self.cdp.on("Page.screencastFrame", self._frame)

    def _frame(self, ev: dict) -> None:
        try:
            self.cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})
        except Exception:  # noqa: BLE001 - a sessão acabou
            return
        t = ev["metadata"]["timestamp"]
        if self.fast and self.frames and t - self.frames[-1][0] < 0.15:
            return  # numa espera acelerada, poucos quadros bastam
        name = f"{len(self.frames):06d}.jpg"
        (self.dir / name).write_bytes(base64.b64decode(ev["data"]))
        self.frames.append((t, name))

    def start(self) -> None:
        self.cdp.send(
            "Page.startScreencast",
            {"format": "jpeg", "quality": 92, "maxWidth": round(WIDTH * SCALE), "maxHeight": round(HEIGHT * SCALE)},
        )

    def stop(self) -> None:
        self.cdp.send("Page.stopScreencast")

    def mark(self, kind: str, value: str = "") -> None:
        self.marks.append((time.time(), kind, value))

    def caption(self, text: str) -> None:
        self.mark("caption", text)


class Actor:
    """O mouse e o teclado de uma pessoa: o cursor anda até o alvo, o texto sai letra a letra."""

    def __init__(self, page: Page, rec: Recorder):
        self.page, self.rec = page, rec
        self.x, self.y = WIDTH * 0.62, HEIGHT * 0.55
        self.rng = random.Random(7)

    def pause(self, seconds: float) -> None:
        self.page.wait_for_timeout(int(seconds * 1000))

    def move(self, x: float, y: float) -> None:
        dist = ((x - self.x) ** 2 + (y - self.y) ** 2) ** 0.5
        n = max(8, int(min(900, 260 + dist * 0.55) / 16))
        x0, y0 = self.x, self.y
        for i in range(1, n + 1):
            k = i / n
            k = k * k * (3 - 2 * k)
            self.page.mouse.move(x0 + (x - x0) * k, y0 + (y - y0) * k)
            self.page.wait_for_timeout(16)
        self.x, self.y = x, y

    def scroll(self, dy: float, ms: float | None = None, within: str | None = None) -> None:
        ms = ms or min(1500, 450 + abs(dy) * 0.9)
        self.page.evaluate("([dy, ms, sel]) => window.__scrollBy(dy, ms, sel)", [dy, ms, within])
        self.pause(0.15)

    def reveal(self, loc, top: float = 0.3) -> None:
        """Rola a página (devagar) até o elemento ficar à vista."""
        loc.wait_for(state="visible", timeout=30_000)
        box = loc.bounding_box()
        if box and (box["y"] < 90 or box["y"] + box["height"] > HEIGHT - 150):  # acima das legendas
            self.scroll(box["y"] - HEIGHT * top)

    def point(self, loc, *, dx: float = 0.5, dy: float = 0.5) -> None:
        self.reveal(loc)
        box = loc.bounding_box()
        self.move(box["x"] + box["width"] * dx, box["y"] + box["height"] * dy)

    def click(self, loc, after: float = 0.35, **kw) -> None:
        self.point(loc, **kw)
        self.pause(0.12)
        self.page.mouse.down()
        self.page.wait_for_timeout(80)
        self.page.mouse.up()
        self.pause(after)

    def type(self, text: str, speed: float = 0.03) -> None:
        for ch in text:
            self.page.keyboard.type(ch)
            d = speed * (0.55 + self.rng.random() * 0.9) + (speed * 1.6 if ch in " ,.:" else 0)
            self.page.wait_for_timeout(int(d * 1000))

    def wait_tutor(self, ready: str, timeout: float = 300) -> None:
        """Espera o tutor (acelerada no vídeo, com o aviso na tela) até `ready` (JS) ser verdade."""
        self.rec.mark("fast", "start")
        self.rec.fast = True
        self.page.evaluate("window.__badge('Waiting for the tutor · sped up')")
        try:
            self.page.wait_for_function(ready, timeout=timeout * 1000, polling=250)
        finally:
            self.page.evaluate("window.__badge('')")
            self.rec.fast = False
            self.rec.mark("fast", "end")
        self.pause(0.3)


# ------------------------------------------------------------------ cenas


def scene_today(a: Actor, page: Page, url: str) -> None:
    page.goto(url)
    page.wait_for_selector("#start-plan h2, #start-plan h3", timeout=30_000)
    page.evaluate("document.fonts.ready")
    a.pause(0.8)
    a.rec.caption(CAPTIONS["plan"])
    a.pause(1.2)
    a.click(page.locator('label:has(input[name="start-minutes"][value="10"])'))
    lang = page.locator("#start-lang")
    a.point(lang)
    a.pause(0.4)
    lang.select_option("ara")
    a.pause(0.7)
    a.click(page.locator('label:has(input[name="start-mode"][value="explore"])'))
    page.wait_for_function(
        f"document.querySelector('#start-plan')?.innerText.includes({json.dumps(TOPIC)})", timeout=30_000
    )
    a.rec.caption(CAPTIONS["suggest"])
    a.pause(0.6)
    a.point(page.locator("#start-plan").get_by_text("Why this").first, dx=0.1)
    a.pause(3.2)


def scene_topic(a: Actor, page: Page) -> None:
    a.rec.caption(CAPTIONS["topic"])
    topic = page.locator("main section", has_text="Exploration topics").locator("button", has_text=TOPIC).first
    a.click(topic, after=0.2)
    page.wait_for_selector("text=Verified examples", timeout=30_000)
    page.evaluate("document.fonts.ready")
    a.pause(1.2)
    a.rec.caption(CAPTIONS["summary"])
    a.point(page.get_by_text("Tutor's summary").first, dx=0.3)
    a.pause(3.4)
    a.rec.caption(CAPTIONS["examples"])
    heading = page.get_by_role("heading", name="Verified examples")
    a.reveal(heading, top=0.12)
    a.pause(1.2)
    example = page.locator("main li", has=page.locator(".tl", has_text="biḥār")).first
    a.point(example.locator(".tl").first)
    a.pause(1.4)
    chip = example.locator('button[data-act="source"]').first
    a.point(chip)
    a.pause(0.8)
    a.rec.caption(CAPTIONS["source"])
    a.click(chip, after=0.3)
    reader = ".fixed.inset-0.overflow-y-auto"
    page.wait_for_selector(f"{reader} >> text=Contents", timeout=30_000)
    a.pause(2.4)
    a.rec.caption(CAPTIONS["credits"])
    height = page.evaluate(f"(() => {{ const el = document.querySelector('{reader}'); return el.scrollHeight - el.clientHeight; }})()")
    a.scroll(height, ms=1600, within=reader)
    a.pause(0.6)
    a.point(page.locator(reader).get_by_text("CC BY-SA 4.0").last)
    a.pause(2.2)
    a.scroll(-height, ms=900, within=reader)  # o Fechar fica no alto do leitor
    a.click(page.locator(reader).get_by_role("button", name="Close"), after=0.5)
    page.locator(reader).wait_for(state="detached", timeout=10_000)


def scene_investigation(a: Actor, page: Page) -> None:
    a.rec.caption(CAPTIONS["investigate"])
    a.scroll(-page.evaluate("scrollY"), ms=700)
    a.click(page.get_by_role("button", name="Investigate the phenomenon"), after=0.2)
    page.wait_for_selector("#answer-box", timeout=60_000)
    a.pause(1.2)
    a.point(page.locator("#data-h"), dx=0.2)
    a.pause(4.4)
    a.rec.caption(CAPTIONS["describe"])
    box = page.locator("#answer-box")
    a.click(box, after=0.2)
    half = ANSWERS[0].index(" ", len(ANSWERS[0]) // 2)  # a legenda muda no meio da digitação
    a.type(ANSWERS[0][:half])
    a.rec.caption(CAPTIONS["hypothesis"])
    a.type(ANSWERS[0][half:])
    a.pause(0.8)
    a.rec.caption(CAPTIONS["feedback"])
    a.click(page.locator('[data-s="submit"]'), after=0)
    a.wait_tutor("!!document.querySelector('[aria-label=\"Step 2 of 3\"]') && !!document.querySelector('#answer-box')")
    feedback = page.get_by_text("Tutor · not verified").last
    a.reveal(feedback, top=0.2)
    a.point(feedback, dx=0.2)
    a.pause(4.5)
    a.rec.caption(CAPTIONS["hint"])
    a.click(page.locator('[data-s="hint"]'), after=0.4)
    a.point(page.get_by_text("Hint 1 of").first, dx=0.2)
    a.pause(3.6)
    a.rec.caption(CAPTIONS["predict"])
    box = page.locator("#answer-box")
    a.click(box, after=0.2)
    a.type(ANSWERS[1])
    a.pause(0.8)
    a.rec.caption(CAPTIONS["checked"])
    a.click(page.locator('[data-s="submit"]'), after=0)
    a.wait_tutor("[...document.querySelectorAll('button')].some((b) => b.textContent.includes('Finish and see the wrap-up'))")
    feedback = page.get_by_text("Tutor · not verified").last
    a.reveal(feedback, top=0.15)
    a.point(feedback, dx=0.2)
    a.pause(4.0)
    a.rec.caption(CAPTIONS["verdict"])
    a.point(page.get_by_text("In the book").last, dx=0.1)
    a.pause(3.4)


def closing_items(page: Page) -> list[dict]:
    return page.evaluate(
        """[...document.querySelectorAll('[data-c-edit]')].map((b) => ({
             key: b.dataset.cEdit, text: b.closest('li').querySelector('p').innerText,
             section: b.closest('section')?.querySelector('h2,h3')?.innerText || '' }))"""
    )


def scene_closing(a: Actor, page: Page, run: Path, correct: bool, wait_minutes: float) -> None:
    a.rec.caption(CAPTIONS["closing"])
    a.click(page.get_by_role("button", name="Finish and see the wrap-up"), after=0)
    a.wait_tutor("location.hash.includes('balanco') && !!document.querySelector('[data-c-edit]')")
    page.evaluate("document.fonts.ready")
    a.pause(2.4)
    a.rec.caption(CAPTIONS["formulated"])
    formulated = page.get_by_text("You formulated", exact=True)
    a.reveal(formulated, top=0.18)
    a.point(formulated, dx=0.2)
    a.pause(1.0)
    quote = page.get_by_text("you wrote “").first
    if quote.count():
        a.point(quote, dx=0.3)
    a.pause(3.4)
    a.rec.caption(CAPTIONS["presented"])
    presented = page.get_by_text("Presented, not yet formulated by you", exact=True)
    a.reveal(presented, top=0.2)
    a.point(presented, dx=0.2)
    a.pause(4.2)
    if not correct:
        return
    (run / "closing.json").write_text(json.dumps(closing_items(page), ensure_ascii=False, indent=1), encoding="utf-8")
    choice = run / "correction.json"
    print(f"\nO balanço está na tela. Itens em {run / 'closing.json'}; esperando {choice} ...", flush=True)
    a.rec.mark("cut", "start")
    deadline = time.time() + wait_minutes * 60
    while not choice.exists():
        if time.time() > deadline:
            raise SystemExit("Sem correction.json: gravação interrompida.")
        page.wait_for_timeout(1000)
    a.rec.mark("cut", "end")
    pick = json.loads(choice.read_text(encoding="utf-8"))
    if pick.get("discard"):
        raise SystemExit("Gravação descartada no fechamento.")
    a.rec.caption(CAPTIONS["correct"])
    edit = page.locator(f'[data-c-edit="{pick["key"]}"]')
    a.point(edit.locator("xpath=ancestor::li").locator("p").first, dx=0.3)
    a.pause(1.6)
    a.click(edit, after=0.4)
    a.click(page.locator(f'form[data-c="{pick["key"]}"] textarea'), after=0.2)
    a.rec.caption(CAPTIONS["remember"])
    a.type(pick["text"])
    a.pause(0.6)
    a.click(page.get_by_role("button", name="Save correction"), after=0.4)
    page.wait_for_selector("text=Your correction:", timeout=30_000)
    a.point(page.get_by_text("Your correction:").first, dx=0.2)
    a.pause(3.0)


def scene_memory(a: Actor, page: Page) -> None:
    a.rec.caption(CAPTIONS["memory"])
    a.click(page.locator("header nav").get_by_role("button", name="Memory"), after=0.2)
    page.wait_for_selector('[role="table"]', timeout=30_000)
    a.pause(1.2)
    a.point(page.locator('[data-m="row"]', has_text=TOPIC), dx=0.15)
    a.pause(2.4)
    a.rec.caption(CAPTIONS["aided"])
    a.point(page.get_by_text("Practiced with help").first, dx=0.5)
    a.pause(3.4)
    a.rec.caption(CAPTIONS["demonstrated"])
    a.click(page.get_by_text("How the states are defined").first, after=0.6, dx=0.2)
    a.point(page.get_by_text("right on the first try, without a hint").first, dx=0.4)
    a.pause(4.6)


def scene_library(a: Actor, page: Page) -> None:
    a.rec.caption(CAPTIONS["library"])
    a.click(page.locator("header nav").get_by_role("button", name="Library"), after=0.2)
    card = page.locator("#lib-ldb .card")
    card.wait_for(timeout=30_000)
    a.pause(1.0)
    a.point(card.locator("h2"), dx=0.3)
    a.pause(4.4)
    a.rec.caption(CAPTIONS["books"])
    a.reveal(card.locator("ul li").first, top=0.25)
    for li in card.locator(":scope > ul > li").all()[:3]:
        a.point(li.locator("p").first, dx=0.35)
        a.pause(1.4)
    a.pause(1.8)


def scene_terminal(a: Actor, page: Page) -> None:
    page.set_content(TERMINAL_HTML)
    page.evaluate("document.fonts.ready")
    a.move(WIDTH + 40, HEIGHT + 40)  # o cursor sai de cena
    a.rec.caption(CAPTIONS["install"])
    page.evaluate("window.__clone()")
    a.pause(1.6)
    a.rec.caption(CAPTIONS["platforms"])
    page.evaluate("window.__start()")
    page.evaluate("document.getElementById('end').classList.add('on')")
    a.rec.caption(CAPTIONS["cta"])
    a.pause(5.0)


# ------------------------------------------------------------------ montagem


def timeline(marks: list[tuple[float, str, str]], t0: float):
    """O tempo no vídeo de cada instante da gravação: esperas aceleradas e cortes encolhem."""
    segs, open_ = [], {}
    for t, kind, value in marks:
        if kind not in ("fast", "cut"):
            continue
        if value == "start":
            open_[kind] = t
        elif kind in open_:
            s = open_.pop(kind)
            segs.append((s, t, min(t - s, FAST) if kind == "fast" else 0.0))
    segs.sort()

    def vt(t: float) -> float:
        out = t - t0
        for s, e, target in segs:
            if t <= s:
                break
            if t >= e:
                out -= (e - s) - target
            else:
                out -= (t - s) * (1 - target / (e - s))
                break
        return max(0.0, out)

    return vt


def srt_time(s: float) -> str:
    ms = int(round(s * 1000))
    return f"{ms // 3_600_000:02d}:{ms // 60_000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def wrap(text: str, width: int = 62) -> str:
    lines, cur = [], ""
    for w in text.split():
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    return "\n".join(lines + [cur])


def ffmpeg(*args: str, cwd: Path) -> None:
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], cwd=cwd, check=True)


def assemble(run: Path, rec: Recorder, t_end: float) -> None:
    """Põe cada quadro no tempo do vídeo (frames.json) e escreve as legendas (isogloss.srt)."""
    vt = timeline(rec.marks, rec.frames[0][0])
    total = vt(t_end)
    placed = [(round(vt(t), 4), name) for t, name in rec.frames]
    (run / "frames.json").write_text(json.dumps({"total": total, "frames": placed}), encoding="utf-8")
    caps = [(vt(t), v) for t, kind, v in rec.marks if kind == "caption"]
    srt, n = [], 0
    for i, (start, text) in enumerate(caps):
        end = caps[i + 1][0] if i + 1 < len(caps) else total
        if text and end - start > 0.5:
            n += 1
            srt.append(f"{n}\n{srt_time(start)} --> {srt_time(end - 0.15)}\n{wrap(text)}\n")
    (run / "isogloss.srt").write_text("\n".join(srt), encoding="utf-8")
    encode(run)


H264 = ("-c:v", "libx264", "-preset", "slow", "-crf", "17", "-pix_fmt", "yuv420p", "-movflags", "+faststart")


def encode(run: Path) -> None:
    """Os vídeos, a 30 quadros por segundo exatos: cada quadro do vídeo repete o último quadro
    gravado até aquele instante (o concat do ffmpeg, com uma duração por quadro, ia atrasando)."""
    data = json.loads((run / "frames.json").read_text(encoding="utf-8"))
    total, placed = data["total"], data["frames"]
    fade = f"fade=t=in:st=0:d=0.6,fade=t=out:st={max(0.0, total - 0.9):.2f}:d=0.9"
    proc = subprocess.Popen(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "image2pipe", "-framerate", str(FPS),
         "-c:v", "mjpeg", "-i", "-",
         "-vf", f"scale=1920:1080:flags=lanczos:in_range=pc:out_range=tv,{fade}", *H264, "isogloss.mp4"],
        cwd=run, stdin=subprocess.PIPE,
    )  # fmt: skip
    j, name, data_ = 0, None, b""
    for k in range(int(total * FPS)):
        while j + 1 < len(placed) and placed[j + 1][0] <= k / FPS:
            j += 1
        if placed[j][1] != name:
            name = placed[j][1]
            data_ = (run / "frames" / name).read_bytes()
        proc.stdin.write(data_)
    proc.stdin.close()
    if proc.wait():
        raise SystemExit("O ffmpeg falhou ao montar o vídeo.")
    style = (
        "FontName=Segoe UI,FontSize=11,PrimaryColour=&H00FFFFFF,OutlineColour=&H40181C20,"
        "BorderStyle=3,Outline=4,Shadow=0,MarginV=16,MarginL=60,MarginR=60"
    )
    ffmpeg("-i", "isogloss.mp4", "-vf", f"subtitles=isogloss.srt:force_style='{style}'", *H264, "isogloss-captions.mp4", cwd=run)
    print(f"Vídeo: {total:.1f}s, {len(placed)} quadros gravados.")


# ------------------------------------------------------------------ servidor


def copy_db(src: Path, dst: Path) -> None:
    s, d = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True), sqlite3.connect(dst)
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()


def answers(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url}api/health", timeout=1) as r:
            return bool(json.loads(r.read()).get("ok"))
    except (OSError, ValueError):
        return False


def stop_server(proc: subprocess.Popen) -> None:
    """No Windows, o uv deixaria o servidor (o processo filho) no ar: encerra a árvore toda."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, check=False)
    else:
        proc.terminate()
    proc.wait(timeout=15)


def start_server(run: Path, base: Path, port: int) -> subprocess.Popen:
    url = f"http://127.0.0.1:{port}/"
    if answers(url):
        raise SystemExit(f"Já há um Isogloss em {url}: feche-o ou use --port.")
    copy_db(base, run / "atlas.db")
    vectors = base.with_name(base.stem.replace("base", "base-vectors") + ".sqlite")
    if vectors.exists():
        copy_db(vectors, run / "vectors.sqlite")
    library = VIDEO / "library"
    library.mkdir(parents=True, exist_ok=True)
    # caminhos relativos ao projeto: o uv separa a lista de --env-file nos espaços
    rel = lambda p: p.relative_to(ROOT).as_posix()  # noqa: E731
    env_file = run / "run.env"
    env_file.write_text(
        f"ATLAS_DB_PATH={rel(run / 'atlas.db')}\nATLAS_LIBRARY_ROOT={rel(library)}\nATLAS_RULES_FILE={rel(run / 'none.toml')}\n",
        encoding="utf-8",
    )
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    log = open(run / "server.log", "w", encoding="utf-8")  # noqa: SIM115 - fica aberto com o servidor
    proc = subprocess.Popen(
        ["uv", "run", "--directory", "server", "--env-file", f"../{rel(env_file)}", "isogloss", "serve", "--port", str(port)],
        cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
    )  # fmt: skip
    for _ in range(240):
        if answers(url):
            return proc
        if proc.poll() is not None:
            raise SystemExit(f"O servidor não subiu; veja {run / 'server.log'}")
        time.sleep(0.5)
    stop_server(proc)
    raise SystemExit("O servidor não respondeu em 2 minutos.")


def main() -> None:
    ap = argparse.ArgumentParser(description="Grava o vídeo de lançamento (docs/launch/video.md).")
    ap.add_argument("--base", type=Path, default=VIDEO / "base.db", help="o banco do vídeo, que não muda")
    ap.add_argument("--port", type=int, default=8021)
    ap.add_argument("--no-correction", action="store_true", help="não para no fechamento para corrigir o tutor")
    ap.add_argument("--wait", type=float, default=20, help="minutos de espera pelo correction.json")
    ap.add_argument("--encode", type=Path, metavar="PASTA", help="só monta de novo os vídeos de uma gravação")
    args = ap.parse_args()
    if args.encode:
        return encode(args.encode)
    if not args.base.exists():
        raise SystemExit(f"Falta {args.base}: prepare o banco do vídeo (docs/launch/video.md).")
    run = VIDEO / "out" / datetime.now().strftime("%Y%m%d-%H%M%S")
    run.mkdir(parents=True)
    print(f"Gravação em {run}", flush=True)
    server = start_server(run, args.base, args.port)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            ctx = browser.new_context(
                viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=SCALE,
                color_scheme="light", locale="en-US",
            )  # fmt: skip
            ctx.add_init_script(OVERLAY_JS)
            page = ctx.new_page()
            rec = Recorder(page, run / "frames")
            a = Actor(page, rec)
            page.set_content(TITLE_HTML)
            page.evaluate("document.fonts.ready")
            rec.start()
            page.evaluate("document.body.animate([{opacity: 0.99}, {opacity: 1}], {duration: 300})")
            a.pause(4.0)  # o título tem três linhas para ler
            try:
                scene_today(a, page, f"http://127.0.0.1:{args.port}/")
                scene_topic(a, page)
                scene_investigation(a, page)
                scene_closing(a, page, run, not args.no_correction, args.wait)
                scene_memory(a, page)
                scene_library(a, page)
                scene_terminal(a, page)
            except Exception:
                page.screenshot(path=str(run / "failed.png"))
                raise
            finally:
                t_end = time.time()
                rec.stop()
                (run / "marks.json").write_text(json.dumps(rec.marks, ensure_ascii=False, indent=1), encoding="utf-8")
            browser.close()
    finally:
        stop_server(server)
    assemble(run, rec, t_end)
    for name in ("isogloss.mp4", "isogloss-captions.mp4", "isogloss.srt"):
        print(run / name)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
