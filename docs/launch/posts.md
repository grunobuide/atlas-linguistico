# Launch posts: drafts

Drafts only, to be put in your own words (the first person here is a placeholder). Each community has its own rules on self-promotion, so read them before posting. Post as yourself, answer the comments, and do not post everywhere on the same day.

## Show HN

**Title:** Show HN: Isogloss – learn languages like a linguist, with an AI tutor whose examples are checked

**Text:**

Linguists learn a language by collecting examples, guessing the rule and testing the guess on new forms. Language apps don't work like that, and a chatbot gives fluent explanations with examples you can't trust.

Isogloss is a local, open-source study environment built around that loop. You pick a phenomenon (say, the Arabic broken plural, or verb-second word order in Norwegian), and a tutor walks you through the data Socratically. The rule of the project is that the model proposes and the code checks:

- An example is kept only if its form is found on a source page. It cites the source: a page of your own book, or an item of an open collection with its author and licence. It also tries to set aside examples of a neighbouring phenomenon (a sound plural on a broken-plural page), and says why. It doesn't catch everything yet, and that's one of the places I'd most like help.
- When you predict new forms, the code checks them against the source, not the model. A hint that contains a form you are asked to predict is dropped before you see it.
- Glosses, translations and summaries from the model are always marked as unverified.
- "Memory" is a list of evidence from your own answers (presented → practised with help → demonstrated → remembered after an interval), with FSRS for review. It has no points or streaks.

It runs on your computer. FastAPI and SQLite, plain ES modules, and `uv run … isogloss start` installs everything. The tutor can be Ollama (a 9B model works without a GPU), Claude, Gemini or any OpenAI-compatible server. Your own PDFs and course audio can be added. They are catalogued, OCR'd with a local vision model and linked to their recordings, and never leave the machine. For everyone else it ships with Language-DB-V1, a small open collection (Wikipedia grammar articles, Tatoeba, Universal Dependencies) downloaded with pinned checksums.

It's early: Arabic and Norwegian are the pilot languages, and the interface is in English, Portuguese and Spanish. The things I would most like to hear about are where the checks fail and what a linguist would want next.

<link>

## r/languagelearning

**Title:** I built a free, open-source tool for learning grammar "like a linguist": you form the rules yourself, and every example is checked against a real source

**Text:**

Hi all. Some of us learn best by looking at real examples and working out the pattern ourselves, rather than memorising a rule first. I built a tool for that and I'm sharing it in case it is useful to others here.

- You choose something you want to understand ("Arabic broken plurals", "why the verb comes second in Norwegian").
- The app gathers examples from real texts. It is strict: an example only stays if it really appears in the source, and the source is always shown.
- An AI tutor asks you questions instead of lecturing: what do you notice, what's your rule, what would you predict for this new word?
- At the end you get a short record of what you worked out yourself, and spaced review based on what you've actually shown you can do. It has no streaks or points.

It's free, runs on your own computer, and works with a free local AI model or an API key. It comes with an open collection of sentences and grammar articles for Arabic and Norwegian, and you can add your own books for other languages.

It's an early version. I'd really like feedback, especially from people studying Arabic or Norwegian. <link>

(Check the subreddit's rules on self-promotion first. Some weeks only allow it in a pinned thread.)

## Linguist and polyglot communities

**Short version (forum, Discord, Mastodon):**

Isogloss: an open-source study environment for learning a language the way we analyse one. You investigate a phenomenon from attested examples, form and test hypotheses with a Socratic AI tutor, and every example is checked against its source and cited (Leipzig glosses, unverified model output marked as such). It runs locally and ships with an open collection (Wikipedia, Tatoeba, UD). Pilot languages are Arabic and Norwegian. Feedback very welcome, especially on the checks and on what's missing for other languages. <link>

Where to post: the forums and chats you already take part in (a linguistics department list, polyglot Discord servers, the Mastodon #linguistics tag). Ask the moderators first where a project announcement is welcome.
