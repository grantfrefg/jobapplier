// ---------- setup: settings ----------
async function loadSettings() {
  const s = await api("/api/settings");
  $$("input[name=engine]").forEach((r) => (r.checked = r.value === s.EXECUTION_ENGINE));
  $("#provider").value = s.LLM_PROVIDER || (s.GEMINI_API_KEY.set ? "gemini" : s.OPENAI_API_KEY.set ? "openai"
    : s.ANTHROPIC_API_KEY.set ? "anthropic" : "gemini");
  $("#model").value = s.LLM_MODEL || "";
  $("#tailor-style").value = s.TAILOR_STYLE || "full";
  $("#recruiter-screen").value = s.RECRUITER_SCREEN || "auto";
  $("#look-layout").value = s.RESUME_LAYOUT || "modern";
  $("#look-accent").value = s.RESUME_ACCENT || "navy";
  $("#look-tagline").checked = s.RESUME_TAGLINE === "on";
  $("#look-tech").checked = s.RESUME_TECH_LINE === "on";
  $("#look-rights").value = s.SHOW_WORK_RIGHTS || "auto";
  $("#look-pages").value = s.RESUME_PAGES || "auto";
  refreshLookPreview();
  showLookSaved(false);
  $("#codex-model").value = s.CODEX_MODEL || "";
  showProvider(); showEngine();
  $("#daily-limit").value = s.GEMINI_DAILY_LIMIT || "";
  $("#apply-reserve").value = s.GEMINI_APPLY_RESERVE || "";
  $("#gemini-rpm").value = s.GEMINI_RPM || "";
  for (const [id, key] of [["gemini", "GEMINI_API_KEY"], ["openai", "OPENAI_API_KEY"],
                           ["anthropic", "ANTHROPIC_API_KEY"], ["capsolver", "CAPSOLVER_API_KEY"],
                           ["reed", "REED_API_KEY"]]) {
    $("#" + id).value = "";
    $("#" + id).placeholder = s[key].set ? "Saved " + s[key].hint + " (leave blank to keep)" : "Paste your key";
  }
}
$("#save-settings").addEventListener("click", () => {
  const engine = ($("input[name=engine]:checked") || {}).value || "claude_code";
  let confirmAgent = false;
  if ((engine === "claude_code" || engine === "codex") && status && engine !== status.engine) {
    confirmAgent = confirm((engine === "codex" ? "Codex" : "Claude Code") + " drives a Chrome window by itself, " +
      "fills in each application (signing up for employer accounts where needed, with the password in your " +
      "profile), and stops at the final Submit. You check everything in that window and submit it yourself. It " +
      "uses your " + (engine === "codex" ? "ChatGPT plan or OpenAI key" : "Claude subscription") + ".\n\nSwitch to it?");
    if (!confirmAgent) return;
  }
  saveSettings(engine, confirmAgent);
});
const saveSettings = (engine, confirmAgent) => guarded(async () => {
  await post("/api/settings", {
    confirm_agent: confirmAgent,
    EXECUTION_ENGINE: engine,
    LLM_PROVIDER: $("#provider").value, GEMINI_API_KEY: $("#gemini").value, OPENAI_API_KEY: $("#openai").value,
    ANTHROPIC_API_KEY: $("#anthropic").value, CODEX_MODEL: $("#codex-model").value,
    CAPSOLVER_API_KEY: $("#capsolver").value, LLM_MODEL: $("#model").value,
    GEMINI_DAILY_LIMIT: $("#daily-limit").value, GEMINI_APPLY_RESERVE: $("#apply-reserve").value,
    GEMINI_RPM: $("#gemini-rpm").value,
  });
  await loadSettings(); await refreshStatus();
}, "Settings saved");

// Provider and engine choices show only the fields that apply
const PROVIDER_INFO = {
  gemini: ["gemini-3.5-flash-lite", "Free daily allowance from Google (about 500 requests a day)."],
  openai: ["gpt-5-mini", "Uses your OpenAI API credit (pay per use; separate from a ChatGPT subscription). " +
           "Roughly 2 requests per tailored job."],
  anthropic: ["claude-opus-5-5", "Uses your Anthropic API credit (pay per use; separate from a Claude subscription). " +
              "Defaults to Claude Opus 5.5; claude-sonnet-5-5 or claude-haiku-5-5 cost less per job."],
  codex_cli: ["Codex's own default", "No API key or bill: uses your ChatGPT plan, so it shares that plan's usage " +
              "limits (a big batch can use a few hours' worth), and each step takes a few seconds longer. When the " +
              "limit is reached, the run stops and the rest waits for next time."],
  claude_cli: ["Claude Code's own default", "No API key or bill: uses your Claude plan, so it shares that plan's " +
               "usage limits (a big batch can use a few hours' worth), and each step takes a few seconds longer. " +
               "When the limit is reached, the run stops and the rest waits for next time."],
};
function showProvider() {
  const p = $("#provider").value;
  $$("[data-provider]").forEach((n) => (n.style.display = n.dataset.provider === p ? "" : "none"));
  if (p.endsWith("_cli") && !agentState) loadAgentSetup();
  $("#model").placeholder = PROVIDER_INFO[p][0] + (p.endsWith("_cli") ? "" : " (default)");
  showSubscriptionCli();
  $("#provider-note").textContent = PROVIDER_INFO[p][1];
}
// ---------- Claude Code / Codex: install, sign in and browser control with buttons ----------
// It used to be "install once in a terminal: Node.js, then npm install -g ..., then sign in": three
// programs and a console. Each part is now a button (agent_setup.py, /api/agent-setup).
const CLI_NAMES = { claude: "Claude Code", codex: "Codex" };
const CLI_INSTALL_NOTE = {
  claude: "Downloads Anthropic's official Claude Code (about 200 MB) from downloads.claude.ai, checks it " +
    "against Anthropic's published checksum, and installs it for your user.",
  codex: "Downloads OpenAI's official Codex (about 200 MB, 500 MB unpacked) from releases.openai.com, checks it " +
    "against OpenAI's published checksum, and keeps it in Jobapplier's own folder.",
};
const CLI_SIGN_IN = {
  claude: "Opens your browser on the Claude login page: use the account with your Pro or Max plan.",
  codex: "Opens your browser on the ChatGPT login page: use the account with your ChatGPT plan.",
};
let agentState = null, agentPoll = null;
function showSubscriptionCli() { renderAgentSetup(); }
function agentBoxes() {
  const e = ($("input[name=engine]:checked") || {}).value;
  const boxes = [];
  if (e === "codex" || e === "claude_code") boxes.push([$("#agent-help"), e === "codex" ? "codex" : "claude", true]);
  for (const n of $$(".sub-cli")) {
    if (n.closest("[data-provider]").style.display !== "none") boxes.push([n, n.dataset.cli, false]);
  }
  return boxes;
}
async function loadAgentSetup() {
  try { agentState = await api("/api/agent-setup"); } catch { return; }
  renderAgentSetup();
  const busy = (agentState.task && agentState.task.running) ||
    ["claude", "codex"].some((c) => agentState[c].login.running);
  clearTimeout(agentPoll);
  if (busy) agentPoll = setTimeout(loadAgentSetup, 2500);
  else if (agentState.task) refreshStatus();
}
function agentStep(n, done, title, note, ...controls) {
  return el("div", { class: "agent-step" + (done ? " done" : "") },
    el("span", { class: "step-mark" + (done ? " done" : "") }, done ? "✓" : String(n)),
    el("div", {}, el("b", {}, title), el("small", { class: "help" }, note), ...controls));
}
function askInstall(cli) {
  const name = CLI_NAMES[cli];
  if (!window.confirm("Install " + name + "?\n\n" + CLI_INSTALL_NOTE[cli])) return;
  guarded(async () => { await post("/api/agent-setup/install", { step: cli }); loadAgentSetup(); }, "Installing " + name + "…");
}
function startSignIn(cli) {
  guarded(async () => { await post("/api/agent-setup/login", { cli }); loadAgentSetup(); },
          "Your browser should open: sign in there");
}
function terminalSignIn(e, cli) {
  e.preventDefault();
  guarded(() => post("/api/agent-setup/terminal", { cli }),
          "A terminal window opened with the sign-in: follow it, then come back");
}
function setUpBrowserControl() {
  guarded(async () => { await post("/api/agent-setup/install", { step: "browser-control" }); loadAgentSetup(); },
          "Setting up browser control…");
}
function renderAgentSetup() {
  for (const [box, cli, browser] of agentBoxes()) {
    if (!agentState) { box.replaceChildren(el("small", { class: "help" }, "Checking…")); continue; }
    const s = agentState[cli], name = CLI_NAMES[cli], task = agentState.task;
    const running = !!(task && task.running);
    const install = agentStep(1, !!s.path, s.path ? name + " is installed" : "Install " + name,
      s.path ? s.path : CLI_INSTALL_NOTE[cli],
      s.path ? "" : el("button", { type: "button", class: "btn secondary", disabled: running,
                                    onclick: () => askInstall(cli) }, "Install " + name));
    const login = s.login || {};
    const signedIn = s.signed_in === true;
    const signInControls = [];
    if (s.path && !signedIn) {
      signInControls.push(el("button", { type: "button", class: "btn secondary", disabled: login.running,
        onclick: () => startSignIn(cli) }, login.running ? "Waiting for you…" : "Sign in"));
      if (login.running) {
        signInControls.push(el("small", { class: "help" }, "Approve in the browser window that opened. ",
          login.url ? el("a", { href: login.url, target: "_blank", rel: "noopener" }, "Didn't open? Open the sign-in page") : ""));
      }
      if (login.exit != null && !login.running) {
        signInControls.push(el("small", { class: "help" }, "Sign-in didn't finish. ",
          el("a", { href: "#", onclick: (e) => terminalSignIn(e, cli) }, "Sign in in a terminal window instead")));
      }
    }
    const signIn = agentStep(2, signedIn, signedIn ? "Signed in" : "Sign in",
      signedIn ? "Uses the plan this account has." : s.path ? CLI_SIGN_IN[cli] : "After installing.", ...signInControls);
    const steps = [install, signIn];
    if (browser) {
      const ready = agentState.browser_control;
      steps.push(agentStep(3, ready, ready ? "Browser control is ready" : "Set up browser control",
        ready ? "Lets " + name + " fill in forms in the app's browser."
          : "A small helper (about 10 MB) that lets " + name + " fill in forms. No Node.js needed.",
        ready ? "" : el("button", { type: "button", class: "btn secondary", disabled: running,
                                     onclick: setUpBrowserControl }, "Set up")));
    }
    let log = "";
    if (task && (running || task.returncode)) {
      log = el("pre", { class: "log", style: "height:140px" }, task.log.join("\n"));
      setTimeout(() => (log.scrollTop = log.scrollHeight));
    }
    box.replaceChildren(...steps, log);
  }
}
// The header's engine badge: the saved engine, and the one picked in Setup if it isn't saved yet
const ENGINE_NAMES = { local_playwright: "Browser engine", claude_code: "Claude Code engine", codex: "Codex engine" };
function engineBadge() {
  if (!status) return;
  const eb = $("#engine-badge"), local = status.engine === "local_playwright";
  let text = local ? "Browser engine (" + (status.provider_name || "no AI key") + ", " + status.local_model + ")"
    : ENGINE_NAMES[status.engine] || "Claude Code engine";
  const picked = ($("input[name=engine]:checked") || {}).value;
  if (picked && picked !== status.engine) text += " → " + ENGINE_NAMES[picked] + " (not saved)";
  eb.textContent = text;
  eb.className = "badge " + (picked && picked !== status.engine ? "warn" : local ? "ok" : "");
}
function showEngine() {
  engineBadge();
  const e = ($("input[name=engine]:checked") || {}).value;
  $("#codex-model-row").style.display = e === "codex" ? "" : "none";
  $("#agent-help").style.display = e === "codex" || e === "claude_code" ? "" : "none";
  if (e === "codex" || e === "claude_code") { if (agentState) renderAgentSetup(); else loadAgentSetup(); }
}
$("#provider").addEventListener("change", () => { $("#model").value = ""; showProvider(); });
$$("input[name=engine]").forEach((r) => r.addEventListener("change", showEngine));

$("#test-ai").addEventListener("click", async (e) => {
  e.target.disabled = true;
  try {
    const r = await post("/api/settings/test-ai");
    toast(r.provider_name + (r.provider.endsWith("_cli") ? " works (" : " key works (") + (r.model || "default model") + ")");
  }
  catch (err) { toast(err.message, true); }
  e.target.disabled = false;
});

// ---------- setup: resume ----------
async function loadResume() {
  const r = await api("/api/resume");
  $("#resume-text").value = r.text;
  $("#pdf-state").textContent = r.has_pdf ? "(saved; choose a file to replace)" : "(none yet)";
  $("#docx-state").textContent = r.has_docx ? "(saved; choose a file to replace)" : "(none yet)";
  resumeFiles = r;
  lookNote();
}
$("#save-resume").addEventListener("click", () => guarded(async () => {
  const fd = new FormData();
  fd.append("text", $("#resume-text").value);
  if ($("#resume-pdf").files[0]) fd.append("pdf", $("#resume-pdf").files[0]);
  if ($("#resume-docx").files[0]) fd.append("docx", $("#resume-docx").files[0]);
  const r = await post("/api/resume", fd);
  $("#resume-pdf").value = ""; $("#resume-docx").value = "";
  refreshLookPreview();
  await loadResume(); await refreshStatus();
  // The AI reads the text, not the file: say where it came from, or that it's still needed
  if (r.text_from) toast("Resume saved. Its text was read from " + r.text_from + ": check it in the box above " +
                         "and fix anything that came out jumbled.");
  else if (r.text_missing) toast("Your file is saved, but no text could be read from it (a scanned PDF?). Paste " +
                                 "your resume's text into the box: the AI reads the text, not the file.", true);
  else toast("Resume saved");
}));

// ---------- setup: searches ----------
let studentVisa = false;  // the profile says Student visa (from /api/searches)
async function loadSearches() {
  const s = await api("/api/searches");
  $("#searches-yaml").value = s.yaml;
  if (s.exists && s.simple) {
    $("#s-location").value = s.simple.location;
    $("#s-country").value = s.simple.country;
    $("#s-remote").checked = s.simple.include_remote;
    $("#s-roles").value = s.simple.roles.join(", ");
    $("#s-exclude").value = (s.simple.exclude_titles || []).join(", ");
    $("#s-jobtype").value = s.simple.job_type || "";
    showCountry();
  } else if (s.student_visa && !s.exists) {
    $("#s-jobtype").value = "student";  // a new search starts with what fits a student visa
  }
  studentVisa = !!s.student_visa;
  showStudentHint();
}
function showStudentHint() {
  $("#s-student-hint").style.display = studentVisa && $("#s-jobtype").value !== "student" ? "" : "none";
  // a student wants internships and graduate roles: don't suggest skipping them
  $("#s-exclude").placeholder = studentVisa ? "senior, lead, principal, manager" : "intern, graduate, senior director";
}
$("#s-jobtype").addEventListener("change", showStudentHint);
$("#s-student-use").addEventListener("click", (e) => {
  e.preventDefault();
  $("#s-jobtype").value = "student";
  $("#s-jobtype").dispatchEvent(new Event("change", { bubbles: true }));  // marks the step unsaved too
});
function showCountry() {
  const uk = ["uk", "united kingdom"].includes($("#s-country").value);
  $("#uk-search").style.display = uk ? "" : "none";
  $("#s-location").placeholder = uk ? "e.g. London" : "e.g. Sydney, NSW";
}
$("#s-country").addEventListener("change", showCountry);
$("#save-searches").addEventListener("click", () => guarded(async () => {
  if ($("#reed").value.trim()) { await post("/api/settings", { REED_API_KEY: $("#reed").value.trim() }); }
  await post("/api/searches", {
    location: $("#s-location").value, country: $("#s-country").value, include_remote: $("#s-remote").checked,
    roles: $("#s-roles").value.split(","),
    exclude_titles: $("#s-exclude").value.split(","), job_type: $("#s-jobtype").value,
  });
  await loadSearches(); await refreshStatus();
}, "Job search saved"));
$("#save-yaml").addEventListener("click", () => guarded(async () => {
  await post("/api/searches", { yaml: $("#searches-yaml").value }); await refreshStatus();
}, "searches.yaml saved"));

// ---------- setup: profile (form generated from the template's shape) ----------
const REQUIRED = new Set(["personal.full_name", "personal.email", "personal.phone"]);
// What each part of the profile is for, and why it's asked (shown in the form; the Guide says more)
const PROFILE_SECTIONS = {
  personal: "Typed into application forms. Your name, city and state, email, phone and LinkedIn (plus GitHub or " +
    "a portfolio, if you add them) also head every resume. With the browser engine the AI only ever sees placeholders for your name, contact " +
    "details and address; the real values are typed in on this computer.",
  work_authorization: "Australian employers screen on this first. It answers the work-rights questions on forms, " +
    "goes on your resume (e.g. \"Australian Citizen\"), and makes jobs you can't take (citizens only, a " +
    "clearance you don't hold, sponsorship not offered) score low, so you don't waste time on them. If you " +
    "need sponsorship, cover letters say so in one plain sentence.",
  availability: "Answers notice-period, start-date, relocation and driver's licence questions. Full-time / " +
    "contract and relocation also feed the score: e.g. a contract-only role scores low if you don't want " +
    "contracts. A cover letter mentions your notice period or start date only when the ad asks, and says in " +
    "one plain sentence if you'd relocate for a role in another city.",
  compensation: "Base salary in AUD, excluding super. Answers salary questions and marks down ads that pay less " +
    "than your minimum. Never put on your resume or cover letter. See Guide → Salary.",
  experience: "Tells the scorer what level you're aiming at (far too senior or junior scores low). Your current " +
    "job title is the only title a resume headline may use, and the education level goes on the resume's " +
    "education line.",
  skills_boundary: "The most important list for tailoring. A tailored resume or cover letter may only name a " +
    "skill or tool that is in your resume or in this list. Add every one you really use, including ones " +
    "your resume doesn't mention, so tailored resumes can show them in the ad's own words (that's what " +
    "ATS keyword searches look for). Leave out anything you couldn't talk about in an interview.",
  resume_facts: "Checks that keep tailored resumes honest. Employers and the university listed here must " +
    "appear in every tailored resume (a draft that drops one is rejected); projects and real numbers " +
    "(\"cut costs 30%\") can be quoted. Use only what's in your resume; leave a box empty if unsure.",
  eeo_voluntary: "Optional diversity questions some forms ask. \"Prefer not to say\" is always fine; these are " +
    "only used to answer those questions.",
};
const PROFILE_FIELDS = {
  "personal.password": "Only for the Claude Code and Codex engines, to sign in to or create employer accounts. " +
    "The browser engine never sends or types it: leave it blank if you use that one.",
  "personal.preferred_name": "Signs your cover letters, and answers \"preferred name\" questions.",
  "personal.address": "Only typed into forms that ask for it; never on your resume.",
  "personal.city": "With the state, goes on your resume and decides which jobs count as local.",
  "work_authorization.work_permit_type": "Shown on your resume, e.g. \"Australian Citizen\" or \"Permanent Resident\".",
  "work_authorization.course_end": "e.g. 11/2027. Jobs are scored for your hours limit until then.",
  "work_authorization.study_level": "Sets your hours limit while studying.",
  "work_authorization.post_study_visa": "e.g. 485 or Graduate visa: full work rights after your course.",
  "work_authorization.security_clearance": "Jobs needing a clearance you don't hold score low. " +
    "\"Willing to obtain\" is answered yes only for citizens.",
  "availability.earliest_start_date": "e.g. Immediately, or a date (DD/MM/YYYY).",
  "compensation.salary_expectation": "What you ask for when the ad gives no pay.",
  "compensation.salary_range_min": "Your minimum: the lowest base salary you'd accept. Never answered below this, " +
    "and ads paying less score 5 at most.",
  "compensation.salary_range_max": "The top of the range, when a form asks for one.",
  "compensation.currency_conversion_note": "Optional: how to handle ads in another currency.",
  "experience.years_of_experience_total": "Answers \"years of experience\" and sets the seniority you're scored for.",
  "experience.current_job_title": "Your real current title. Resume headlines use this, never the job's title.",
  "experience.target_role": "The kind of role you want, e.g. Performance Marketing Manager or Senior Data " +
    "Engineer. Guides scoring.",
  "experience.field": "Only if your industry isn't listed (choose Other): your field in a few words, e.g. " +
    "Business analysis, Nursing, Law. Left empty, the AI works it out from your resume.",
  "resume_facts.real_metrics": "Numbers from your resume the writer may use, e.g. 30% cost reduction.",
};
const PROFILE_KEY_SECTIONS = new Set(["skills_boundary"]);
const SECTION_NAMES = { personal: "About you", work_authorization: "Work rights", availability: "Availability",
                        compensation: "Salary", experience: "Experience", resume_facts: "Facts every resume keeps",
                        eeo_voluntary: "Diversity questions (optional)" };
const FIELD_LABELS = {
  "personal.full_name": "Full name", "personal.password": "Password for job sites", "personal.address": "Street address",
  "personal.province_state": "State or region", "personal.postal_code": "Postcode", "personal.linkedin_url": "LinkedIn URL",
  "personal.github_url": "GitHub URL", "personal.portfolio_url": "Portfolio URL", "personal.website_url": "Website",
  "work_authorization.legally_authorized_to_work": "Allowed to work here",
  "work_authorization.require_sponsorship": "Need visa sponsorship",
  "work_authorization.work_permit_type": "Citizenship or visa",
  "availability.available_for_full_time": "Want full-time work", "availability.available_for_contract": "Want contract work",
  "availability.drivers_licence": "Driver's licence",
  "compensation.salary_expectation": "Expected salary", "compensation.salary_currency": "Currency",
  "compensation.salary_range_min": "Minimum salary", "compensation.salary_range_max": "Maximum salary",
  "compensation.currency_conversion_note": "Pay in other currencies (note)",
  "experience.years_of_experience_total": "Years of experience", "experience.education_level": "Highest education",
  "experience.target_role": "Role you want",
  "resume_facts.preserved_companies": "Employers every resume must keep",
  "resume_facts.preserved_projects": "Projects to keep", "resume_facts.preserved_school": "University or school",
  "resume_facts.real_metrics": "Real numbers you can quote",
  "eeo_voluntary.aboriginal_or_torres_strait_islander": "Aboriginal or Torres Strait Islander",
  "eeo_voluntary.disability_status": "Disability", "eeo_voluntary.race_ethnicity": "Ethnicity",
  "work_authorization.course_end": "Course ends (MM/YYYY)",
  "work_authorization.study_level": "Course level",
  "work_authorization.post_study_visa": "Visa after your course",
};

let skillLayouts = {};  // industry -> [[profile key, examples], ...] (applypilot/industries.py)
let templateSkills = new Set();  // the profile template's example skills (now or before), lower case
let profileHints = {};  // "section.key" -> an example shown greyed out in the empty box

// The skill boxes for an industry: its own boxes, plus any other saved box that holds skills of yours
// (marked "from another field"), so switching industry never loses what you typed. A box from another
// field holding only the template's example skills (Python, React... before 0.13.1) is dropped: they
// were never yours. No industry: the boxes as saved.
function skillFields(industry, values) {
  const layout = skillLayouts[industry];
  if (!layout) return Object.entries(values).map(([key, value]) => [key, value, ""]);
  const out = layout.map(([key, examples]) => [key, values[key] || [], examples]);
  for (const [key, value] of Object.entries(values)) {
    if (layout.some(([k]) => k === key) || !value.length) continue;
    if (value.every((v) => templateSkills.has(v.toLowerCase()))) continue;
    out.push([key, value, "", true]);
  }
  return out;
}
function skillBoxes(industry, values, options, numbers) {
  return skillFields(industry, values).map(([key, value, examples, other]) => {
    const box = profileField("skills_boundary." + key, value, options, numbers, examples);
    if (other) {
      const label = box.querySelector("label");
      label.append(" ", el("span", { class: "muted" }, "(from another field) "),
        el("a", { href: "#", title: "Remove this box and its skills (when you save the profile)",
                  onclick: (e) => { e.preventDefault(); box.remove(); } }, "remove"));
    }
    return box;
  });
}

// Your industry, at the top of the skills: it sets the boxes, so it's asked for where you'll see that
function industryBlock(form) {
  const pick = form.querySelector('[data-path="experience.industry"]');
  if (!pick) return null;
  const pickRow = pick.closest("div"), fieldRow = form.querySelector('[data-path="experience.field"]')?.closest("div");
  const note = el("p", { class: "industry-note" });
  const block = el("div", { class: "industry-pick" }, el("b", {}, "Your industry"), note, pickRow, fieldRow || "");
  const show = () => {
    const none = !pick.value;
    block.classList.toggle("missing", none);
    note.textContent = none
      ? "Choose your industry first: the skill boxes below change to match it, with examples for your field."
      : "Sets the skill boxes below (with examples for your field), how tailored resumes group your skills, " +
        "and the field the scorer is told. Change it and the boxes change.";
    if (fieldRow) fieldRow.style.display = !pick.value || pick.value === "Other" ? "" : "none";
  };
  show();
  return { block, pick, show };
}

function profileField(path, value, options, numbers, examples = "") {
  const key = path.split(".")[1];
  const isList = Array.isArray(value);
  const type = key.includes("password") ? "password" : key === "email" ? "email" : "text";
  const id = "p-" + path.replace(".", "-");
  const label = el("label", { for: id }, (FIELD_LABELS[path] || human(key)) + (REQUIRED.has(path) ? " *" : "") +
    (isList ? " (comma separated)" : ""));
  let input;
  if (options[path]) {
    // A fixed set of answers: a drop-down, so the wording is always one the app understands
    const current = String(value ?? "");
    const known = options[path].some((o) => o.value === current);
    input = el("select", { id, "data-path": path },
      ...(known ? [] : [el("option", { value: current, selected: true }, (current || "(empty)") + " (pick one)")]),
      ...options[path].map((o) => el("option", { value: o.value, selected: o.value === current }, o.label)));
  } else {
    input = el("input", { id, type: numbers.includes(path) ? "number" : type, "data-path": path,
                          "data-list": isList ? "1" : false, min: numbers.includes(path) ? "0" : false,
                          value: isList ? value.join(", ") : String(value ?? ""),
                          placeholder: profileHints[path] ? "e.g. " + profileHints[path] : false });
  }
  const help = PROFILE_FIELDS[path] || (examples ? "e.g. " + examples : "");
  return el("div", {}, label, input, help ? el("small", { class: "help" }, help) : "");
}

function currentSkills() {
  const out = {};
  for (const input of document.querySelectorAll('#profile-form [data-path^="skills_boundary."], #skills-slot [data-path^="skills_boundary."]')) {
    out[input.dataset.path.split(".")[1]] = input.value.split(",").map((v) => v.trim()).filter(Boolean);
  }
  return out;
}

async function loadProfile() {
  const { profile, options = {}, numbers = [], skills_confirmed = false, skill_layouts = {},
          template_skills = [], hints = {} } = await api("/api/profile");
  skillLayouts = skill_layouts;
  profileHints = hints;
  templateSkills = new Set(template_skills);
  $("#skills-confirmed").checked = skills_confirmed;
  const form = $("#profile-form");
  form.after($("#skills-confirmed").closest("label"));  // it moves into the skills (below); keep it on a reload
  form.replaceChildren();
  const industry = (profile.experience || {}).industry || "";
  for (const [section, fields] of Object.entries(profile)) {
    if (typeof fields !== "object" || Array.isArray(fields)) continue;
    const box = el("div", { class: "fields", id: "profile-" + section });
    if (section === "skills_boundary") box.append(...skillBoxes(industry, fields, options, numbers));
    else for (const [key, value] of Object.entries(fields)) box.append(profileField(section + "." + key, value, options, numbers));
    form.append(el("fieldset", { class: PROFILE_KEY_SECTIONS.has(section) ? "key" : "" },
      el("legend", {}, section === "skills_boundary" ? "Your industry and skills (the most important part for tailoring)"
                                                     : SECTION_NAMES[section] || human(section)),
      PROFILE_SECTIONS[section] ? el("p", { class: "why" }, PROFILE_SECTIONS[section]) : "", box));
  }
  // Course end, study level and the visa after it only matter on a student visa: shown just then
  const permit = form.querySelector('[data-path="work_authorization.work_permit_type"]');
  const studentRows = ["course_end", "study_level", "post_study_visa"]
    .map((k) => form.querySelector(`[data-path="work_authorization.${k}"]`)?.closest("div")).filter(Boolean);
  const showStudent = () => studentRows.forEach((r) => {
    r.style.display = permit && /student/i.test(permit.value) ? "" : "none";
  });
  if (permit) { permit.addEventListener("change", showStudent); showStudent(); }
  // Your industry moves to the top of the skills (from Experience); choosing one shows its skill boxes,
  // and skills already typed move with their box or stay in theirs
  const ind = industryBlock(form), skills = document.getElementById("profile-skills_boundary");
  if (skills) {
    // Industry and skills first: they matter most (tailoring may only name skills from here), and the
    // "My skills list is accurate" tick sits with them
    const fieldset = skills.closest("fieldset");
    $("#skills-slot").replaceChildren(fieldset);  // its own Setup step
    fieldset.append($("#skills-confirmed").closest("label"));
  }
  if (ind && skills) {
    skills.before(ind.block);
    ind.pick.addEventListener("change", () => {
      ind.show();
      skills.replaceChildren(...skillBoxes(ind.pick.value, currentSkills(), options, numbers));
    });
  }
  shortenHelp($("#tab-setup"));
}
const saveProfile = () => guarded(async () => {
  const out = {};
  for (const input of $$("#profile-form [data-path], #skills-slot [data-path]")) {
    const [section, key] = input.dataset.path.split(".");
    out[section] ??= {};
    out[section][key] = input.dataset.list
      ? input.value.split(",").map((v) => v.trim()).filter(Boolean) : input.value.trim();
  }
  out.skills_confirmed = $("#skills-confirmed").checked;
  const r = await post("/api/profile", out); await refreshStatus();
  if (out.work_authorization && "work_permit_type" in out.work_authorization) {  // the search step's student hint
    studentVisa = /student/i.test(out.work_authorization.work_permit_type);
    showStudentHint();
  }
  const missing = r.contact_missing || [];
  // Saved either way; say what's still needed rather than refusing (the skills step comes first)
  toast(missing.length ? "Saved. Still needed in Your profile: your " + missing.join(", ") : "Profile saved");
});
$("#save-profile").addEventListener("click", saveProfile);
$$(".save-profile").forEach((b) => b.addEventListener("click", saveProfile));

// ---------- setup: your writing ----------
async function loadWriting() {
  const w = await api("/api/writing-sample");
  $("#writing-sample").value = w.text;
  $("#writing-state").textContent = w.text ? "Cover letters follow this voice." : "";
}
$("#save-writing").addEventListener("click", () => guarded(async () => {
  await post("/api/writing-sample", { text: $("#writing-sample").value }); await loadWriting();
}, "Saved"));
let resumeFiles = {};
const THUMB_NAMES = { modern: "Modern", classic: "Classic", compact: "Compact", traditional: "Traditional",
                      mine: "Match my resume", word: "My Word file" };
function buildLookThumbs() {
  const box = $("#look-thumbs"), accent = $("#look-accent").value, current = $("#look-layout").value;
  box.replaceChildren(...Object.entries(THUMB_NAMES).map(([value, name]) => {
    const frame = el("iframe", { title: name + " layout", loading: "lazy", tabindex: "-1",
      src: `/api/resume-preview?layout=${value}&accent=${accent}&t=${Date.now()}` });
    frame.addEventListener("load", () => lookMargins(frame));
    const button = el("button", { type: "button", class: "look-thumb", role: "radio",
      "aria-checked": String(value === current), title: "See " + name + " full size",
      onclick: () => showLookFull(value) },
      el("div", { class: "frame" }, frame), el("span", {}, name + (value === current ? " (in use)" : "")));
    return button;
  }));
  scaleLookThumbs();
}
// Every preview is the real page (794px = A4 at 96dpi) scaled to its box, so it looks like the PDF
function scaleLookThumbs() {
  for (const f of document.querySelectorAll(".look-thumb iframe, .look-page iframe, .look-full iframe")) {
    if (f.parentElement.clientWidth) f.style.transform = `scale(${f.parentElement.clientWidth / 794})`;
  }
}
// The page's real length (a two-page resume): its box grows to fit, so nothing is cut off
// The PDF's margins come from its @page rule, which a browser page ignores: apply them (the last rule wins)
function lookMargins(f) {
  try {
    const doc = f.contentDocument;
    let margin = "";
    for (const sheet of doc.styleSheets) for (const rule of sheet.cssRules)
      if (rule.type === CSSRule.PAGE_RULE && rule.style.margin) margin = rule.style.margin;
    if (margin) doc.body.style.padding = margin;
  } catch (e) { /* not loaded yet */ }
}
function fitLookPages(f) {
  lookMargins(f);
  try {
    const h = Math.max(1123, f.contentDocument.documentElement.scrollHeight);
    f.style.height = h + "px"; f.parentElement.style.aspectRatio = `794 / ${h}`;
  } catch (e) { /* not loaded yet */ }
  scaleLookThumbs();
}
// Also when the Setup tab is first shown (a hidden tab has no width to scale to)
if (window.ResizeObserver) {
  const watch = new ResizeObserver(scaleLookThumbs);
  watch.observe($("#look-thumbs")); watch.observe($("#look-page"));
} else window.addEventListener("resize", scaleLookThumbs);
$("#look-preview").addEventListener("load", () => fitLookPages($("#look-preview")));
// Full size: the layout in use (the preview), or a thumbnail's layout with "Use this layout"
function showLookFull(layout) {
  const current = $("#look-layout").value, picked = typeof layout === "string" ? layout : current;
  const src = picked === current && typeof layout !== "string" ? $("#look-preview").src
    : `/api/resume-preview?layout=${picked}&accent=${$("#look-accent").value}&t=${Date.now()}`;
  const frame = el("iframe", { title: "Resume preview, full size", tabindex: "-1", src });
  const close = () => { dialog.close(); dialog.remove(); };
  const use = picked === current ? el("span", { class: "muted" }, "In use")
    : el("button", { class: "btn", type: "button", onclick: () => {
        $("#look-layout").value = picked; $("#look-layout").dispatchEvent(new Event("change")); close();
      } }, "Use this layout");
  const dialog = el("dialog", { class: "look-full" },
    el("div", { class: "bar" }, el("b", {}, THUMB_NAMES[picked] || picked),
      el("div", { class: "row", style: "margin:0;gap:8px;align-items:center" }, use,
        el("button", { class: "btn secondary", type: "button", onclick: close }, "Close"))),
    el("span", { class: "frame" }, frame));
  dialog.addEventListener("click", (e) => { if (e.target === dialog) close(); });  // click outside the page
  dialog.addEventListener("close", () => dialog.remove());
  frame.addEventListener("load", () => fitLookPages(frame));
  document.body.append(dialog); dialog.showModal(); scaleLookThumbs();
}
$("#look-page").addEventListener("click", showLookFull);
$("#look-enlarge").addEventListener("click", showLookFull);
function refreshLookPreview() {
  $("#look-preview").src = "/api/resume-preview?t=" + Date.now(); lookNote(); buildLookThumbs();
}
function lookNote() {
  const layout = $("#look-layout").value, note = $("#look-note");
  const text = layout === "mine" ? (resumeFiles.has_style
      ? "Copies the fonts, sizes, colours, headings, rules, bullets and margins of the resume PDF you uploaded, as one "
        + "column. Close, not identical: a two-column or graphic design comes out as its one-column version."
      : "Upload your resume PDF (Your resume, above) first. Until then this looks like Modern.")
    : layout === "word" ? (resumeFiles.has_docx
      ? "Tailored summaries, skills and bullets are written into a copy of your Word file, so the design stays "
        + "exactly yours, and the .docx is what's uploaded (Seek, LinkedIn and most job sites take it). Titles, "
        + "employers, dates, education and your header stay as you wrote them. The preview shows the PDF copy, "
        + "which follows your PDF's design if you uploaded one."
      : "Upload your resume as a Word file (Your resume, above) first. Until then PDFs are used.")
    : "";
  note.textContent = text; note.style.display = text ? "" : "none";
  $("#look-accent").closest("label").style.display = ["mine", "word"].includes(layout) ? "none" : "";
}
// There's no Save button here: every change saves at once. Say so, with what's in use, so it doesn't look like
// nothing happened (clicking a preview only opens it full size; "Use this layout" there picks it)
function showLookSaved(justSaved) {
  const layout = $("#look-layout").value;
  const colour = ["mine", "word"].includes(layout) ? "" : ", " + $("#look-accent").selectedOptions[0].textContent.toLowerCase();
  $("#look-saved").replaceChildren(
    el("b", {}, (justSaved ? "✓ Saved. " : "") + "In use: " + (THUMB_NAMES[layout] || layout) + colour + "."),
    " Changes here save as you make them, so there's no Save button. Click a preview to see it full size, then " +
    "\"Use this layout\" to pick it.");
  $("#look-saved").classList.toggle("just-saved", !!justSaved);
}
for (const id of ["look-layout", "look-accent", "look-tagline", "look-tech", "look-rights", "look-pages"]) {
  $("#" + id).addEventListener("change", () => guarded(async () => {
    await post("/api/settings", {
      RESUME_LAYOUT: $("#look-layout").value, RESUME_ACCENT: $("#look-accent").value,
      RESUME_TAGLINE: $("#look-tagline").checked ? "on" : "off",
      RESUME_TECH_LINE: $("#look-tech").checked ? "on" : "off", SHOW_WORK_RIGHTS: $("#look-rights").value,
      RESUME_PAGES: $("#look-pages").value });
    refreshLookPreview();
    showLookSaved(true);
  }, "Resume look saved (applies to new PDFs; Run a step again → PDF restyles the rest)"));
}
// ---------- setup: your stories ----------
let storyQuestions = {};
function storyRow(story = {}) {
  const question = el("select", { class: "story-question", style: "width:100%" },
    ...Object.entries(storyQuestions).map(([k, q]) => el("option", { value: k }, q)));
  question.value = story.question || "proud";
  const row = el("div", { class: "story", style: "border:1px solid var(--border);border-radius:8px;padding:10px;margin:8px 0" },
    el("input", { type: "text", class: "story-role", style: "width:100%",
                  placeholder: "Which job? e.g. Acme Freight (Operations Analyst)", value: story.role || "" }),
    question,
    el("textarea", { class: "story-answer", rows: "4", placeholder: "What happened, what you did, how it turned out. "
                     + "Specific details and real numbers help most." }, story.answer || ""),
    el("button", { class: "btn secondary", onclick: () => row.remove() }, "Remove"));
  return row;
}
async function loadStories() {
  const data = await api("/api/stories");
  storyQuestions = data.questions;
  $("#stories").replaceChildren(...(data.stories.length ? data.stories : [{}]).map(storyRow));
  $("#stories-state").textContent = data.stories.length
    ? `${data.stories.length} saved: letters and form answers can use them.` : "";
}
$("#add-story").addEventListener("click", () => $("#stories").append(storyRow()));
$("#save-stories").addEventListener("click", () => guarded(async () => {
  const stories = [...document.querySelectorAll("#stories .story")].map((r) => ({
    role: r.querySelector(".story-role").value, question: r.querySelector(".story-question").value,
    answer: r.querySelector(".story-answer").value }));
  await post("/api/stories", { stories }); await loadStories();
}, "Stories saved (used by the next cover letters and applications)"));
$("#tailor-style").addEventListener("change", () => guarded(() =>
  post("/api/settings", { TAILOR_STYLE: $("#tailor-style").value }),
  $("#tailor-style").value === "light" ? "Light touch: resumes keep your own words (applies to the next tailoring)"
                                       : "Full rewrite (applies to the next tailoring)"));
$("#recruiter-screen").addEventListener("change", () => guarded(() =>
  post("/api/settings", { RECRUITER_SCREEN: $("#recruiter-screen").value }),
  $("#recruiter-screen").value === "manual" ? "Recruiter screen: only when you press it on a job"
                                            : "Recruiter screen: after tailoring (2 AI requests per new job)"));

// ---------- setup: saved answers ----------
async function loadAnswers() {
  const rows = await api("/api/answers");
  $("#answers").replaceChildren(...rows.map((a) => el("tr", {},
    el("td", {}, a.question), el("td", {}, a.answer),
    el("td", { class: "muted" }, a.source === "user" ? "You" : "AI"),
    el("td", { class: "muted" }, String(a.uses || 0)),
    el("td", {}, el("button", { class: "btn secondary", onclick: () => guarded(async () => {
      await post("/api/answers/delete", { question_key: a.question_key }); loadAnswers(); }, "Answer deleted") },
      "Delete")))));
  $("#answers-empty").textContent = rows.length ? "" :
    "Nothing saved yet. Answers are remembered as you apply.";
}

