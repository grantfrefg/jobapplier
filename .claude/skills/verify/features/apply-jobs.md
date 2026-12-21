# Apply → job lists

Where tailored jobs wait to be applied to. Views (`#job-view`):
- Ready to apply;
- Ready: no employer account;
- Applied;
- All jobs.

Data: `GET /api/jobs?view=ready|quick|applied|all`.

## Sub-features

- **Low scores are hidden in All jobs.** Untailored jobs scored 1–2 are hidden, with a **Show them** note in `#jobs-low`. Tailored or applied jobs always show.
- **Each row has a More… menu.** It offers skip, redo and cancel. The toolbar's More… (`#jobs-more`) offers check where jobs apply and redo all.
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

## Gotchas

- **Wait for the note after switching views.** The list reloads with no loading state, so wait for `#jobs-low` to have text before counting rows.
- **The seed applies to nothing.** The seed has no applied jobs, so the Applied view is empty. Add `applied_at` in `seed.py` if a journey needs one.
