# Your resume

The resume everything else is built from: pasted text (`resume.txt`), plus optional PDF (`resume.pdf`, its look is copied) and Word file (`resume_template.docx`, filled in instead of a PDF).

## Sub-features

- Paste or edit the text, then **Save resume**.
- Upload a PDF: if the text box is empty, the text is read from the PDF. A scanned PDF with no text gives a clear error.
- Upload a Word file: same, and the look step offers "My Word file".
- Letter-spaced PDF text ("P o w e r  B I") is joined back up when saved.

## How to get to it (user POV)

1. **1. Setup** tab → **Your resume** in the step list.
2. Paste the text into the big box, or pick a file.
3. Press **Save resume** and look for the "saved" message.

## Driving it with drive.py

Journey `resume`: opens the step, appends a marker line to the text, presses `#save-resume`, then checks three things: the toast, `$RUN/data/resume.txt`, and the text box after a reload.

File inputs are `#resume-pdf` and `#resume-docx` (`page.set_input_files`). `tests/fixtures/styled_resume.pdf` and `tests/fixtures/word_resume.docx` are real files to upload.

## Gotchas

- **The save response returns the text.** The page shows that returned text, so a save can look right on screen while the file holds something else. Always read `resume.txt`.
- **Uploading a PDF with text in the box keeps the typed text.** The PDF is only read when the box is empty (`text_from` in the response says which happened).
