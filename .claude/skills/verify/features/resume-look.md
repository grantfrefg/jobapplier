# Resume look

How tailored resumes look as PDFs: layout, colour, length, tagline, tools line, and work rights in the header. Stored as `RESUME_*` and `SHOW_WORK_RIGHTS` lines in `.env` via `POST /api/settings`.

## Sub-features

- **No Save button.** Every change saves at once. `#look-saved` says "In use: …", then "✓ Saved." after a change, and a toast confirms it.
- **Layout thumbnails.** `#look-thumbs` holds one preview per layout. Clicking one opens it full size, where "Use this layout" picks it.
- **The live preview.** `#look-preview` is an iframe of `/api/resume-preview`: the newest file in `tailored_resumes/` (not a cover letter), else a sample built from the profile.
- **Layouts that need a file.** "Match my resume" needs a resume PDF, and "My Word file" needs a .docx. Without one, `#look-note` explains, and the colour picker hides for both.
- **Next.** **Next: Optional extras** (`#step-next`) moves on. This step autosaves, so it never asks about unsaved changes. A tester once reported Next doing nothing here.

## How to get to it (user POV)

1. **1. Setup** → **Resume look**.
2. Pick a layout or colour.
3. Look for the green "Saved" line and the preview updating.
4. Press **Next: Optional extras**.

## Driving it with drive.py

Journey `look`:
1. Checks the "In use" line.
2. Selects Teal in `#look-accent`.
3. Checks the toast, `RESUME_ACCENT=teal` in `$RUN/data/.env`, and "Saved … teal" in `#look-saved`.
4. Checks the preview shows the seeded resume's name (PRIYA RAMAN), not the sample's.
5. Clicks `#step-next`, and checks that the Optional extras panel is active.

## Gotchas

- **The preview reads `tailored_resumes/`.** It reads `config.TAILORED_DIR` (`tailored_resumes/`), not `tailored/`. A seed that writes elsewhere silently shows the sample person (Jane Morgan) instead.
- **The preview is an iframe.** Read it with `page.frame_locator("#look-preview")`, after waiting for its body to have text.
