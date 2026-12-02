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

The narration is said in the second person, in a light and confident tone, and each sentence explains what is happening on screen at that moment. In the automatic recording, each sentence is a caption that starts with the action it describes (`CAPTIONS` in the script).

| Time | Screen | What happens | Narration (or captions) |
| --- | --- | --- | --- |
| 0:00–0:06 | Title | "Isogloss · Learn languages the way a linguist does." | (none: the title card speaks) |
| 0:06–0:18 | Today | 10 min, Arabic, "explore" are chosen. A suggestion appears with its reason ("Why this"). | "Tell Isogloss how much time you have today and what you feel like doing." "It suggests what to study next, and tells you why." |
| 0:18–0:45 | Topic "Broken plural" | The tutor's summary (◇, not verified), then the verified examples. Click an example's page chip: the reader opens on the Wikipedia article and scrolls down to the credits and licence. | "Open a topic: Arabic broken plurals, built from real grammar sources." "The AI tutor writes the summary, and it is clearly labeled as unverified." "Below it, only verified examples: each one was found on a real source page." "One click opens the original page, right in the app." "Every source is credited with its authors and license, so you always know where an example comes from." |
| 0:45–1:38 | Investigation | Step 1: look at the data and write a hypothesis; the tutor answers. Open a hint. Step 2: predict two plurals; the tutor answers, and the forms from the book appear. | "Now the fun part. Instead of memorizing a rule, you discover it in real data." "Compare singulars and plurals, and describe the pattern in your own words." "No multiple choice: you write your own hypothesis, the way a linguist would." "The AI tutor reads your hypothesis and responds to your reasoning, not just the answer." "Stuck? Ask for a hint. It's there when you need it, and your record notes that you used it." "Then put your rule to the test: predict the plurals of words you haven't seen yet." "Your predictions are checked against the book itself, not against the AI's opinion." "The book confirms one prediction and corrects the other." |
| 1:38–2:10 | Closing | "You formulated", with a quote from the answer; "Presented, not yet formulated by you"; one item is corrected. | "At the end, no score: a record of what you actually figured out." "First: the rules you worked out yourself, quoted from your answers." "Then: what the tutor showed you that you haven't put into words yet." "Spot a mistake by the tutor? Correct it right there." "Your correction is saved, and the tutor takes it into account in your next sessions on this topic." |
| 2:10–2:28 | Memory | The evidence table, the state of the topic ("practiced with help") and how the states are defined. | "Memory shows what you really know, topic by topic, backed by your own answers." "This topic is “practiced with help”: worked on, but not yet on your own." "To reach “demonstrated”, you need three examples right on the first try, without a hint." |
| 2:28–2:45 | Library | The Language-DB-V1 card with its sources and licences. | "Isogloss comes with a free, openly licensed collection: Wikipedia, Tatoeba and Universal Dependencies." "Want more? Add your own books. Your library stays on your computer." |
| 2:45–3:02 | Terminal, then the end card | `git clone …` and `uv run --directory server isogloss start`; the end card with the address and the licences. | "Free and open source. Get the code, then start it with a single command." "It runs on Windows, macOS and Linux, with a local model or the cloud model you choose." "Try it free. The link is in the description." |

## Checklist before publishing

- [ ] No window, tab, file name or path from the personal library appears in any frame, including the terminal and the browser history drop-down.
- [ ] Every example on screen comes from Language-DB-V1, and its source chip is visible at least once.
- [ ] The tutor's model is named in the description.
- [ ] The description credits the sources: Wikipedia (CC BY-SA 4.0), Tatoeba (CC BY 2.0 FR), Universal Dependencies (CC BY-SA).
