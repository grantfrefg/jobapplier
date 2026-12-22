# Industry and skills

Your industry (it sets which skill boxes show and how resumes group skills) and your skills by box. They're saved into `profile.json` (`experience.industry`, `skills_boundary.<box>`) by the same save as Your profile.

## Sub-features

- **Industry.** The industry pick sits at the top (`[data-path="experience.industry"]`). Changing it rebuilds the boxes, with examples for that field.
- **Skill boxes.** Each box is `#skills-slot input[data-path^="skills_boundary."]`, a comma-separated list. Boxes from another field have a **remove** link.
- **Saving without contact details.** Save works before name, email or phone are filled in; the toast says what's still needed. A tester was once blocked here by a demand for her contact details.

## How to get to it (user POV)

1. **1. Setup** → **Industry and skills**.
2. Pick an industry, and type skills into the boxes.
3. Press **Save** under the boxes.

## Driving it with drive.py

Journey `skills`:
1. Empties `personal.phone` in `profile.json` and reloads, to recreate the tester's state.
2. Appends "Tableau" to the first skill box.
3. Presses the active panel's `.save-profile`.
4. Checks the toast starts with "Saved" and names the phone, and that `profile.json` has Tableau in that box.

## Gotchas

- **The Save button has no id.** It is `.save-profile`, and there's one per step, so click `.setup-panel.active .save-profile`.
- **One save, two steps.** It sends both this step's fields and Your profile's (`saveProfile`), so a bug in one step's fields can break saving the other.
