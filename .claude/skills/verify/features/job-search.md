# Job search settings

What **Find jobs** searches for: country, city, remote, job type, job titles, and titles to skip. Saved as `searches.yaml` (written by `wizard/init.build_search_yaml`).

## Sub-features

- Job type options:
  - Any;
  - Full time;
  - Part time or casual;
  - Student: part time, casual or internship;
  - Contract or temp.
- With a student-visa profile:
  - the hint `#s-student-hint` shows unless the type is already Student;
  - **Use it** (`#s-student-use`) picks Student;
  - the skip-titles placeholder stops suggesting "intern, graduate".
- UK country: shows the Reed key box (`#uk-search`).
- Advanced: edit `searches.yaml` directly (`#searches-yaml`, `#save-yaml`).

## How to get to it (user POV)

1. **1. Setup** → **Job search**.
2. Fill in City and Job titles, and pick a Job type.
3. Press **Save search** and look for "Job search saved".

## Driving it with drive.py

Journey `search`:
1. Picks Full time, and checks that the student hint appears (the seeded profile is on a student visa).
2. Clicks **Use it**.
3. Fills `#s-roles` and presses `#save-searches`.
4. Checks the toast and that `$RUN/data/searches.yaml` has `job_type: "student"` and both titles.

## Gotchas

- **A hand-written `searches.yaml` without `defaults.location` leaves City empty.** Saving then fails with "Add a city or region". The seed uses `build_search_yaml` for this reason.
- **The student hint needs a student visa in the profile.** It only shows when the profile's work permit type contains "student". Seeding `marketing_performance` won't show it.
