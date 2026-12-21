# Your profile

Contact details, work rights (visa, student course end), availability, salary, EEO answers: the answers forms are filled with and the facts scoring uses. Saved to `profile.json`.

## Sub-features

- Fields render from `profile_template.json`. Each input has `data-path="section.key"`.
- Saving works with contact fields missing (the toast names what's still needed). Applying refuses until name, email and phone are set.
- Editing marks the step "unsaved" in the step list. Leaving the step then asks for confirmation.
- Setting the work permit to a student visa updates the Job search step's student hint at once.

## How to get to it (user POV)

1. **1. Setup** → **Your profile**.
2. Change a field.
3. Press **Save profile** (also at the bottom of the form) and look for "Profile saved".

## Driving it with drive.py

Journey `profile`: fills `#profile-form [data-path="personal.phone"]`, checks the step shows `.step-unsaved`, then presses `#save-profile`. It then checks the toast, `$RUN/data/profile.json`, and that the unsaved mark is gone.

## Gotchas

- **Two step lists share these fields.** The Industry and skills step uses `#skills-slot [data-path]` inputs, and they are saved by the same `saveProfile`. A change there needs both steps checked.
- **Select fields take option values.** Selects (`work_authorization.work_permit_type`, etc.) need `select_option` with the exact option text from `profile_options.py`.
