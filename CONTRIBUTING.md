# Contributing to Isogloss

Thank you for taking the time. Isogloss is a small project. Ask before starting anything large, so that nobody's work is wasted.

## Feedback first

The most useful contribution right now is an account of how you study and where Isogloss got in the way. Use [Discussions](../../discussions) for ideas and questions. Use [Issues](../../issues) for bugs, with the steps that reproduce them.

Please never attach material from your own library (pages, scans, recordings) to an issue. If you need to show a problem with a book, describe it, or reproduce it with the open collection (Language-DB-V1) or with a file you made yourself.

## Code

- **Server:** `server/`, Python 3.11+, FastAPI and SQLite. Run the tests with `uv run --directory server pytest`. Test fixtures use invented collection and book names, and `server/tests/rules.toml` holds the catalogue rules for them.
- **Interface:** `atlas-linguistico-pessoal/`, plain ES modules with Tailwind. Every visible phrase goes through `t()` or `tn()`, with an English message id. Add the Portuguese and Spanish translations to `src/i18n/pt.js` and `src/i18n/es.js`, then run `npm run i18n` to check them.
- **Server messages** use Portuguese message ids, with translations in `server/atlas/locales/en.json` and `es.json`. The tests check that every message has a translation.
- **Checks on GitHub:** every pull request runs the server tests on Linux, macOS and Windows (and on Python 3.11, the oldest supported), plus the translation check (`.github/workflows/tests.yml`). The tests need no model, no library and no network. The course-audio tests need `bsdtar` and `ffmpeg`, and are skipped (with the reason) where these are missing; on Linux, CI installs them.
- **The principle that matters most:** the model proposes and the code checks. A feature that shows the student something from a model must either check it against a source or mark it as the tutor's.
- Comments and the detailed guide are in Portuguese for now. English is welcome in new code.

## Content

Language-DB-V1 accepts only open sources whose licence allows redistribution. Each item must carry its licence and attribution, and each source must be pinned in `server/atlas/ldb/lock.json`. Material that is copyrighted or of unclear origin cannot go into the repository, the tests, screenshots or demos.

## Licence

By contributing, you agree that your contribution is licensed under the GNU Affero General Public License v3.0 or later, like the rest of Isogloss.
