# Apply → job lists

Where tailored jobs wait to be applied to. Views (`#job-view`):
- Ready to apply;
- Ready: no employer account;
- Applied;
- All jobs.

Data: `GET /api/jobs?view=ready|quick|applied|all`.

## Sub-features

- **Low scores are hidden in All jobs.** Untailored jobs scored 2 or less are hidden (0 is a title the user chose to skip), with a **Show them** note in `#jobs-low`. Tailored or applied jobs always show.
- **Each row has a More… menu.** Depending on the job it offers Cancel the rewrite, I applied myself, Write new documents, a Run-again step, and Reset. The toolbar's More… (`#jobs-more`) offers Check where each job applies and Write new documents for every job.
- **Narrow screens get cards.** On a phone-width screen the table (`#jobs-table`) becomes cards.
- **Applying isn't driven here.** The Apply button opens a browser on the employer's site, so it isn't driven here.

## How to get to it (user POV)

1. **3. Apply** tab.
2. Pick a view in the first dropdown.

## Driving it with drive.py

Journey `apply`:
1. Checks the rows in `#jobs` against `/api/jobs?view=ready`.
2. Switches `#job-view` to All jobs.
3. Checks the rows equal every job minus the untailored 1–2 scores.

Journey `more`, on the Ready view:
1. Finds the row whose More… menu has **Cancel the rewrite** (the seed's stopped-run job) and chooses it.
2. Checks the toast, and that `/api/jobs?view=ready` no longer shows a job waiting for a rewrite.
3. On the first row, chooses **I applied myself** and clicks OK in the confirmation.
4. Checks the toast, that the job is in `/api/jobs?view=applied`, and that Ready has one row fewer.

## Gotchas

- **Wait for the note after switching views.** The list reloads with no loading state, so wait for `#jobs-low` to have text before counting rows.
- **The seed applies to nothing.** The seed has no applied jobs, so the Applied view is empty until the `more` journey marks one.
- **More… is a select, not a menu.** Choosing an option runs it at once and resets the select. Options depend on the job (`loadJobs` in `app.js`), so pick the row by the option it must have.
- **I applied myself asks first.** It opens a `confirm()`, which `drive.py` dismisses unless `j.accept_dialogs` is set.
