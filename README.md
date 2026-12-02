# Isogloss

[![Tests](https://github.com/grunobuide/isogloss/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/grunobuide/isogloss/actions/workflows/tests.yml)

**Learn languages the way a linguist does.** Isogloss is a local, open-source study environment. You investigate a phenomenon of the language, such as the Arabic broken plural or Norwegian verb-second word order, using examples from real texts. An AI tutor guides the investigation like a Socratic teacher. Every example it shows has been checked word for word against the page it came from.

![A topic in Isogloss: the tutor's summary, the verified examples with their sources, and the student's evidence](docs/img/topic.png)

*Screenshots and demos use only the open collection, Language-DB-V1.*

*The name: an isogloss is the line a linguistic atlas draws where a feature of a language changes. Isogloss was called Atlas Linguístico until its first public release.*

## Why

Most language apps give you prepared sentences, streaks and points. Linguists learn differently. They gather data, propose a rule, test it against new forms and keep track of what they can actually do. Isogloss is built around that way of working:

- **The model proposes, the code checks.** The tutor picks pages, extracts examples, glosses and explains. Isogloss keeps an example only if its form is on the page, and it cites the source: a book and page, or an item of the open collection with its author and licence. Isogloss also looks for forms of a neighbouring phenomenon (the singular listed next to a plural, a sound plural on a broken-plural page) and sets them aside, with the reason. It does not catch them all, so you can remove or restore any example yourself.
- **Who said what is always visible.** What the tutor proposed (glosses, translations, summaries) is marked as unverified ◇. What came from a source and passed the check is marked ■. What you wrote is shown in your own colour.
- **Memory made of evidence, not points.** Each topic moves through *presented*, *practised with help*, *demonstrated* (three examples right on the first try, without hints) and *remembered after an interval*. The evidence is your own answers, and spaced review uses FSRS. Isogloss has no streaks, levels or global score.
- **Your books stay on your computer.** Point Isogloss at a folder of PDFs, EPUBs and course audio. Isogloss catalogues it, extracts the text (or transcribes scanned pages with a local vision model) and links pages to the course recordings. Nothing is uploaded.

## What you can do

- **Investigate a topic.** Write a phenomenon in your own words ("plurals that change the vowels inside the word"). Isogloss finds the explanations and examples and walks you through observation, hypothesis and prediction. It closes with a record of what *you* formulated and what was only presented to you.
- **Plan a session.** Fill in "I have 10 minutes for … and I want …". Isogloss then proposes what to do (continue, review, practise, read the next lesson, investigate) and says why, without calling a model.
- **Follow a course book lesson by lesson.** Isogloss finds the lessons through the table of contents or the page headings. It copies the texts only when they appear on the page, and it finds the grammar points with their examples. A grammar point can become a topic of its own.
- **Read, listen, dictate and read aloud.** Tap a word to see its gloss. Isogloss finds each line of a lesson in the course recordings and offers dictation from them. Speech is recognised on your computer (faster-whisper), and Isogloss shows you what it heard.
- **See the map.** Topics, course lessons, lesson points and skills are joined by what Isogloss knows leads to what: the steps of a path, the order of the lessons, the points of each lesson. Each node shows its evidence state and what is nearby. Nothing is locked, so you can start anywhere. On a phone the map becomes a list.
- **Search by meaning.** An optional local vector index (bge-m3 through Ollama) finds pages even when the question is in another language. The examples are still checked exactly against the text.
- **Use it in English, Portuguese or Spanish.** The tutor explains and translates in a support language of your choice.

## The open collection: Language-DB-V1

Isogloss works without any books of your own. Language-DB-V1 is a collection built only from open sources, downloaded once (about 70 MB) and checked against pinned SHA-256 sums:

| Source | What it brings | Licence |
| --- | --- | --- |
| Wikipedia (12 grammar articles at fixed revisions) | explanations | CC BY-SA 4.0 |
| Tatoeba (Norwegian Bokmål and Arabic, with English, Portuguese and Spanish translations) | example sentences | CC BY 2.0 FR |
| Universal Dependencies r2.19: Norwegian Bokmål NDT, Arabic PUD | analysed sentences | CC BY-SA 4.0, CC BY-SA 3.0 |

Each example cites the item it came from, for example "Language-DB-V1 · Tatoeba #12345 · author · CC BY 2.0 FR". Arabic and Norwegian are the pilot languages for now. Other languages work with your own books.

## Install and run

You need [git](https://git-scm.com) and [uv](https://docs.astral.sh/uv/getting-started/installation/); uv installs Python by itself. You do not need Node.js or a graphics card.

```bash
git clone https://github.com/grunobuide/isogloss.git && cd isogloss
uv run --directory server isogloss start
```

The first run installs the dependencies, starts the server at http://127.0.0.1:8000 and opens your browser. A setup assistant then takes you through five short steps:

1. **Interface language:** English, Portuguese or Spanish.
2. **Languages to study.** The languages that have open material are listed first.
3. **Tutor.** You can use [Ollama](https://ollama.com/download) on your computer; the assistant finds it and tests it. The recommended model, `qwen3.5:9b-q4_K_M`, is about 6 GB and runs without a GPU, only more slowly. You can also use an API key for Anthropic, Google Gemini or any OpenAI-compatible server, or no model for now. Keys are stored in `server/.env` and never sent back to the browser.
4. **Your books** (optional): a folder on this computer. Isogloss catalogues it in the background.
5. **The open collection:** download and build Language-DB-V1.

Other things you might need:

- **Speech** (listening, dictation, reading aloud) runs on the CPU. Its model (about 1.6 GB) is downloaded the first time you use it. With an NVIDIA card, `uv run --directory server --extra gpu isogloss start` runs it on the GPU.
- **Course audio** inside `.rar` or `.zip` files is read with `bsdtar`. It comes with Windows and macOS; on Linux, install `libarchive-tools`. Cutting audio clips needs [ffmpeg](https://ffmpeg.org).
- **Where things live.** The database, indexes, audio cache and downloaded sources are in `data/`, which is never versioned. Keys are in `server/.env` (see `server/.env.example`).
- **Network.** The server only answers requests addressed to `localhost`. To reach it from another machine, start it with `--host 0.0.0.0` and list the host names in `ATLAS_ALLOWED_HOSTS`.

## Your own library

Isogloss reads PDF, EPUB and DjVu books, and audio in folders or archives. A book's language comes from the first language name in its path ("German Course", "Deutsch Grammatik"). For folders whose names say nothing, write rules in `data/rules.toml`. The example file [`server/atlas/catalog/rules.example.toml`](server/atlas/catalog/rules.example.toml) explains each field. That file describes your library, so it stays on your machine with everything else in `data/`.

The content of your books is for your own study. Isogloss never uploads it. When the tutor is a cloud model, it sees only the pages it is working on, as part of its requests.

## Development

- **Server:** Python with FastAPI and SQLite, in [`server/`](server/). Run the tests with `uv run --directory server pytest`.
- **Interface:** plain ES modules, Tailwind and Vite, in [`atlas-linguistico-pessoal/`](atlas-linguistico-pessoal/). The server serves the source files as they are. To work on the interface with hot reload, run `npm --prefix atlas-linguistico-pessoal run dev`, which listens on port 5173 and passes `/api` to the server. Run `npm run i18n` there to check the translation catalogues.
- **AI providers** live in `server/atlas/ai/`. Mock, Anthropic, Ollama, Gemini and OpenAI-compatible providers share one interface, and keys are read only on the server.
- **Command line:** `isogloss scan`, `isogloss extract`, `isogloss topic new --lang ara "broken plural"`, `isogloss ldb fetch|build|status`, `isogloss vectors index|search|eval` and more. Run `uv run --directory server isogloss --help` for the full list.

The [roadmap](ROADMAP.md) and the detailed [guide](docs/guia.md) are in Portuguese, the language the project started in. The guide describes every part of Isogloss, with the checks each one makes and what they measured. The [semantic search experiment](docs/experiments/busca-semantica.md) is also there.

## Feedback

Isogloss is an early public version. Bug reports, ideas and accounts of how you study are all welcome. Please open an [issue](../../issues) or start a [discussion](../../discussions). See [CONTRIBUTING.md](CONTRIBUTING.md) before sending code.

## Licence

Isogloss is free software under the [GNU Affero General Public License v3.0 or later](LICENSE). It uses PyMuPDF, which is under the same licence. The Language-DB-V1 content keeps the licence of each source, listed above and shown in the app next to every item.
