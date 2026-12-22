# Optional extras

Three things that make letters and form answers sound like you:
- a writing sample (`writing_sample.txt`, its voice only);
- true stories from your jobs (`stories.json`), used for cover letters and "tell us about a time" questions;
- saved screening answers (from the answer bank), each of which can be deleted.

## Sub-features

- **Writing sample.** Fill `#writing-sample`, then press `#save-writing`. `#writing-state` then says "Cover letters follow this voice."
- **Stories.** **Add a story** (`#add-story`) appends a `.story` row (`.story-role`, `.story-question`, `.story-answer`, Remove). Press **Save stories** (`#save-stories`).
- **Saved answers.** The table is `#answers`, with `#answers-empty` shown when there are none yet.

## How to get to it (user POV)

1. **1. Setup** → **Optional extras**, or **Next** from Resume look.
2. Paste writing and press **Save**, or add a story and press **Save stories**.

## Driving it with drive.py

Journey `extras`:
1. Saves a writing sample, and checks the toast and `writing_sample.txt`.
2. Adds one story and saves it.
3. Checks the toast and `stories.json`.
4. Reloads, and checks the story is listed again.

## Gotchas

- **The seed starts with no writing sample, stories or saved answers.** The answers table stays empty: answers are only saved while applying.
