# Prompt para o Claude Design

Para a Fase 18 do [roadmap](../../ROADMAP.md). Cole o texto abaixo no Claude Design e anexe 5 ou 6 capturas das telas atuais: Home, leitura com o ditado e os pontos da lição, investigação, balanço, mapa de aprendizagem e um percurso. As capturas não podem mostrar conteúdo da biblioteca pessoal se forem para fora.

```text
I'm designing the next visual iteration of "Atlas" (working name), a self-directed language-learning web app for linguists, polyglots and curious adult learners. A functional MVP exists; screenshots attached. Please explore UX/visual improvements.

PRODUCT PRINCIPLES (non-negotiable)
- Curiosity and discovery over gamification: no streaks, points, XP, badges, leaderboards, mascots or productivity dashboards.
- Start a session in a few clicks; short sessions (5, 10 or 20 min).
- Evidence-based memory: the app distinguishes content "presented", "practiced with help", "demonstrated independently" and "retrieved after an interval", and shows which sessions support each state. No single global level.
- Traceability: every linguistic example comes from a source the learner can open (a page of their own book, or an item of the open "Language-DB-V1" collection, with its license). The AI proposes, code verifies; unverified AI content (translations, glosses, summaries) is labelled as the tutor's.
- One interaction at a time, optional hints, gradual reveal of data.

CURRENT LOOK
Neutral editorial: paper-like background, serif headings, one accent color, hairline borders, Tailwind CSS + vanilla JS. Clean but generic, and dense screens lack hierarchy.

DIRECTION
An atlas, a research notebook and an academic library, contemporary rather than antique. Calm, scholarly, inviting. Discreet colors with one accent used sparingly. Highly legible type, generous space for language examples.

KEY DESIGN PROBLEM
Make these content types instantly distinguishable without visual noise:
1. target-language data (forms, sentences, dialogues), often in non-Latin scripts;
2. transliteration;
3. glosses: from the source (verified) vs from the tutor (unverified);
4. translations (tutor);
5. tutor explanations and feedback;
6. the learner's own answers;
7. verification marks: word-level "correct / almost (accent or one letter) / missing" in dictation and read-aloud; examples "set aside by the check, with reason";
8. sources (book or collection item + page or ID + license) and audio (play per line, per text).

CONSTRAINTS
- Multiple scripts: Latin, Arabic (RTL), Cyrillic, and more. Right-to-left text inside left-to-right layouts; script-specific fonts and line heights (e.g. Noto Naskh Arabic).
- UI in English by default, with Portuguese and Spanish (allow ~30% text expansion).
- Responsive: reading and dictation must work well on a phone.
- Light and dark themes; WCAG AA contrast; full keyboard use and visible focus.
- Must stay implementable in Tailwind + vanilla JS (no heavy component frameworks).

SCREENS
1. Home / session setup: language (or "Surprise me"), mode (exploration / progressive / either), duration, optional topic in natural language → one recommended activity with "why" and time, plus "another suggestion".
2. Reading session (main progressive screen): lesson texts with tap-a-word gloss panel, tap-line-number translation, ▶ per line and "listen to the whole text" with track/time, dictation mode (hear a line, type it, word-level marking, focus moves to the next line), read-aloud mode (mic recording per line, recognized/similar/unrecognized words), "Lesson points" section (grammar / usage / pronunciation, each with the book's heading, page link, examples, and "Investigate this point" → becomes an exploration topic), then a step card (gist, comprehension questions with hints, short writing).
3. Investigation session (main exploration screen): data presented gradually, hypothesis field, optional hints, tutor feedback, prediction test, synthesis, source citations, discreet step indicator, pause / resume / end.
4. Session closing: what was worked on; what you formulated (with a quote of your own words); presented but not yet formulated by you; observed difficulties; suggested next activity; "correct the tutor" on every item. No global scores.
5. Memory & learning map: topics and skills by the 4 evidence states, with the supporting sessions.
6. Language profile: goals/interests, observed skills (analysis, forms, listening incl. dictation, reading/writing, speaking), topics, paths, session history, sources.
7. Paths: a course path (lessons, read status, lesson points, vocabulary practice) and a topic-based path (base → topic → extension steps, each verified in the sources).
8. Topic page: verified examples with source, examples set aside by the check (with reason, "belongs to the topic" to restore), audio where found.
9. Sources / library: the open "Language-DB-V1" collection (sources, licenses, attribution) and the learner's private library, which stays on their machine; processing states (pending, processing, ready, needs OCR).
10. Knowledge map (a "skill tree" without gamification; designed now, built later): nodes are linguistic phenomena (exploration topics), lesson points and skills (analysis, forms, listening, reading/writing, speaking); edges are prerequisites the app already knows (a topic path's base → topic → extension steps, lesson order, the points of each lesson). Each node shows its evidence state (the same 4 states) and opens the sessions that support it. Nothing is locked, nothing is scored: the learner can start anywhere, and the map shows explored territory and what is nearby — like an atlas, not a game board. It must stay readable with hundreds of nodes (zoom, focus on one language or path, a list fallback on mobile).

COMPONENTS
Linguistic datum (form, transliteration, gloss, translation, source); source chip (book page or Language-DB-V1 item with license); evidence-state badge; background-job line (queued behind X / running stage / cancel / done / error); audio play button with playing state; word-marking tokens; verified vs unverified marker; hint disclosure; knowledge-map node and edge; empty, loading and error states.

DELIVERABLES
1. Two or three distinct visual directions (moodboard level), each with a one-line rationale.
2. One refined direction: design tokens (color incl. dark mode, type scale incl. script-specific fonts, spacing, radii), a component sheet, and the screens above on desktop and mobile.
3. Short notes on the main UX decisions and on what you changed from the current MVP and why.
```
