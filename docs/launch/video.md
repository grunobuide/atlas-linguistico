# Launch video: script

A video of 2 to 3 minutes showing one real session. It uses **only the open collection (Language-DB-V1)**: no personal library, no book covers, no folder names from another computer.

## Before recording

1. **Use a database of its own**, with only the open collection. It is the `atlas-api-demo` configuration in `.claude/launch.json`. To make one from scratch:
   ```bash
   mkdir -p data/video/library
   printf 'ATLAS_DB_PATH=data/video/atlas.db\nATLAS_LIBRARY_ROOT=data/video/library\nATLAS_RULES_FILE=data/video/none.toml\n' > data/video/video.env
   uv run --directory server --env-file ../data/video/video.env isogloss start --port 8020
   ```
   The setup assistant then opens. Skip "Your books", and build the open collection.
2. **Interface in English.** Use a tutor that answers quickly. The recommended local model works, but a cloud model gives better glosses, writes hints that do not give the answer away, and keeps the video short. Whatever you use, say it on screen.
3. **Build the topic beforehand** (for example "broken plural" in Arabic) and look at its examples. If one is wrong, set it aside with the button, or build the topic again. Do not cut a bad example out in editing: the video should show what the app really does.
4. Use a browser window at 1440 × 900 with no bookmarks bar and no other tabs, and record in the light theme. Hide notifications.

## Recording it automatically

[`record_video.py`](record_video.py) plays the shots below by itself in a headless Edge and records them frame by frame. It types and clicks at a human pace, and the tutor's answers come live from the model saved in the database. Waits for the tutor are sped up in the video, with a notice on screen. You need [ffmpeg](https://ffmpeg.org) and Edge.

1. **Prepare `data/video/base.db` once.** Copy a database that has only the open collection, build the topic ("broken plural" in Arabic) and check its examples (step 3 above). The script never changes this file: each recording runs on a copy. If there is a `data/video/base-vectors.sqlite`, it is copied too.
2. **Record:**
   ```bash
   uv run --no-project --with playwright python docs/launch/record_video.py
   ```
   In the closing, the script stops before correcting the tutor. It writes the items of the wrap-up to `closing.json` and waits for a `correction.json` next to it, for example `{"key": "introduced:1", "text": "…"}`. Read the wrap-up and correct something the tutor really got wrong. The wait is cut from the video. With `--no-correction`, the scene only shows the button.
3. **Results** go to `data/video/out/<date-time>/`:
   - `isogloss.mp4`, for narrating over it;
   - `isogloss-captions.mp4`, with the narration as captions;
   - `isogloss.srt`, the captions on their own.

   Watch the video before publishing. A run with a wrong answer from the tutor is recorded again, not edited.

## Shots

| Time | Screen | What happens | Narration (or caption) |
| --- | --- | --- | --- |
| 0:00–0:12 | Today | The sentence "I have 10 min for Arabic and I want to explore" is filled in. A suggestion appears with its reason. | "Isogloss is a study environment for people who like to know why a language works the way it does." |
| 0:12–0:35 | Topic "Broken plural" | Scroll through the tutor's summary (◇) and the verified examples (■). Click an example's page chip ("p. 2"): the reader opens on the Wikipedia article, with the licence. (The chip beside it, with the source and licence, opens the original in a new tab.) | "The tutor proposes. Isogloss keeps an example only if it is on the page, and it shows you where it came from." |
| 0:35–1:30 | Investigation | Answer the first steps for real: describe what changes between singular and plural, write a hypothesis, then make a prediction about a new form. Open one hint. | "You look at the data, write your own rule and test it. Hints are there when you ask, and they are counted." |
| 1:30–1:55 | Closing | Show "You formulated", with a quote from the answer, and "Presented, not yet formulated by you". Correct one item. | "At the end you get a record of what *you* said, not a score." |
| 1:55–2:15 | Memory | Show the evidence table and the state of the topic ("practised with help"). | "Memory is made of evidence: demonstrated means three examples right on the first try, without hints." |
| 2:15–2:35 | Library | Show the Language-DB-V1 card with its sources and licences. Mention that your own books can be added and stay on your computer. | "It starts with an open collection. Your own books, if you add them, never leave your computer." |
| 2:35–2:50 | Terminal | `uv run --directory server isogloss start` | "Open source, one command. Link in the description." |

## Checklist before publishing

- [ ] No window, tab, file name or path from the personal library appears in any frame, including the terminal and the browser history drop-down.
- [ ] Every example on screen comes from Language-DB-V1, and its source chip is visible at least once.
- [ ] The tutor's model is named in the description.
- [ ] The description credits the sources: Wikipedia (CC BY-SA 4.0), Tatoeba (CC BY 2.0 FR), Universal Dependencies (CC BY-SA).
