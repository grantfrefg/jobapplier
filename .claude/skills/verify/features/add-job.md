# Find jobs → Add a job you found yourself

A job the person found on their own (SEEK, a careers page) goes in by its link. With the ad's text pasted,
nothing is fetched. SEEK requires the text, because its terms forbid automated access and the app never
opens SEEK pages. Without text (other sites), the Enrich step reads the page like any discovered job. The
job is stored with `strategy = 'added_by_hand'`, then scored and tailored as usual.

## Sub-features

- **The form.** It sits in a collapsed `<details id="add-job">` on the Find tab, with fields `#add-url`, `#add-title`, `#add-company`, `#add-location` and `#add-text`.
- **Add and score it** (`#add-score`). It adds the job, then starts a run of the stages the server returned (`["score"]`, or `["enrich", "score"]` without text). That's about 1 AI request. If another run is going, the job is still added, and the toast says how to score it later.
- **Add only** (`#add-only`). It adds the job without starting anything.
- **Refusals** (`POST /api/jobs/add`):
  - a link that isn't http(s) or a missing title gets a 400;
  - a SEEK link with under 200 characters of text gets a 400 that names SEEK;
  - a link already in the list gets a 409.

## How to get to it (user POV)

1. Open the **2. Find jobs** tab.
2. Open **Add a job you found yourself**.
3. Paste the link and title (and, for SEEK, the whole ad).
4. Press **Add and score it**.

## Driving it with drive.py

Journey `add`:
1. Tries a SEEK link without the ad text and expects the refusal that names SEEK. The 400 is declared in `j.expected_http`, so it isn't counted as a page error.
2. Fills in the company and ad text and presses **Add only**.
3. Checks the "Added" toast, that the job is in `/api/jobs?view=all` with site `seek`, and that the form is cleared.

## Gotchas

- **Never press Add and score it in a journey.** It starts a scoring run with the seed's fake key.
- **The job is unscored at first.** It shows in Apply → All jobs (not hidden: `isLow` needs a score), and appears in Choose jobs to tailor only once scored.
