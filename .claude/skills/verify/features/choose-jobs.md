# Find jobs → Choose jobs to tailor

Scored jobs that don't have a tailored resume yet, best match first. You tick the ones worth a tailored resume and cover letter. Data: `GET /api/jobs?view=choose` (or `view=skipped`).

## Sub-features

- **Low scores are hidden by default.** Jobs scored 2 or less are hidden (0 is a title the user chose to skip), and the `#choose-low` note offers **Show them** / **Hide them**.
- **Ticking counts jobs.** Ticking a row counts it on **Tailor ticked jobs (N)**. **Skip ticked** moves rows to the Skipped view.
- **Busy jobs are locked.** A job queued to be tailored is locked only while a run that writes documents is going (the task snapshot's `writes`). A stopped run's job says "Waiting to be tailored" and can be ticked or skipped.
- **The run controls sit on the same tab.** The **Run** card above the list (stages, Run a step again) uses the AI and job boards, so it isn't driven here.

## How to get to it (user POV)

1. **2. Find jobs** tab.
2. Scroll to **Choose jobs to tailor**.

## Driving it with drive.py

Journey `choose`:
1. Compares the rows in `#choose-jobs` with `/api/jobs?view=choose`, minus the scores of 2 or less.
2. Checks the hidden count in `#choose-low`.
3. Clicks **Show them** and checks every job is listed.
4. Ticks the first row and checks that `#tailor-chosen` shows "(1)".

## Gotchas

- **Never press Tailor ticked jobs in a journey.** It sends AI requests with the seed's fake key.
- **Tailored jobs don't show here.** The seed's 8–9 jobs are already tailored, so this list only has the 4, 4, 3 rows plus three hidden ones (2, 2, 1).
