# Changelog

All notable changes to this project (jobapplier, a fork of ApplyPilot) are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Entries up to 0.3.0 are from the original ApplyPilot.

## [Unreleased]

## [0.21.0] - 2026-12-25

### Fixed (found in a review of 0.20.1–0.20.9)
- **Tailoring failed on common education lines.** The 0.20.7 check that every university stays on the resume read "University of Sydney 2022 - Present" (and lines with "at", a plain hyphen, or a city after the name) as an institution called "University of Sydney 2022", found it missing, and failed the job after every retry. It now takes just the institution's name and counts it kept when most of its words are there. "Employment history", "Volunteer experience", "Skills & tools" and similar headings now end the education section, so a work line there isn't read as education.
- **The letter-spacing repair could glue normal text together.** A resume with some letter-spaced lines had every line joined ("Managedateamoffive…"), and accented words (Vietnamese, for example) looked letter-spaced. Only letter-spaced lines are joined now, words in any script count, and `resume.txt.bak` keeps the original when the app rewrites it.
- **Remote jobs:** a job a board flags as remote skipped the location check, so a remote job in the United States still reached a Sydney search. It's now checked like "Remote - US". Remote jobs that name no place ("Remote (AEST hours)", "Remote, Full-time", "work with us") are no longer dropped.
- **Codex:** when Codex never used the browser, the dashboard showed "no result" instead of "Codex couldn't use the browser".
- A job waiting to be rewritten showed as "Being tailored" and couldn't be ticked during any run (Discover, Score); only runs that write documents lock it now.
- The Student job type ran LinkedIn's search three times (LinkedIn ignores the job type); it runs once now. The Job type help no longer says LinkedIn is filtered.
- The desktop app could quit while its tab was still open, if the browser froze the background tab for 3 minutes. A tab that's closed says goodbye at once; a tab that just goes quiet now counts as closed after 30 minutes.
- `applypilot dashboard` crashed on any scored job (0.20.9's title change), and scoring log lines could crash on a job with no title.
- The hidden-jobs note said "scored 1–2" but also hid jobs scored 0 (titles you chose to skip); it now says "2 or less".

### Added
- **Add a job you found yourself** (Find jobs): paste a job's link and title, and for SEEK the ad's text, then press **Add and score it**. The job is then tailored and applied to like any other. SEEK pages are never opened by the app (its terms forbid automated access), so a SEEK job needs the ad pasted; from other sites the ad is read for you when it's left empty.

## [0.20.9] - 2026-12-23

### Fixed
- A job with no title could still crash applying, the apply log, prompts and a few CLI and view pages (they read the title directly; tailoring was fixed in 0.20.5). Every place now uses `job_title()`, and a test keeps it that way.

### Added
- Internal: `CLAUDE.md` with the repo's working rules and release steps, and a project hook that runs the CI lint before any `git push` by Claude and blocks the push if it fails.

### Changed
- Internal: the page script is split into four files loaded in order (`app.js`, `setup.js`, `jobs.js`, `boot.js`; together byte-identical to the old `app.js`), and `ui/server.py` moved its background classes, Setup checklist checks and local-only guard into `ui/background.py`, `ui/setup_status.py` and `ui/local_only.py`. No change in behaviour.

## [0.20.8] - 2026-12-05

### Added
- A **Student: part time, casual or internship** job type in Job search. It searches LinkedIn, Indeed and Glassdoor for part-time, internship and temporary or casual listings together (Reed: part-time and temp). When the profile says Student visa, a new search starts with it, the step suggests it, and the "skip titles" example no longer suggests skipping interns and graduates.

## [0.20.7] - 2026-12-05

### Fixed
- A tailored resume showed only one qualification, so a degree still being studied could go missing. Education is now one line per qualification, and the AI is told to keep in-progress degrees with their dates as written ("2024 - Present", "Expected 2026"). A tailored resume that leaves out a university, college or TAFE from the resume's education section is sent back for another try. The PDF shows each qualification on its own line.

## [0.20.6] - 2026-12-05

### Fixed
- Codex sat on a blank Chrome tab and did nothing (seen on a Mac): Codex waits only about a second for its browser tools to start, then goes on without them. It now waits up to 90 seconds for them, or stops with an error. A run where Codex never touches the browser now fails as "Codex couldn't use the browser" with the reason, and failed browser actions are written to the log.

### Changed
- The Mac read-me now matches the warning older macOS shows (an "OK" button and "needs to be updated"), adds the right-click → Open route, and says the warning returns after each new download. It also mentions that closing the tab quits the app.

## [0.20.5] - 2026-12-05

### Fixed
- **A job with no title stopped tailoring** ("TypeError: 'NoneType' object is not subscriptable" in the log). Sites the
  AI reads (Jora, Hays...) could save a listing without a title; tailoring then crashed making the resume's file name,
  and again writing the error to the log, which ended the whole run. Such listings aren't saved any more, and jobs
  already saved without a title are tailored as "Untitled job" instead of stopping the run.
- **A run that stopped partway lost the jobs it had already done.** Tailoring and cover letters saved their results
  only after the last job, so a crash or Stop on one job threw away the documents written for the others. Each
  job's result is now saved as soon as it's done, and a problem recording one job doesn't stop the rest.
- **Jobs left "Being tailored" after a run stopped couldn't be clicked.** A job marked for (re)writing was locked
  until a run finished it, so one the run kept failing on couldn't be skipped. It's now locked only while a run is
  going; otherwise it says it's waiting and can be ticked, skipped (which drops the rewrite), or cancelled with
  **More… → Cancel the rewrite**.
- **"Power BI" removed, and real employers flagged, though they're in the resume.** Text copied out of some PDFs
  (Canva and other design tools) has a space between every letter ("P o w e r  B I"), so the fact checks found
  none of its tools or employers. Such text is now joined back into words when the resume is saved, and a resume
  already saved that way is fixed when the app starts. "Power-BI" and "Power BI" now count as the same skill.

### Changed
- **Jobs scoring 1–2 are hidden** on Find jobs (Choose jobs to tailor) and the Apply tab: overseas, citizens only, a
  clearance you don't hold, another field. A line says how many are hidden, with **Show them** (and Hide them).
  They're kept, not deleted, so a misread one can still be checked and they aren't found and scored again; a job
  you've tailored or applied to always shows. "Tick all" and Tailor ticked jobs only take the jobs shown.

## [0.20.4] - 2026-12-05

### Fixed
- **Setup's Industry and skills step couldn't be saved** before Your profile was filled in: Save refused the
  profile without a name, email and phone, which are in the next step. It now saves, and says what's still needed
  ("Still needed in Your profile: your name, email, phone"). The profile step and the checklist tick only once
  those are filled in, and Apply asks for them first.
- **Saving only a resume PDF or Word file** said "Resume saved" while the resume text, which is what the AI
  reads, stayed empty, so "Resume text" never ticked. With the text box empty, the text is now read from the file
  and shown for checking ("Its text was read from your PDF: check it"). A scanned PDF with no readable text says
  to paste the text instead, and Save with nothing at all says what's needed.
- **Resume look had no Save button and no sign that changes were kept.** They save as you make them; the step now
  says so, with what's in use ("✓ Saved. In use: Classic, green."), and that clicking a preview only opens it
  full size ("Use this layout" picks it).

## [0.20.3] - 2026-12-01

### Fixed
- **Jobs from other countries in a Sydney search.** Every job with "remote" in its location was kept, so global
  employers' "Remote - Poland" or "Remote, United States" jobs showed up. A remote job is now kept only when it
  names nowhere else ("Remote", "Remote - worldwide") or names your area or country ("Remote - Melbourne",
  "Remote, APAC", "Remote (Australia)"; for UK searches, the UK, EMEA or Europe). "Remote, WA, US" is Washington,
  not Western Australia. The scorer also treats "remote only from another country" as a location dealbreaker,
  for jobs already found.

## [0.20.2] - 2026-11-30

### Changed
- **Find jobs:** "Run a step again" is one menu next to Run (picking a step runs it), not a second row with its own
  button. With "Let me choose which jobs get tailored" on, Tailor and Cover letters are no longer shown as unticked
  steps (it read as if tailoring were off); a note says they run when you press Tailor ticked jobs.
- The header's engine badge shows an engine picked in Setup but not saved yet ("→ Codex engine (not saved)").
- Disabled buttons and menus stay readable, in dark mode too.

### Fixed
- Setup's skills step (and the checklist's "Skills list") ticked itself with every skills box empty. It now needs
  at least one skill, or "My skills list is accurate" ticked.

## [0.20.1] - 2026-11-30

### Changed
- **Closing the tab quits the desktop app.** Most people close the tab rather than press Quit, and the app then
  kept running unseen. The page now tells the app it's open every 15 seconds and says goodbye as it closes;
  the app quits about 10 seconds after the last tab closes. A reload doesn't quit it, a search or an application
  that's still running finishes first, and a laptop that was asleep doesn't count as closed. If the app has
  quit, an open page says so.

### Fixed
- **Claude Code / Codex browser:** Chrome showed "You are using an unsupported command-line flag:
  --use-fake-ui-for-media-stream" over every page. That flag (with two others) also accepted camera and microphone
  requests instead of refusing them. They're gone; camera, microphone, location and notification requests are
  now refused by a profile setting, from the first run.
- **Claude Code / Codex browser:** the window was 1024×768, but the agents set a 1280×900 page inside it, so
  part of each form sat outside the window and their work looked cropped and jumpy. The window now opens at
  1280×900 (shrunk to fit a smaller screen) and the page is the window's real size.
- **Claude Code / Codex when you use the browser too:** typing or clicking in the window while the agent worked
  sent its key presses to the wrong place (one changed someone's gender and pronoun answers). The agent no longer
  uses key presses to pick options or move between fields (it clicks options by their text), checks a field's
  current value before changing it, and leaves answers you typed alone. While it works, Find jobs says not to type
  in that window and that Stop lets you take over.
- **Claude Code / Codex answers:** demographic questions now use your profile's answers (they were always
  "Prefer not to say", even when the profile said otherwise); the profile has a new **Pronouns** choice; the notice
  period comes from your profile (it was once taken from the cover letter).
- **Claude Code / Codex uploads:** the resume and cover letter are now put in the agent's own folder, the only
  place its browser helper can upload from (it used to have to copy them there itself).
- The agent's final message was written to its log twice.

## [0.20.0] - 2026-11-30

### Added
- **Claude Code and Codex without a terminal.** Choosing *Paid: Claude Code* or *Paid: Codex* in Setup → AI and
  applying now shows three steps with a button each, instead of "install Node.js, then npm install -g ..., then
  sign in" in a terminal:
  1. **Install.** Claude Code comes from downloads.claude.ai, the same steps as Anthropic's installer (the
     binary for this computer, checked against the published SHA-256, then its own `install`). Codex comes
     from releases.openai.com, the package OpenAI's installer uses, checked the same way, and kept in
     Jobapplier's own folder. A download that doesn't match its checksum is never used.
  2. **Sign in.** Runs `claude auth login` / `codex login`, which open your browser on the Claude or ChatGPT
     login page; the step ticks itself once you've approved. A "Didn't open?" link appears if the program gives
     one, and if sign-in doesn't finish, "Sign in in a terminal window instead" opens one with the command
     already running.
  3. **Browser control.** Playwright's MCP server (how the agents drive the browser) now runs on the Node.js
     that already ships inside the app's browser driver, so Node.js doesn't need installing. npm (checked
     against the registry's sha512) installs it into Jobapplier's folder.
  The ChatGPT / Claude subscription choices for the AI use the same Install and Sign in steps. The Guide, the
  checklist ("installed and browser control set up") and `applypilot doctor` say so, and the error messages
  point to the buttons instead of commands. With Node.js installed, the Gmail helper still runs as before;
  without it, it's left out.

## [0.19.0] - 2026-11-30

### Changed
- **Setup in steps.** Setup was one long page (about 6,500 px, nine Save buttons) with the most important part,
  your industry and skills, 4,000 px down. It's now seven steps with a menu on the left: AI and applying, Your
  resume, Industry and skills, Your profile, Job search, Resume look and Optional extras, with Back and Next.
  Each step shows a tick when it's done, and "unsaved" when you've changed something without saving; leaving
  that step (or closing the page) asks first. Checklist items open their step.
- **A new profile starts empty.** It used to be filled with the template's examples (YOUR_PREFERRED_NAME,
  123 Main St, Company A...) as real values, and Save refused them until each was deleted. They're now grey
  hints in empty boxes; the made-up salary, postcode and years of experience start empty too.
- **Plain words.** Profile labels (LinkedIn URL, Work rights, Need visa sponsorship, Diversity questions...),
  pipeline steps (Get full ads, Cover letters, Make PDFs) and "Checks" instead of Strictness. The "Tier 3: Full
  Auto-Apply" badge is gone; the header says how many Setup items are left, until none are.
- **One main button per job.** On Apply, each job has **Apply** and one **More…** menu: I applied myself,
  Write new documents, and the Run again steps (Mark applied, Redo, Run again and Reset used to sit side by
  side). The toolbar's Check where to apply and Redo all documents are in its own More… menu.
- **Shorter help text.** Long explanations in Setup and Find jobs show their first sentence; **more** opens
  the rest.
- **Find jobs:** the log box stays small until something runs, and a greyed-out **Tailor ticked jobs** says
  to tick jobs first. The count tiles (Found, Ready, Applied...) open the matching list.
- **Apply:** a job's status is a coloured badge (Ready, Applied, Failed, Check first) with the detail under it,
  and the recruiter screen says "needs re-check" instead of "(old)". On a phone each job is a stacked card, so
  Apply is never off-screen.
- Cards no longer stretch to the tallest card in their row, file pickers look like the other buttons, and the
  data folder's long path is behind "show the folder".

## [0.18.1] - 2026-11-12

### Fixed
- Smart extract: one site failing (such as "Timeout 30000ms exceeded" on Hays) no longer ends the
  whole step. That site is logged and saved for a retry, and the other sites carry on.
- Smart extract reads a page's API data after the page loads, not inside Playwright's response event,
  which held up every other step. The Hays search page now takes 19 s instead of 42 s. A page that never
  finishes loading is read as far as it got, and page steps time out at 20 s instead of 30 s.
- Mac app: Workday employers (PayPal, Cisco, Salesforce and others) failed with "CERTIFICATE_VERIFY_FAILED:
  unable to get local issuer certificate". The app's built-in Python has no trusted certificates on macOS;
  it now uses certifi's list. Nothing needed changing on the computer itself.

## [0.18.0] - 2026-11-11

### Added
- **Student visas, in Australia and the UK.** Choose **Student visa** as your work permit type and Setup asks when your course ends, its level and the visa you'll be on after it (Temporary Graduate visa 485, or the UK Graduate visa).
  - **Scoring** follows what you can work now. Australia: 48 hours a fortnight in session, unlimited in breaks, so part-time, casual, internships and vacation programs fit and a full-time role during study scores 4 at most. UK: 20 hours a week in term time and no permanent full-time vacancy, so a permanent full-time role is a dealbreaker and so is a part-time one over 20 hours. Graduate programs starting after your course fit when they take temporary visa holders. After the course, the post-study visa's full work rights apply.
  - **Application forms** answer "unrestricted work rights?" truthfully (no, while studying), give your exact hours limit, and never call you a citizen or permanent resident. Claude Code and Codex get the same answers.
  - **Measured:** two new eval candidates (an international data science student in Sydney and a marketing student in London, labels still to review): average distance from the labels 1.17 → 0.56, dealbreakers caught 78% → 100%, unstable jobs 7 → 1.

### Fixed
- **A page with no styling and nothing working after an update (seen on a Mac).** If the old version was still running when you opened the new one (an open tab keeps it alive), the new app reopened the old server, which then served the new page without its scripts and styles. The app now checks the running copy's version and, if it's different, asks it to quit and starts the new one.
- **Gemini "rate limit (HTTP 429)" while tailoring.** Requests went out as fast as they were made, so a burst (a draft the fact-check kept sending back, plus the letter and the recruiter screen) went over the free tier's per-minute limit and spent its time in growing back-offs that could end in a failed job. Gemini requests are now paced to 12 a minute (Setup → AI → Request limits, or `GEMINI_RPM`; raise it on a paid account, 0 turns it off). If Gemini still refuses (some models allow fewer), the pace drops to what it allowed, for the rest of the run, so it happens once.
- **Getting stuck in a Cloudflare "verify you are human" loop (seen on Indeed).** The browser engine treated the check as a page to work on, which only brought it back. Now, if the check doesn't pass by itself within a few seconds, the engine stops on it, touching nothing, and hands it to you: tick it and choose 'Fill this page again', or, if it keeps coming back (these checks are built to stop browsers that software controls), save the job for later, apply in your own browser and press Mark applied.
- **"Timeout 30000ms exceeded".** A few browser steps waited for a page to go completely quiet with Playwright's default 30-second limit, and busy job sites (analytics, chat widgets) never do, so the step failed. Finding jobs and job details now wait at most 15 seconds and carry on with what's loaded; making PDFs no longer waits on the network at all; uploads on application forms have their own 15-second limit.
- **"The search finished and no jobs were listed."** Jobs Discover finds aren't listed anywhere until Score has rated them (only Apply → All jobs showed them), so a search that found hundreds looked empty. Discover's log now ends with how many new jobs it found and what to do next (or why it found none), and Choose jobs to tailor and the Apply tab say how many jobs are found but not yet scored, how to score them, and where to see them now.
- **Workforce Australia jobs were found but never saved.** Its results have an id but no link, so every one was dropped, and its location and salary came back as objects. Jobs now get their link (a `job_url` template in sites.yaml, for any site like it) and readable location and salary, so the location filter works on them too.
- **Discover is faster.** LinkedIn and Indeed, Workday and the AI-read job sites now search at the same time instead of one after another, Workday searches 4 employers at once (fetching 3 job pages at a time each, and skipping jobs it already has, which often turn up for more than one search), and the AI-read sites 2 at once. Three searches in Sydney took under 5 minutes in testing.
- **Tidier student visa fields** in Setup: shorter help, clearer names ("Course ends (MM/YYYY)", "Course level", "Visa after your course").

## [0.17.0] - 2026-11-11

### Changed
- **A draft that doesn't pass the checks is kept, with a critical note, instead of thrown away.** When the fact-check or a resume rule rejected every draft, the job used to get no documents. Now the last draft becomes its resume and cover letter, flagged: the Apply tab shows **⚠ Check before applying** with what was found (an invented skill, a claim your resume doesn't support), the status says to check it first, and **Apply** asks you to confirm. Fix it with **edit resume** or **Redo**, then **Fact-check again**, or press **I've checked it** if what's flagged is true. A Redo that doesn't pass still keeps the documents it was replacing.

### Added
- **The recruiter screen says when tailoring may have made a resume worse.** A tailored resume screening 2 or more points below your base resume gets a ⚠ on its badge ("Screen 8 → 6 ⚠"), with a suggestion to compare the two or Redo with Tailoring style = light touch. Hover also lists **Lost in tailoring**: must-haves your base resume showed that the tailored one doesn't. A 1-point drop is a screen's normal variation and isn't flagged.

### Fixed
- **LinkedIn Easy Apply kept asking "Discard application?" and nothing got filled in.** Before filling a form, the browser engine opens each searchable drop-down (City, for example) to read its options, then closed the menu with Escape. In a pop-up form like Easy Apply, Escape closes the whole application, so LinkedIn asked whether to discard it, the engine's next click dismissed that question, and the question box blocked the typing. Menus are now closed by moving focus away, as clicking elsewhere would; Escape is only a fallback outside pop-ups.

## [0.16.1] - 2026-11-10

### Changed
- **Your industry and skills come first.** They're the most important part of the profile for tailoring, so they're now at the top of **Your profile** ("Your industry and skills"), with **My skills list is accurate** beside them. The industry sets the skill boxes, but that wasn't obvious when it sat among the Experience fields: it now heads the skills, highlighted until you choose one, and Setup's checklist asks for it. Changing it swaps the boxes straight away.
- **Old example skills go when you change industry.** Profiles started before 0.13.1 still had the software engineer's example boxes (Languages, Frameworks, Cloud & DevOps: Python, React, Docker...), which stayed on screen after choosing Marketing. A box from another field that holds only those examples is now dropped; one holding skills you typed stays, marked "from another field", with a **remove** link.
- **The recruiter screen runs after tailoring**, as the last step of Find jobs (`screen`), so every job on the Apply tab shows where it stands. It costs 2 AI requests per job, or 1 after a Redo (a job's base-resume screen is reused while your resume is unchanged). To save requests, set **Recruiter screen** on Find jobs to "only when I press it". It's also in **Run again**.
- **A tidier Apply tab.** The checks (ATS, Reads human, recruiter screen) have their own **Checks** column, each document is one line with its edit and replace links beside it, and the buttons wrap instead of stretching the row.
- **A smaller download (about 10 MB less).** The desktop app no longer bundles Pillow and pypdfium2. They came with the PDF reader, which needs them only to render pages as pictures, and Jobapplier never does that. A test checks resumes are still read without them.
- **Resume look previews you can actually read.** Clicking a layout thumbnail now opens that layout full size, with **Use this layout** (it used to switch layout straight away, from a thumbnail too small to read). The preview under the settings shows the real A4 page scaled to fit, with the PDF's margins, instead of the text squeezed into the narrow column; click it, or **View full size**, to see it at full size.

## [0.16.0] - 2026-11-09

### Added
- **Recruiter screen (simulated).** On the Apply tab, **recruiter screen** on a job asks the other side's question: reading only the job ad and the resume, would an employer's AI screener send you to the next round? It rates your base resume and this job's resume out of 10 ("Screen 5 → 8"), says advance / maybe / reject, lists the ad's must-haves the resume doesn't show, and the 2–3 things a recruiter would notice first. It uses two AI requests and runs only when you press it. It only reports: nothing it finds goes back into tailoring, so it can't push a resume into claiming things. If you edit the resume afterwards, the badge says "(old)". Real screeners vary, so treat it as an estimate.

## [0.15.1] - 2026-11-09

### Added
- **Your field, in your own words.** Setup -> Your profile -> Experience has a **Field** box under Industry. If your industry isn't listed, choose Other and type your field (e.g. Business analysis, Nursing, Law): the scorer is told it, tailored resumes group your skills the way that field does, and the Claude Code / Codex engines describe you by it. Left empty, the scorer and tailoring are told to work your field out from your resume.

### Changed
- **Your field's own phrases aren't treated as AI filler when the job ad uses them.** Words like "journey", "landscape" or "ecosystem" are on the list of words that make writing sound AI-written, so "patient journey" in a nursing letter or "threat landscape" for a security role was rejected. Now a phrase the job ad itself uses is fine, in any field, with no list to keep up. Filler stays out even when the ad says it ("dynamic team", "passionate about", "fast-paced environment").
- **Made-up job titles are caught in any field, using the ad's own title.** The usual slip is a tailored resume or letter calling you by the job's title when you've never held it ("an experienced Product Owner" for a business analyst, "as a paralegal" for a legal assistant). That's now sent back for another attempt for any title, not only the ones on a word list. Naming the job ("the Product Owner role"), other people ("worked with the product owner") and titles your resume has are all fine.

## [0.15.0] - 2026-11-08

### Changed
- **The ATS check and the fact-check now work for any job, not just the fields with word lists.** The scorer lists, for each job, the ad's must-haves your resume doesn't show (same request as before). The ATS check counts them as the ad's keywords, and a tailored resume or cover letter that claims one of them is sent back, e.g. "Salesforce" for a business analyst who has never used it. A must-have your resume does mention, in any form, is never flagged.
- **A job the scorer itself calls a dealbreaker now always scores 3 or lower** (4 for a work type you don't want). It sometimes named a dealbreaker and still gave a 4.

## [0.14.2] - 2026-11-07

### Fixed
- **Australian citizens were marked down for government jobs that accept "hold or be able to obtain" a security clearance.** The scorer treated it as a clearance dealbreaker (a NSW government business analyst role scored 3 instead of 9 in the scoring eval). Your facts now tell the scorer outright whether you can obtain an Australian clearance (citizens can; permanent residents and other visa holders can't), and the prompt says plainly that "hold or be able to obtain" is fine for a citizen. A role that needs a current clearance is still a dealbreaker without one.

### Added
- Scoring eval: a made-up business analyst with 12 jobs, testing BA roles against their neighbours (data analyst, BI developer, product owner, project manager, process improvement), a government role and a missing platform must-have. No industry is set, as the app has no business analysis option yet.

## [0.14.1] - 2026-11-07

### Fixed
More places that assumed the candidate is a software engineer (found in a review after a marketer's report):
- **Applying:** the browser engine was told "the applicant is an engineer" when answering every form question; it now goes by the profile and resume. The Claude Code / Codex engines fell back to "software engineer" (and, with no target role, wrote "This candidate is a  with..."); they now use your title or target role and industry.
- **Normal words in your field were banned.** The anti-AI word list rejected letters that said "customer journey", "competitive landscape", "dynamic creative" or "partner ecosystem". A field's set phrases are now fine; the words on their own ("a dynamic marketer on a journey") are still banned.
- **Made-up job titles in other fields slipped through** the fact-check, e.g. "growth marketer", "demand generation lead", "chartered accountant", "head of growth". They're now caught like engineering titles, while phrases such as "qualified leads", "lead generation" and "the executive team" are left alone.
- **The ATS check found few keywords outside tech:** a marketing ad gave 2, a finance or nursing ad none. It now knows skills recruiters search for in marketing, finance, sales, HR, operations and health (SEO, copywriting, reconciliations, BAS, payroll, wound care...), and the fact-check knows tools like Xero, MYOB, NetSuite, Salesloft and Cerner.
- **Tailoring instructions** suggested engineering verbs ("Built, Shipped, Migrated, Automated, Scaled") and called each role's tools line "main tech"; now they suit any field.
- **`applypilot init`** asked for programming languages, frameworks and GitHub, and searched for "Software Engineer" if you gave no job title. It now asks your industry and its skill boxes (as Setup does), and needs a job title. It also saved your current job title where most of the app didn't look.
- **Setup and Guide** examples are no longer all engineering, and the **Resume look preview** shows a sample in your industry (marketing, or a general one) until your first tailored resume.
- The scoring eval's candidates now have an industry, so it tests the industry prompts.

## [0.14.0] - 2026-11-07

### Added
- **Skills broken down by industry.** Setup -> Your profile -> Experience has an **Industry** choice: Marketing and communications, Software and IT, Engineering (not software), Finance and accounting, Sales and business development, Healthcare, Operations, admin and HR, or Other. The skill boxes change to suit it, each with examples (marketing: Channels and specialisms, Platforms and tools, Analytics and reporting, Content and creative, Certifications). Skills already typed are kept when you switch. Tailored resumes group skills the way your industry does, and the scorer is told your field.
- **Scoring eval** (`evals/scoring/`, for developers): runs the real fit scorer over 27 made-up job ads for three made-up candidates (a B2B performance marketer, a backend engineer, a marketing coordinator on a working holiday visa) and reports how closely its scores match human labels: average error, rank correlation, dealbreakers caught, and how steady repeat runs are. `python -m evals.scoring`; see its README. Not part of the app, and not run in CI because it makes real AI calls (its harness is tested with a fake AI).

### Changed
- **Workday only searches employers that hire in your country.** The bundled Workday employers were all picked for Canada, and every search crawled them all, so an Australian search looked for Canadian jobs. Each employer now lists the countries it has jobs in; an Australian search covers the eight with a good number of Sydney or Melbourne jobs (Salesforce, Cisco, Workday, Moderna, Motorola, Thomson Reuters, PayPal, Telus Health), a UK search sixteen. Choose your own with `workday_employers:` in searches.yaml. Australian and UK searches saved before this have Workday turned off (`workday_employers: []`): save What jobs to look for again to use it.

### Fixed
- **No more engineering assumptions for people in other fields** (reported by a marketer):
  - **Setup → Your profile** started as a software engineer's: target role "software engineer", skills under Languages, Frameworks, DevOps and Databases with Python examples, and a GitHub example. New profiles now start empty, with skills under Skills, Tools and software, and Certifications and licences, and the help text gives examples from marketing, finance and engineering. Saved profiles keep their own categories, and the old Python/FastAPI examples are still never treated as your real skills until you confirm your list.
  - **Without a saved search, Find jobs searched for software engineering jobs in San Francisco** (the original project's example). Now it asks you to fill in What jobs to look for first, and Setup's advanced search editor starts empty instead of with that example.
  - **Tailored resumes** were shown an example grouping skills as Languages, Frameworks, DevOps and Databases. The example is now field-neutral, and the instructions list marketing first. The resume's skills heading is "SKILLS" (it was "TECHNICAL SKILLS" in the editable text; the PDF already said Skills).
  - With no target role in your profile, the scorer no longer assumes "engineer": it judges from your resume.
- Removed five Workday employers whose job searches no longer work (Netflix, ServiceNow, DocuSign, Uber and Telus), so they don't add errors to the log.

## [0.13.0] - 2026-11-05

### Changed
- **Job type uses what the job board says.** Indeed, LinkedIn and Reed list each job's type (contract, temporary, permanent, full or part time). Jobapplier now saves it and uses it when the ad's wording doesn't say. The ad still wins when it's more specific (e.g. "6 month fixed term" over the board's "contract"). The working holiday / Youth Mobility visa on your resume follows the same job type, so it now also shows for jobs the board lists as contract or temporary.

### Fixed
- A minimum score that isn't a whole number from 0 to 10 now gets a clear message instead of a server error.

### Internal
- The web UI's JavaScript and styles moved out of `index.html` into `app.js` and `app.css`. Nothing changes on screen; a new version always loads its own files, not cached ones.
- All the code is now checked by the linter in CI (unused imports and variables removed from the older modules).

## [0.12.1] - 2026-11-05

### Security
- **Other websites can't use the app any more.** The app's local server has no login, and any web page you visit could send it a form: for example, replace your saved resume. It now only accepts changes from its own page, and only answers at `localhost` / `127.0.0.1`, so a web address pointed at your computer can't read your resume or profile either. To open the app another way (e.g. Codespaces), list the address in `APPLYPILOT_ALLOWED_HOSTS`.
- A line break in a setting (e.g. the model name) could write extra settings into `.env`, including switching to the Claude Code / Codex engine without the confirmation step. Settings with line breaks are now refused.
- `.env` (your API keys) is now readable by you only on Mac and Linux.
- Job links read from a page by the AI are only kept if they're web addresses, and the Apply and Choose lists only make web addresses clickable.

## [0.12.0] - 2026-11-04

### Added
- **Job type in Apply jobs.** Each job shows its type under the title (Permanent, Contract, Fixed term, Temp, Casual, Temp to perm), read from the ad's wording. A new menu shows just one type, or "Contract, temp or casual" together (handy on a working holiday or Youth Mobility visa). A Sort menu orders the list by best fit, job type, newest or fewest applicants. Both choices are remembered.

### Changed
- **Works for marketing and other non-tech jobs, not just tech.** The fit scoring, CV and cover letter instructions were written for engineering roles. They now judge each role by its own field. For marketing, that means the specialism (brand, performance, content and SEO, CRM, PR and comms), B2B vs B2C, and results with numbers count, while tools like HubSpot or GA4 are learnable unless the ad requires one. CVs group skills to suit the field (e.g. Channels, Platforms & Tools, Analytics), and letters write as a peer in that field. Tech jobs are judged as before.
- The fact-check and ATS check now know common marketing and design tools (HubSpot, Marketo, Mailchimp, Google Analytics/GA4, Google Ads, Meta Ads, SEMrush, Canva, Figma, Adobe apps, Shopify, WordPress and more). A CV that names one you've never used is caught, and ads asking for them are matched against your CV.

## [0.11.1] - 2026-11-04

### Added
- **Pictures of each layout** in Setup → Resume look: a small live preview of every layout (Modern, Classic, Compact, Traditional, Match my resume, My Word file) in your chosen colour, using your newest resume. Click one to choose it.

## [0.11.0] - 2026-11-04

### Added
- **UK (London) job hunting.** Set Country to United Kingdom in Setup → What jobs to look for (plan: docs/UK_PLAN.md). Then:
  - **Everything the AI writes follows the UK:** British English, GBP salaries quoted before pension (no super), London weighting and day rates on 37.5-hour weeks, IR35 for contracts, competency-based questions instead of selection criteria, UK security clearances (BPSS, CTC, SC, DV), DBS checks and UK diversity monitoring on forms, +44 phone numbers. Documents are called CVs.
  - **UK work rights** in your profile: British or Irish citizen, Settled status (ILR), Pre-settled status, Graduate visa, Skilled Worker visa (needs sponsorship), Youth Mobility Scheme visa, Student visa. CVs say "Right to work in the UK" where that's true; a Youth Mobility Scheme visa is shown for contract and temp roles, like a working holiday visa in Australia. "No sponsorship" only counts against you if you need sponsorship.
  - **London locations:** Greater London areas boards list on their own (Croydon, Canary Wharf, Shoreditch, Stratford, Wembley, Heathrow...) count as London, and all of Greater London is local for scoring.
  - **UK job sources:** Indeed UK, LinkedIn, Hays UK, Randstad UK, and **Reed through its official API** with your own free key (Setup; Reed also gives applicant counts).
  - The ATS check looks for a UK city or postcode and British spelling.

Australian searches work exactly as before.

## [0.10.1] - 2026-11-02

### Added
- **How many people have applied** ("47 applicants", "200+ applicants", "Under 25 applicants") next to each job on Find jobs and Apply, when the board shows it. LinkedIn does: the count is read from the job page the app already loads, so it costs no extra requests. It's updated when the job turns up in a later search. Indeed, Jora and the agency boards don't publish one.

## [0.10.0] - 2026-11-02

### Changed
- **The app is now called Jobapplier** everywhere you see it: the app and its window, the download zips (Jobapplier-Windows.zip and the Mac ones), the Setup and Guide pages, the uploads folder (`~/Jobapplier uploads`) and the docs. Your data stays where it is (`~/.applypilot`), so settings, jobs, resumes and logins carry over. `jobapplier` also works as the command-line name. Jobapplier is free software under the AGPL-3.0, originally based on ApplyPilot by Pickle-Pixel.

## [0.9.1] - 2026-11-02

### Added
- **More Australian job sources:** Workforce Australia (the government job board, including casual and Harvest Trail roles) and the Randstad and Hays recruitment agencies, where much contract, temp and casual work is listed. New searches use them automatically; to add them to an existing search, press **Save search** in Setup once. (Robert Walters, CareerOne and Programmed were checked too, but block automated browsers.)
- Search URLs in `sites.yaml` can use `{query_slug}` ("data-analyst") and `{city_encoded}` ("Sydney").

### Changed
- **A working holiday visa shows on resumes for contract, temp and casual roles** (Resume look → Work rights → Automatic), decided per job from its ad ("casual", "temp", "fixed-term", "6 month contract", a day rate...): it's the first thing those recruiters ask. For permanent roles, or when the ad doesn't say, it's left off, as are other limited visas. Your Word resume's header follows the same choice, and the ATS check doesn't ask for work rights left off this way.

## [0.9.0] - 2026-11-01

### Added
- **Your stories** (Setup): a few true stories from your jobs in your own words: something you're proud of, a problem you solved, a tight deadline, working with others, something you learned fast, why you like the work. Rough notes are fine.
  - **Cover letters** are built around the story closest to each job's ad (retold briefly, nothing added), so they say something specific to you instead of restating the resume.
  - **The fact-check** counts a story's details and numbers as real for the letter (resumes still only use the resume).
  - **Application questions** like "Tell us about a time you..." or "Why this role?" are answered from your stories, by the built-in engine and by Claude Code / Codex.
- **Contract and temp jobs** (e.g. on a working holiday visa): a **Job type** choice in Setup → What jobs to look for (Any, Full time, Part time or casual, Contract or temp) filters LinkedIn, Indeed and Glassdoor searches; Contract or temp searches both contract and temporary listings.
- **Working holiday visa aware scoring:** with that visa in your profile, contract, temp, casual and fixed-term roles of 6 months or less score best, permanent roles open to visa holders score 1 lower, and ones requiring residency or citizenship are dealbreakers.

### Changed
- **Working holiday visa scoring:** a permanent role whose ad says nothing about visas explicitly scores 1 lower, like any permanent role, and is never treated as a dealbreaker; only ads requiring residency or citizenship, or saying no visa holders or sponsorship, are.

### Fixed
- **Claude Code / Codex refused day-rate questions for contract seekers.** Their instructions said to apply for full-time salaried roles only; they now answer hourly / day rate questions from your profile when it says you take contract work.

## [0.8.1] - 2026-10-31

### Added
- **One-page resumes for graduate roles** (Setup -> Resume look -> Length): one page, up to two, or Automatic (one page when your profile says 2 years' experience or less). With one page the AI writes to fit it (shorter summary, fewer bullets and skills lines, least relevant items dropped first), and a resume that still runs a little over is set slightly tighter to fit (a two-page resume that runs onto a third is tightened the same way). The ATS check says when a resume is longer than its target.

## [0.8.0] - 2026-10-31

### Added
- **Your own resume's design.** Two new choices in Setup → Resume look:
  - **Match my resume** reads the resume PDF you uploaded (fonts, sizes, colours, alignment, heading style, rules under headings, bullet character, margins) and renders tailored resumes the same way, as one column of real text. Close rather than identical: a two-column or graphic design comes out as its one-column version.
  - **My Word file**: upload your resume as a .docx (Setup → Your resume) and each tailored summary, skills list and set of job/project bullets is written into a copy of it, keeping every style exactly. Job titles, employers, dates, education and your header stay as you wrote them; an entry tailoring left out keeps your bullets. The .docx is what's uploaded when applying (a PDF copy is still made). A Word file without recognisable section headings falls back to the PDF.

## [0.7.0] - 2026-10-30

### Added
- **Resume look** (Setup): four layouts (Modern, Classic, Compact, Traditional) and six heading colours, with a live preview of your newest resume. All are one column of real text, so ATS read them equally well. **Run a step again → PDF** restyles existing resumes without the AI.
- **Work rights in the header can be left off.** Automatic by default: citizenship, permanent residency and full work rights are shown; a working holiday, student or other limited visa is left off (a temporary visa with full rights shows as "Full working rights"). Or always / never. Application forms are still answered truthfully from your profile, and the ATS check doesn't ask for work rights you chose to leave off.

### Changed
- **A calmer default resume** that reads less like a template: the new Modern layout (left-aligned, black text, colour only on headings), no tagline after your job title, and no tools line under each job. Both can be switched back on in Resume look; the original look is the Traditional layout.

## [0.6.3] - 2026-10-30

### Fixed
- **Extra skills from your profile put into a job they weren't used in.** Skills you list in Your Profile but that your resume doesn't mention were real for the skills list, so the AI also wrote them into a role's bullets or its tech line ("Jan 2021 - Present | Python, Kubernetes"), and the fact-check then rejected the resume. Now they stay in the Skills section (and may be in the summary): they're taken out of each role's tech line automatically, and a bullet that names one goes back to the AI. The cover letter may name them as skills, not as something used at a particular employer. Soft skills (leadership, stakeholder management) aren't affected.

## [0.6.2] - 2026-10-30

### Fixed
- **"Experience header has employer '...', which isn't in the resume" for a real employer.** The check only recognised an employer on its own line or after "at", "|" or a comma. It now also accepts the usual layouts: followed by dates or a place ("Acme Corp    Jan 2020 - Present", "Acme Corp, Sydney NSW"), after a dash, slash or @ ("Engineer - Acme Corp"), with or without "Pty Ltd", "Limited" or "Group", in capitals, and "&" written as "and". A name that's only the start of a longer one ("Google" in "Google Cloud") still isn't an employer.

## [0.6.1] - 2026-10-30

### Fixed
- **"Fabricated skill" for a skill you have.** The tailoring check flagged a fixed list of languages and claims (C++, C#, Rust, Swift, Vue, certifications and others) as invented even when your resume listed them, and found some inside other words ("scala" in "scalable", "rust" in "trust"). It now only flags one that isn't in your resume or your profile's skills, matching whole words (your resume's "VueJS" or "Vue.js" counts for Vue).

## [0.6.0] - 2026-10-30

### Added
- **Your ChatGPT or Claude subscription as the AI** (Setup → AI: *ChatGPT subscription (via the Codex CLI)* or *Claude subscription (via Claude Code)*; `LLM_PROVIDER=codex_cli` / `claude_cli`). No API key or bill: each AI step runs the signed-in CLI once as a single-purpose subagent with that step's instructions, no tools, no MCP servers and an empty working folder, and returns the same JSON as an API would. Setup shows whether the CLI is installed and how to sign in, and **Test key** checks it. A plan's usage limit stops the run cleanly; a signed-out CLI says how to sign in. Works for scoring, tailoring, cover letters, the fact-check and the browser engine's form answers.

## [0.5.3] - 2026-10-30

### Changed
- **You submit, with every engine.** Claude Code and Codex now fill in the whole application (accounts and all) and stop at the final Submit with `RESULT:READY`, instead of submitting by themselves; an email-only ad is left for you too. The launcher leaves their Chrome window open until you close it (up to an hour): check it, submit it yourself, then press **Mark applied**. The job shows as *Saved for later* until then. Setup's engine descriptions, the confirmation, the Guide and the docs say so.

### Fixed
- **OpenAI or Claude without API credit** was retried as if it were a rate limit (OpenAI answers HTTP 429 `insufficient_quota`). The run now stops at once with what to do (add billing or prepaid credit; a ChatGPT or Claude subscription doesn't include API credit), and **Test key** says so straight away.
- **Rate-limit messages named Gemini whatever the provider.** They now name the provider in use with a tip for it, and wait as long as OpenAI's reset headers say (up to a minute). Claude's rate limit after the SDK's retries gets a plain message too. The apply log no longer says "Gemini" for other providers.

## [0.5.2] - 2026-10-29

### Added
- **Tailoring style** (Find jobs; `TAILOR_STYLE`): *light touch* keeps your bullets word for word, only swapping in the ad's term for the same thing and reordering, and changes at most one sentence of your summary; a light-touch draft that rewrote most bullets is sent back. *Full rewrite* (the default) is unchanged.
- **Your writing** (Setup): paste a cover letter or a few paragraphs you wrote, and cover letters follow your voice (never its facts).
- **Letters don't repeat themselves:** each cover letter is told how recent letters opened, and one that opens like a recent one is written again.
- **Reads human** badge (Apply tab, no AI): flags stock phrases, AI-sounding constructions, long dashes, the same verb starting most bullets, bullets all the same length, strings of "X, Y and Z", letters where most sentences start with "I", long phrases copied from the ad, and a letter opening like another; hover for details and the share of bullets in your own words.
- **Edit** a generated resume or cover letter in the app (*edit resume* / *edit cover letter* under a job): the PDF, ATS score and Reads human check are made again. A text the PDF can't be made from leaves the old documents untouched.
- Guide: **Sounding like you, not an AI**.

## [0.5.1] - 2026-10-29

### Added
- **Profile explained:** every section of Setup → Your profile says what it's used for and why it's asked, with notes on the fields that need one (password, salary, current title...). The skills section is highlighted as the one that improves tailored resumes. The Guide has new **Your profile**, **Skills** and **Salary** sections.

### Changed
- **One salary minimum everywhere:** scoring, the browser engine and the Claude Code / Codex engines all treat `salary_range_min` as your minimum (the expected salary when there's no minimum). The agent engines used to treat the expected salary as the floor. Forms answer with the expected salary, never below the minimum. Setup refuses a minimum above the expected salary or the maximum.

### Fixed
- **Suburbs counted as another city:** a candidate in a suburb (e.g. Wentworthville) who won't relocate had Sydney CBD jobs scored as a location dealbreaker. The scorer now gets the places you search in (Setup → What jobs to look for) as your local area, and its rule says every suburb of a city is local. Use **Run a step again → Score again** to re-score jobs scored before this fix.
- **"Why this score" cut off:** the Choose jobs list shows the whole reason (and the must-haves the resume matched), and hovering a score on the Apply tab shows it too.
- The Guide said passwords are never typed; the profile's password is used by the Claude Code and Codex engines (the browser engine never sends or types it). It now says so, in the Guide and next to the field.

## [0.5.0] - 2026-10-28

The first public release of jobapplier. Covers everything since the original ApplyPilot, including what was
tagged v0.4.0.

### Added
- **Guide tab:** a user guide inside the web UI: what the app does, setting up, finding and choosing jobs, applying (with the app or yourself), Redo / Try again / Run again, getting more jobs tailored, the ATS score, costs, where files are, privacy, a typical week and troubleshooting. Links jump to the right tab; it opens first on a new install, and Setup links to it.
- **Retry failed searches:** discovery remembers the searches a board blocked or failed (LinkedIn and Indeed per board, Jora per page), and **Run a step again → Discover: retry the searches that failed** (`applypilot rerun discover`) runs just those; Find jobs says how many are waiting. **Discover: search every board again** repeats every search.
- **Run any step again:** **Run again…** on a job (Apply tab), **Run a step again for jobs already done** on Find jobs, or `applypilot rerun STEP [--url URL]`, for enrich, score, tailor, cover (letter only), review (the AI fact-check of the current documents), pdf and ats. A job keeps what it has until the new version is ready; a job the fact-check flags keeps its documents and shows what was found.
- **Choose which jobs get tailored:** after discovering and scoring, Find jobs lists the scored jobs (best match first, with the scorer's reason); tick the ones you want and **Tailor ticked jobs** writes a resume and cover letter for just those, whatever their score. On by default (**Let me choose which jobs get tailored**), which leaves tailoring out of **Run**. **Skip ticked** keeps a job out of tailoring for good, including automatic runs (`tailor_skipped`); the Skipped view puts it back.
- **Claude Code and Codex in the desktop app:** Setup offers them there too, after a confirmation that they submit
  applications by themselves (an engine left in a copied `.env` doesn't count; the app records
  `AGENT_ENGINE_CONFIRMED`). The app finds `claude`, `codex` and `npx` in their usual install folders, runs npm's
  `.cmd` shims by full path on Windows, passes Codex settings without double quotes, and drives Edge when Chrome
  isn't installed. Setup shows the one-line install command for the chosen CLI.
- **Your own paid AI keys:** choose the AI that scores jobs, writes resumes and cover letters and answers forms:
  Google Gemini (free), OpenAI (`OPENAI_API_KEY`, default `gpt-5-mini`) or Anthropic Claude (`ANTHROPIC_API_KEY`,
  default `claude-opus-5-5`, through the official `anthropic` SDK). Setup has a provider picker with a key field
  and **Test key** for each; the free browser engine fills forms with whichever is chosen. OpenAI's newer models get
  the request fields they need (`max_completion_tokens`, no temperature).
- **Codex engine** (`EXECUTION_ENGINE=codex`): OpenAI's Codex CLI applies like the Claude Code engine (same
  instructions, same Chrome through Playwright MCP, submits automatically), with its command runner in a read-only
  sandbox. `applypilot doctor` checks for it; a Codex that isn't signed in is reported as such.
- **ATS check reads the PDF back and knows synonyms:** each generated resume PDF's text is extracted the way a
  parser does it and checked (name first, email and phone readable, sections in order, every job keeps its dates);
  characters a parser may misread (ligatures, icon glyphs) are flagged. Another form of an ad's term ("AWS" for
  "Amazon Web Services") counts half and the badge says which word to use. More short and long forms are known,
  including other engineering disciplines (CAD, PLC, SCADA, BIM, FEA, CFD, HVAC, WHS, RPEQ, CPEng).
- **Your own resume or cover letter for a job:** on the Apply tab, "use my own resume / cover letter" takes a PDF or
  Word (.docx) file, and Apply uploads it instead of the generated one (you can mix). A job with your own resume
  isn't sent for tailoring (no Gemini requests), becomes ready to apply even if its drafts were rejected, and its
  ATS check reads your file (a scanned, unreadable PDF is flagged). "Use generated" switches back. Adds `pypdf`.
- **Why a job got no documents:** when every draft is rejected (`FAILED_JUDGE`, `FAILED_VALIDATION`), the log now
  says why and what happens next, the Apply tab's **All jobs** view shows the reason (hover) with a **Try again**
  button, and **Find jobs** has a "What the log means" guide to the log lines (searches, blocked boards, tailoring
  results, the daily budget) and a "How it works" guide to each step (also on hover over the step boxes).
- **Apply tab guides and Mark applied:** "How to use this tab" (applying with the app step by step, accounts, or
  applying yourself with the downloaded documents) and "What the ATS score means". A **Mark applied** button moves a
  job you applied to yourself to Applied.
- **Getting more jobs tailored:** the log guide explains what to do when many jobs are rejected (complete the
  resume and skills list, Try again, lenient strictness and its trade-off, skipping titles you can't match).
  **Try again** and **Redo** now use the Strictness picked on Find jobs.
- **Free local apply engine** (`EXECUTION_ENGINE=local_playwright`): a visible browser plus your Gemini key fills
  application forms, including multi-page ones. Personal identifiers are sent to Gemini only as placeholders.
  Automation never clicks Submit/Apply/Send: you review and submit yourself.
- **Web UI** (`applypilot ui`): Setup (keys with a **Test key** button, resume, profile, job search), Find jobs (live
  pipeline log), and Apply (job list, live browser view, and the review-and-submit step as buttons).
- **Desktop app** for Windows and Mac (friend mode), built and smoke-tested by the **Desktop app** workflow.
- **Dev container** with a virtual desktop, so the visible browser works on Windows/Mac hosts.
- **Australian job sources:** Indeed Australia, LinkedIn and Jora. `country`, `smart_extract_sites`,
  `workday_employers` and `site_priority` in `searches.yaml`.
- **Cross-site de-duplication:** one role listed on several boards is scored, tailored and applied to once.
- **Batch scoring and title filter** (`exclude_titles`, `score_batch_size`); JSON output mode in the LLM client.
- **Answer bank and standard fields:** the local engine fills name, contact, address and uploads in code and
  reuses screening answers (yours win over the AI's), so known pages cost no Gemini request. Setup → Saved answers.
- **Saved site plans:** smart extract (Jora) remembers how to read each site in `~/.applypilot/site_plans/`
  and only asks the AI again when that stops working.
- **Daily Gemini budget:** requests are counted per day; finding and preparing jobs stops cleanly and keeps a
  reserve for applying (`GEMINI_DAILY_LIMIT`, `GEMINI_APPLY_RESERVE`). Requests left today are shown in the UI.
- **Prompts tuned for engineers in Australia:** scoring sees deal-breakers (work rights, clearance, location,
  seniority); tailoring and the fact-check never add tools you don't have; Australian English, 2-page resumes and
  DD/MM/YYYY dates; truthful screening answers and legal questions left for you. New profile fields:
  `security_clearance`, `willing_to_relocate`, `notice_period`, `drivers_licence`.
- **Greenhouse, Lever and SEEK forms:** searchable drop-downs, correct question text for radio groups and
  drop-downs, matching by field id, +61 phone format, SEEK's document step and Lever's additional-information box
  are handled without the AI. Picking a suggestion never presses Enter.
- **Redo documents:** rewrite the resume and cover letter for one job or every job not yet applied to (Apply tab,
  or `applypilot redo`), re-picking the preferred site's listing (LinkedIn > Indeed > Jora). Old documents are kept
  until the new ones pass, and only the chosen jobs are rewritten, whatever their score.
- **Australian resume layout:** A4 PDFs, location and work rights in the header, title/employer/dates on one
  line, clickable links, empty sections left out; cover letter PDFs get a proper letter layout (they were rendered
  with the resume template and lost lines). Existing PDFs are re-rendered once.
- **Where each job applies:** "Check where to apply" (or `applypilot locate`) follows each ad to the employer's
  application system and labels it (e.g. Greenhouse, no account; Workday, account needed), with a view of the jobs
  that need no employer account. Sign-in and create-account pages get your email filled in (never a password)
  and a clear prompt, with no AI request.
- **Log in to sites:** opens the engine's browser profile as a normal (non-automated) window so you can sign in
  to Google, LinkedIn, SEEK or an employer site where sign-in is blocked in the automated window
  (`applypilot login`, or a job's Log in button).
- **ATS check:** every tailored resume gets a score (Apply tab badge, `applypilot ats`) for parsing, Australian
  knockout facts (work rights, location), the ad's keywords and spelling. No AI requests.
- **Prompts reviewed for Australia, ATS and a human voice:** the ad's exact words for real skills (missing ones
  added by code), Australian spelling enforced in code, AI-sounding words and phrasing rejected in summaries and
  letters, letters sign off "Kind regards," and address selection criteria, projects no longer required.
- **My skills list is accurate** (Setup): once ticked, everything in the profile's skills list counts as your own,
  including entries that match the template's examples (ignored until then).
- **Profile drop-downs:** Yes/No questions, state, country, work rights, clearance, notice period, currency,
  education and diversity questions are picked from a list (Setup and `applypilot init`); old wording is mapped.
- CI on every pull request (Python 3.11–3.13, browser tests under xvfb).

### Changed
- **Docs caught up** with recent changes: README (setup, Find jobs and Apply guides, your own documents, Mark
  applied, engine choice, AI provider, troubleshooting), HOW_IT_WORKS (fact-check, rejected jobs, form AI, scoring
  inputs, AI usage), CONFIGURATION, DESKTOP_APP, the READ_ME_FIRST files, IMPROVEMENTS and CONTRIBUTING.
- **Prompt review (2):**
  - Fact-check: checks against the original resume plus your confirmed profile skills (it used only the profile's
    skills list and `real_metrics`, so it could reject skills and numbers that are in your resume); must quote the
    unsupported phrase and passes when it can't (no more "when in doubt, FAIL"); sees the job ad so statements about
    the employer aren't treated as claims about you; no longer allows moving bullets between roles.
  - Form filling: sees the job description (specific "Why this role?" and selection criteria answers) and the job
    board ("How did you hear about us?"); salary figures are base excluding super, with 12% added when a form asks
    for the package; referral and "worked here before" questions are answered.
  - Scoring: knows whether you take contract or full-time work, and caps jobs paying clearly below your minimum.
  - Writer uses the ad's form of a term ("AWS" vs "Amazon Web Services"); the cover letter answers what the ad asks
    for (availability, a question) and mentions sponsorship or relocation in one sentence only when it applies, and
    may quote numbers from the ad.
  - Claude Code engine salary: Australian (base excluding super, 38-hour week, day rates), no fixed US$110K floor.
- Default model `gemini-3.5-flash-lite` for every stage (was `gemini-2.0-flash`).
- LLM errors include the provider's message (e.g. "Please pass a valid API key").
- Location filter shared by all sources, matching whole words (your resume's "VueJS" or "Vue.js" counts for Vue). State abbreviations are expanded (NSW → New South Wales).
- The setup wizard and UI ask for country and city instead of an (unused) search radius.

### Fixed
- **Setup layout:** the Browser card was never closed, so the Resume and job-search cards were drawn inside it.
- Drop-downs (Greenhouse country, location, screening questions) were sometimes left empty on a busy computer: the
  click waited for the box to stop moving and gave up after 3 seconds. It now clicks anyway. The apply log also says
  why an action failed.
- The Apply browser showed "You are using an unsupported command-line flag: --no-sandbox" in Chrome and Edge: the
  browser's sandbox is now left on (except on Linux, where containers can't use it).
- A job board that blocks the search (LinkedIn's "429 too many requests") was reported as an unnamed "response status
  code 429 (blocked: use a proxy)" and asked again for every job title. It's now named once ("LinkedIn: blocked: too
  many requests"), skipped for the rest of that run, and the run ends with a note to try again in a few hours.
- Job discovery (Jora), job-detail fetching and the locate check crashed where Playwright's headless shell isn't
  installed (the app's Install browser, CI); every background browser now falls back to the full Chromium, then
  Chrome / Edge (`applypilot/browser.py`).
- A lone upload box labelled "Attach" could get the cover letter when its section mentioned one; upload boxes now
  read only their own row, and a page's only upload box takes the resume.
- Template example values ("Your City", "Company A"...) are never used as facts and can't be saved.
- The fact check no longer reads describing words ("experienced engineer") as job titles.
- Only tabs the application opened are followed; a tab you open yourself is never filled.
- Real skills were removed from tailored resumes when the AI wrote them differently: an acronym spelt out
  ("Google Cloud Platform (GCP)" for "Google Cloud"), US spelling, or "stakeholder management" for stakeholder
  work. Short and long forms and spellings now match, and real tools in brackets are kept.
- Upload boxes labelled only "Upload" (PageUp, e.g. Virgin) got the resume twice and were re-uploaded on "Fill this
  page again". Boxes are now matched by their row or section, and the files to upload by hand are in a visible
  `~/ApplyPilot uploads` folder, listed on the "Your turn" panel.
- Different jobs whose apply link was a job board's sign-in page (every Jora quick-apply job, LinkedIn's sign-up
  page) or an employer link with the job ID in the query (PageUp) were treated as one role: all but one were hidden,
  and Redo skipped them. Sign-in pages no longer match, and only tracking parameters are ignored.
- Tailored resumes and cover letters could claim things that aren't true (a target-job title like "Forward Deployed
  AI Engineer" as the headline, skills from the profile template's examples). Code now checks every title, skill,
  tool, number, employer and qualification against the original resume, fixing or rejecting what doesn't match;
  the AI fact-check runs on every job and its final rejection is no longer saved; Setup warns about example skills.
- LinkedIn: the Easy Apply dialog is filled after you open it (only the dialog, never the page's search
  boxes), an Apply button that opens the employer's form in a new tab is followed, and LinkedIn's sign-up wall
  is no longer used as the apply link.
- Jora (and SEEK/Indeed/LinkedIn) job ads: the local engine opens the ad's Apply link to the employer's form instead
  of filling the job board's search box; relative apply links (Jora's `/job/rd/...`) are kept and made absolute
  instead of discarded.
- `applypilot apply --url` never matched jobs that hadn't been attempted (`apply_status` NULL).
- An empty location accept list discarded every non-remote job.
- Indeed searched the US site regardless of location.
- Scoring stored a permanent score 0 when the LLM call failed, so those jobs were never scored again.
- The scoring prompt gave the job board as the company.
- `.env.example` lines like `KEY=   # note` set the note as the value, which sent it as an API key.
- `searches.yaml` broke on job titles containing quotes.

## [0.2.0] - 2026-02-17

### Added
- **Parallel workers for discovery/enrichment** - `applypilot run --workers N` enables
  ThreadPoolExecutor-based parallelism for Workday scraping, smart extract, and detail
  enrichment. Default is sequential (1); power users can scale up.
- **Apply utility modes** - `--gen` (generate prompt for manual debugging), `--mark-applied`,
  `--mark-failed`, `--reset-failed` flags on `applypilot apply`
- **Dry-run mode** - `applypilot apply --dry-run` fills forms without clicking Submit
- **5 new tracking columns** - `agent_id`, `last_attempted_at`, `apply_duration_ms`,
  `apply_task_id`, `verification_confidence` for better apply-stage observability
- **Manual ATS detection** - `manual_ats` list in `config/sites.yaml` skips sites with
  unsolvable CAPTCHAs (e.g. TCS iBegin)
- **Qwen3 `/no_think` optimization** - automatically saves tokens when using Qwen models
- **`config.DEFAULTS`** - centralized dict for magic numbers (`min_score`, `max_apply_attempts`,
  `poll_interval`, `apply_timeout`, `viewport`)

### Fixed
- **Config YAML not found after install** - moved `config/` into the package at
  `src/applypilot/config/` so YAML files (employers, sites, searches) ship with `pip install`
- **Search config format mismatch** - wizard wrote `searches:` key but discovery code
  expected `queries:` with tier support. Aligned wizard output and example config
- **JobSpy install isolation** - removed python-jobspy from package dependencies due to
  broken numpy==1.26.3 exact pin in jobspy metadata. Installed separately with `--no-deps`
- **Scoring batch limit** - default limit of 50 silently left jobs unscored across runs.
  Changed to no limit (scores all pending jobs in one pass)
- **Missing logging output** - added `logging.basicConfig(INFO)` so per-job progress for
  scoring, tailoring, and cover letters is visible during pipeline runs

### Changed
- **Blocked sites externalized** - moved from hardcoded sets in launcher.py to
  `config/sites.yaml` under `blocked:` key
- **Site base URLs externalized** - moved from hardcoded dict in detail.py to
  `config/sites.yaml` under `base_urls:` key
- **SSO domains externalized** - moved from hardcoded list in prompt.py to
  `config/sites.yaml` under `blocked_sso:` key
- **Prompt improvements** - screening context uses `target_role` from profile,
  salary section includes `currency_conversion_note` and dynamic hourly rate examples
- **`acquire_job()` fixed** - writes `agent_id` and `last_attempted_at` to proper columns
  instead of misusing `apply_error`
- **`profile.example.json`** - added `currency_conversion_note` and `target_role` fields

## [0.1.0] - 2026-02-17

### Added
- 6-stage pipeline: discover, enrich, score, tailor, cover letter, apply
- Multi-source job discovery: Indeed, LinkedIn, Glassdoor, ZipRecruiter, Google Jobs
- Workday employer portal support (46 preconfigured employers)
- Direct career site scraping (28 preconfigured sites)
- 3-tier job description extraction cascade (JSON-LD, CSS selectors, AI fallback)
- AI-powered job scoring (1-10 fit scale with rationale)
- Resume tailoring with factual preservation (no fabrication)
- Cover letter generation per job
- Autonomous browser-based application submission via Playwright
- Interactive setup wizard (`applypilot init`)
- Cross-platform Chrome/Chromium detection (Windows, macOS, Linux)
- Multi-provider LLM support (Gemini, OpenAI, local models via OpenAI-compatible endpoints)
- Pipeline stats and HTML results dashboard
- YAML-based configuration for employers, career sites, and search queries
- Job deduplication across sources
- Configurable score threshold filtering
- Safety limits for maximum applications per run
- Detailed application results logging
