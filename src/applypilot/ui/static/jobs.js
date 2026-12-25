// ---------- find jobs ----------
const STAGES = ["discover", "enrich", "score", "tailor", "cover", "pdf", "screen"];
const STAGE_NAMES = { discover: "Discover", enrich: "Get full ads", score: "Score", tailor: "Tailor",
                      cover: "Cover letters", pdf: "Make PDFs", screen: "Recruiter screen" };
const STAGE_HELP = {
  discover: "Search the job boards for new jobs (no AI)",
  enrich: "Get each job's full description and application link",
  score: "Rate each job 1-10 against your resume (1 AI request per 10 jobs)",
  tailor: "Write a tailored resume and cover letter for jobs at or above the minimum score (about 2 requests per job)",
  cover: "Cover letters for jobs tailored before letters came with the resume",
  pdf: "Make the A4 PDFs you upload (no AI)",
  screen: "Rate each new resume as an employer's AI screener might (2 AI requests per job; skipped when " +
          "Recruiter screen is set to only when you press it)",
};
$("#stage-boxes").replaceChildren(...STAGES.map((s) =>
  el("label", { class: "choice", style: "margin:0", title: STAGE_HELP[s] },
    el("input", { type: "checkbox", value: s, checked: true }), STAGE_NAMES[s])));
$$("#stage-boxes input").forEach((b) => b.addEventListener("change", () => (b.dataset.was = b.checked ? "on" : "off")));
// Choosing jobs yourself: Run doesn't tailor; "Tailor ticked jobs" does, for the ticked ones only
const CHOSEN_STAGES = ["tailor", "cover"];
function showChooseMode() {
  const on = $("#choose-mode").checked;
  for (const box of $$("#stage-boxes input")) {
    if (!CHOSEN_STAGES.includes(box.value)) continue;
    box.disabled = on;
    if (on) box.checked = false; else if (box.dataset.was !== "off") box.checked = true;
    box.parentElement.style.display = on ? "none" : "";
  }
  let note = $("#chosen-note");
  if (!note) {
    note = el("span", { id: "chosen-note", class: "muted chosen-note" },
      "Tailor and Cover letters run when you press Tailor ticked jobs (below).");
    $("#stage-boxes").append(note);
  }
  note.style.display = on ? "" : "none";
}
try { $("#choose-mode").checked = localStorage.getItem("ap-choose") !== "0"; } catch {}
$("#choose-mode").addEventListener("change", () => {
  try { localStorage.setItem("ap-choose", $("#choose-mode").checked ? "1" : "0"); } catch {}
  showChooseMode();
});
showChooseMode();

$("#run-pipeline").addEventListener("click", () => guarded(async () => {
  const stages = $$("#stage-boxes input:checked").map((i) => i.value);
  if (!stages.length) throw new Error("Tick at least one step");
  await post("/api/pipeline", {
    stages: stages.length === STAGES.length ? [] : stages,
    min_score: Number($("#min-score").value || 7), validation: $("#validation").value,
  });
  pollPipeline();
}));
$("#stop-pipeline").addEventListener("click", () => guarded(() => post("/api/pipeline/stop")));

// ---------- add a job you found yourself ----------
async function addJob(score) {
  const added = await post("/api/jobs/add", {
    url: $("#add-url").value, title: $("#add-title").value, company: $("#add-company").value,
    location: $("#add-location").value, description: $("#add-text").value });
  for (const id of ["#add-url", "#add-title", "#add-company", "#add-location", "#add-text"]) $(id).value = "";
  await refreshStatus();
  const tick = added.stages.map((st) => STAGE_NAMES[st]).join(" and ");  // Score, or Get full ads and Score
  if (!score) return "Added. To score it, tick only " + tick + " above and press Run (it skips jobs already done).";
  try {
    await post("/api/pipeline", { stages: added.stages, min_score: Number($("#min-score").value || 7) });
  } catch (e) {  // e.g. another run is going: the job is saved either way
    return "Added, but not scored yet (" + e.message + "). To score it later, tick only " + tick + " above and press Run.";
  }
  pollPipeline();
  return "Added. Scoring it now: it shows under Choose jobs to tailor when that's done.";
}
for (const [id, score] of [["#add-score", true], ["#add-only", false]]) {
  $(id).addEventListener("click", async () => {
    try { toast(await addJob(score)); } catch (e) { toast(e.message, true); }
  });
}

let lastLogLen = -1, wasRunning = false, lastTask = null;
async function pollPipeline() {
  let t; try { t = await api("/api/pipeline"); } catch { return; }
  lastTask = t;
  $("#run-pipeline").disabled = t.running;
  $("#stop-pipeline").disabled = !t.running;
  $("#rerun-all").disabled = t.running;
  $("#rerun-step").disabled = t.running;
  $("#pipeline-state").replaceChildren(t.running ? el("span", { class: "spinner" }) : "",
    t.running ? "Running: " + t.label : t.label ? (t.returncode === 0 ? "Finished" : "Stopped (exit " + t.returncode + ")") : "");
  // Typing in the window while Claude Code / Codex works sends its key presses to the wrong place
  const agent = t.running && /^Apply \((Claude Code|Codex)\)/.exec(t.label || "");
  $("#agent-hint").style.display = agent ? "" : "none";
  if (agent) $("#agent-hint").textContent = agent[1] + " is filling in the form in the Chrome window. Please don't " +
    "type or click in that window until the log says it's ready: your clicks move where its typing goes. To take " +
    "over instead, press Stop and finish the form yourself.";
  const log = $("#pipeline-log");
  if (t.log.length !== lastLogLen) {
    const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
    log.textContent = t.log.join("\n") || "Nothing has run yet. Press Run and the progress shows here.";
    log.classList.toggle("idle", !t.log.length && !t.running);
    if (atBottom) log.scrollTop = log.scrollHeight;
    lastLogLen = t.log.length;
  }
  if (wasRunning && !t.running) { refreshStatus(); loadJobs(); loadChoose(); }
  wasRunning = t.running;
  if (chooseJobs.length) chooseCounts();
}

// ---------- jobs scoring 1-2 are hidden unless you ask ----------
// Overseas, citizens only, a clearance you don't hold, another field: a 1 or 2 is almost never worth applying
// to, and they crowded the lists. They're kept (a misread location can be checked) and a line shows how many.
// A job you've tailored or applied to always shows.
const LOW_SCORE = 2;
const showLow = { choose: false, apply: false };
const isLow = (j) => j.fit_score != null && j.fit_score <= LOW_SCORE && !j.tailored && !j.applied_at && !j.redo_requested;
// A job marked to be (re)written is only locked while a run that writes documents is going: a run that stopped
// early used to leave it marked and unclickable, and any other run (Discover, Score) locked it too
const writing = (j) => !!j.redo_requested && !!(lastTask && lastTask.writes);
function lowNote(n, list, reload) {
  if (!n) return "";
  const shown = showLow[list];
  return el("p", { class: "muted low-note" },
    shown ? "Showing " + n + " job" + (n === 1 ? "" : "s") + " that scored 2 or less. "
          : n + " job" + (n === 1 ? "" : "s") + " hidden: scored 2 or less (for example overseas, citizens only, " +
            "another field, or a title you chose to skip). ",
    el("a", { href: "#", onclick: (e) => { e.preventDefault(); showLow[list] = !shown; reload(); } },
       shown ? "Hide them" : "Show them"));
}

// ---------- choose jobs to tailor ----------
const picks = new Map();  // url -> ticked, for jobs you ticked or unticked yourself
let chooseJobs = [];
const minScore = () => Number($("#min-score").value || 7);
const ticked = (j) => picks.has(j.url) ? picks.get(j.url) : $("#choose-view").value === "choose" && j.fit_score >= minScore();
function chooseCounts() {
  const n = chooseJobs.filter((j) => !writing(j) && ticked(j)).length;
  const skipped = $("#choose-view").value === "skipped";
  const t = $("#tailor-chosen");
  t.textContent = n ? "Tailor ticked jobs (" + n + ")" : "Tailor ticked jobs";
  t.disabled = !n || (lastTask && lastTask.running);
  t.title = n ? "About " + 2 * n + " AI requests" : "";
  $("#choose-hint").textContent = n || !chooseJobs.length ? "" : "Tick jobs below to tailor them";
  $("#skip-chosen").textContent = skipped ? "Put back ticked" : "Skip ticked";
  $("#skip-chosen").disabled = !n;
}
// Found jobs that aren't scored yet are listed nowhere but Apply → All jobs: say so where people look
function unscoredNote() {
  const s = (status && status.stats) || {};
  const waiting = (s.total || 0) - (s.scored || 0);
  if (waiting <= 0) return "";
  return waiting + " job(s) found, not scored yet. Scoring rates them against your resume (about 1 AI " +
    "request per 10 jobs): tick Score and press Run, or use Run a step again → Score again. They're listed " +
    "here once scored; to see them all now, open Apply → All jobs.";
}
async function loadChoose() {
  const view = $("#choose-view").value;
  let found;
  try { found = await api("/api/jobs?view=" + view); } catch (e) { return toast(e.message, true); }
  const low = found.filter(isLow);
  chooseJobs = showLow.choose ? found : found.filter((j) => !isLow(j));  // Tick all / Tailor only see these
  $("#choose-low").replaceChildren(lowNote(low.length, "choose", loadChoose));
  $("#choose-jobs").replaceChildren(...chooseJobs.map((j) => {
    const box = el("input", { type: "checkbox", disabled: writing(j),
      onchange: () => { picks.set(j.url, box.checked); chooseCounts(); } });
    box.checked = !writing(j) && ticked(j);
    const notes = [];
    if (writing(j)) notes.push("Being tailored…");
    else if (j.redo_requested) notes.push("Waiting to be tailored (the last run stopped first): tick it and press " +
                                          "Tailor ticked jobs, or Skip it");
    else if (TAILOR_FAILED[j.tailor_status]) notes.push("Tried before: " + TAILOR_FAILED[j.tailor_status]);
    if (j.own_cover) notes.push("Has your own cover letter");
    return el("tr", {},
      el("td", {}, box),
      el("td", { class: "score" }, j.fit_score ?? "–"),
      el("td", {}, el("a", { href: webLink(j.link), target: "_blank", rel: "noopener" }, j.title || j.link),
        el("div", { class: "muted" }, [j.company, j.site, j.location, j.salary, j.applicants].filter(Boolean).join(" · ")),
        notes.length ? el("div", { class: "muted", title: TAILOR_FAILED[j.tailor_status] ? tailorHelp(j) : "" },
          notes.join(" · ")) : ""),
      el("td", { class: "muted" }, j.score_reason || "",
        j.score_keywords ? el("div", { style: "margin-top:4px" }, el("b", {}, "Matches: "), j.score_keywords) : ""));
  }));
  $("#choose-empty").textContent = chooseJobs.length || low.length ? "" : view === "skipped" ? "No skipped jobs."
    : unscoredNote() || "Nothing to choose from yet. Run the Discover, Get full ads and Score steps above first.";
  chooseCounts();
}
$("#choose-view").addEventListener("change", loadChoose);
$("#choose-refresh").addEventListener("click", loadChoose);
$("#min-score").addEventListener("change", loadChoose);
$$("[data-tick]").forEach((a) => a.addEventListener("click", (e) => {
  e.preventDefault();
  for (const j of chooseJobs)
    picks.set(j.url, a.dataset.tick === "all" || (a.dataset.tick === "min" && j.fit_score >= minScore()));
  loadChoose();
}));
const tickedUrls = () => chooseJobs.filter((j) => !writing(j) && ticked(j)).map((j) => j.url);
$("#tailor-chosen").addEventListener("click", () => guarded(async () => {
  const urls = tickedUrls();
  if (!confirm("Write a tailored resume and cover letter for " + urls.length + " job(s)? " +
               "This uses about " + 2 * urls.length + " AI requests.")) return;
  const r = await post("/api/jobs/tailor", { urls, validation: $("#validation").value });
  urls.forEach((u) => picks.delete(u));
  toast("Tailoring " + r.marked + " job(s). Follow along in the log above; they appear on the Apply tab when ready.");
  pollPipeline(); loadChoose();
}));
$("#skip-chosen").addEventListener("click", () => guarded(async () => {
  const urls = tickedUrls(), skip = $("#choose-view").value !== "skipped";
  await post("/api/jobs/skip", { urls, skip });
  urls.forEach((u) => picks.delete(u));
  toast(skip ? "Skipped " + urls.length + " job(s)" : "Put back " + urls.length + " job(s)");
  loadChoose(); refreshStatus();
}));

// ---------- apply ----------
// The status as a coloured badge, with any detail (why it failed) underneath
function statusCell(text, j) {
  const [head, ...rest] = text.split(": ");
  const tone = j.applied_at ? "ok" : /^Failed|^No documents/.test(text) ? "bad"
    : isFlagged(j) || j.apply_status === "manual" ? "warn" : j.tailored && !j.duplicate_of ? "ok" : "";
  const short = isFlagged(j) && !j.applied_at && !j.apply_status ? "Check first" : head;
  return el("span", {}, el("span", { class: "status-badge " + tone }, short),
    rest.length || short !== head ? el("span", { class: "status-detail" }, short !== head ? text : rest.join(": ")) : "");
}
const ACCOUNT_LABEL = { no: "no account", board: "job board login", yes: "account needed", unknown: "not sure" };
const ACCOUNT_HELP = {
  no: "Fill in and submit, no sign-in.",
  board: "Uses your login on that job board, which the app's browser remembers.",
  yes: "Create an account (or sign in) on the employer's site first, once per employer.",
};
// Your own resume / cover letter for a job, instead of the generated one
function ownDocLinks(j, only) {
  const links = [];
  for (const [kind, own, label, generated] of [["resume", j.own_resume, "resume", j.generated_resume],
                                              ["cover", j.own_cover, "cover letter", j.generated_cover]]) {
    if (only && kind !== only) continue;
    if (links.length) links.push(" · ");
    if (own) {
      links.push(el("a", { href: "#", title: generated ? "Remove your file and use the generated " + label + " again"
                                                     : "Remove your file (this job has no generated " + label + ")",
        onclick: (e) => { e.preventDefault(); guarded(async () => {
          await post("/api/jobs/own-document/clear", { url: j.url, kind }); loadJobs(); refreshStatus();
        }, generated ? "Using the generated " + label : "Removed your " + label); } },
        generated ? "use generated " + label : "remove my " + label));
    } else {
      links.push(el("a", { href: "#", title: "Upload your own " + label + " (PDF or Word) for this job. " +
        "Apply then uploads yours instead of the generated one.",
        onclick: (e) => { e.preventDefault(); pickOwnDoc(j.url, kind, label); } }, "use my own " + label));
    }
  }
  return links;
}
function pickOwnDoc(url, kind, label) {
  const input = el("input", { type: "file", accept: ".pdf,.docx" });
  input.addEventListener("change", () => guarded(async () => {
    if (!input.files.length) return;
    const form = new FormData();
    form.append("url", url); form.append("kind", kind); form.append("file", input.files[0]);
    await post("/api/jobs/own-document", form); loadJobs(); refreshStatus();
  }, "Your " + label + " will be used for this job"));
  input.click();
}

function atsBadge(a) {
  if (a.unreadable) return el("span", { class: "badge warn", style: "cursor:help", title:
    "No text could be read from your resume file. It may be a scanned image or a picture saved as PDF: " +
    "applicant tracking systems can't read it either. Export it from Word or Google Docs as a PDF instead." },
    "ATS: unreadable");
  const tone = a.score >= 80 ? "ok" : "warn";
  const lines = ["ATS check: " + a.score + "/100 (keyword match " + a.keyword_match + "%)"];
  if (a.issues && a.issues.length) lines.push("", "To look at:", ...a.issues.map((i) => "- " + i));
  if (a.removed_skills && a.removed_skills.length)
    lines.push("", "Removed from the skills (not in your resume or profile skills): " + a.removed_skills.join(", "));
  if (a.missing_gap && a.missing_gap.length)
    lines.push("", "The ad asks for (not in your resume, left out honestly): " + a.missing_gap.slice(0, 10).join(", "));
  return el("span", { class: "badge " + tone, title: lines.join("\n"), style: "cursor:help" }, "ATS " + a.score);
}

// Recruiter screen (simulated, scoring/screen.py): how an employer's AI screener might rate the resume.
// Run on request (two AI requests); it only reports and never changes the documents.
const SCREEN_VERDICT = { advance: "likely to advance", maybe: "a maybe", reject: "unlikely to advance" };
function screenBadge(j) {
  const s = j.screen;
  if (!s) return el("a", { href: "#", title: "Simulate an employer's AI screener: it rates your base resume and " +
    "this job's resume against the ad (two AI requests). Only a report: it never changes your documents.",
    onclick: (e) => { e.preventDefault(); runScreen(j); } }, "recruiter screen");
  const t = s.tailored, b = s.base;
  const lines = ["Recruiter screen (simulated): how an employer's AI screener might rate this resume, reading " +
    "only the ad and the resume. Real screeners vary: treat it as an estimate.", ""];
  if (b) lines.push("Your base resume: " + b.score + "/10 (" + SCREEN_VERDICT[b.verdict] + ")");
  lines.push((s.own ? "Your own resume for this job: " : "Tailored resume: ") + t.score + "/10 (" + SCREEN_VERDICT[t.verdict] + ")");
  const lost = s.lost || [];
  if (s.dropped) lines.push("", "⚠ The tailored resume screens " + (b.score - t.score) + " points lower than your " +
    "base resume: tailoring may have dropped something. Compare the two, or More… → Write new documents with Tailoring style = light " +
    "touch (it keeps your own bullets).");
  else if (b && t.score < b.score) lines.push("", "1 point lower than your base resume: within a screen's normal " +
    "variation.");
  if (lost.length) lines.push("", "Lost in tailoring (your base resume showed these, this one doesn't):",
    ...lost.map((x) => "- " + x));
  const other = t.not_shown.filter((x) => !lost.includes(x));
  if (other.length) lines.push("", "Not shown in the resume:", ...other.map((x) => "- " + x),
    "Only add one if it's true: tailoring won't invent it.");
  if (t.noticed.length) lines.push("", "A recruiter would notice:", ...t.noticed.map((x) => "- " + x));
  if (s.stale) lines.push("", "The resume changed since this screen: click to screen it again.");
  else lines.push("", "Click to screen it again (two AI requests).");
  const label = "Screen " + (b ? b.score + " → " : "") + t.score + (s.dropped ? " ⚠" : "") + (s.stale ? " · needs re-check" : "");
  return el("span", { class: "badge " + (t.verdict === "advance" && !s.stale && !s.dropped ? "ok" : "warn"),
    title: lines.join("\n"),
    style: "cursor:pointer", onclick: () => runScreen(j) }, label);
}
async function runScreen(j) {
  if (!confirm("Run the recruiter screen for \"" + (j.title || "this job") + "\"?\nAI use: two requests " +
               "(your base resume and this job's resume). It only reports; your documents don't change.")) return;
  toast("Screening… this takes a few seconds.");
  await guarded(async () => {
    const s = await post("/api/jobs/screen", { url: j.url });
    toast("Recruiter screen: " + (s.base ? s.base.score + " → " : "") + s.tailored.score + "/10");
    loadJobs();
  });
}

// Kept with a critical note: the checks found something in these documents (an invented skill, a
// claim the resume doesn't support, a broken rule). They're used, so you can fix them, not lost.
function isFlagged(j) {
  return j.generated_resume && !j.own_resume && ["flagged", "review_failed"].includes(j.tailor_status);
}
function flagHelp(j) {
  return ["Check before applying. The fact-check found:", "", j.tailor_issues || "(no details)", "",
    "The documents are kept so you can fix them: \"edit resume\" / \"edit cover letter\" to change what's wrong, " +
    "or More… → Write new documents for a new draft. Then More… → \"Fact-check again\", or \"I've checked it\" if it's actually true."
  ].join("\n");
}
function flagBadge(j) {
  const badge = el("span", { class: "badge bad", title: flagHelp(j), style: "cursor:help" }, "⚠ Check before applying");
  if (j.applied_at) return badge;
  return el("span", { class: "flag" }, badge, el("a", { href: "#", class: "flag-ok",
    title: "You've read the documents and what's flagged is true (or you've fixed it): clear the warning",
    onclick: (e) => { e.preventDefault(); guarded(async () => {
      await post("/api/jobs/flag-checked", { url: j.url }); loadJobs();
    }, "Warning cleared"); } }, "I've checked it"));
}

// "Reads human": patterns that make documents read as AI-written (scoring/voice.py, no AI)
function humanBadge(h) {
  const lines = ["Reads human: a check for what makes a resume or letter sound AI-written (no AI used)."];
  if (h.own_words != null) lines.push("", h.own_words + "% of the resume's bullets are in your own words.");
  if (h.issues.length) lines.push("", "To look at:", ...h.issues.map((i) => "- " + i),
    "", "Fix: Edit the text, More… → Write new documents with Tailoring style = light touch, or add Your writing in Setup.");
  else lines.push("", "Nothing stands out.");
  return el("span", { class: "badge " + (h.issues.length ? "warn" : "ok"), title: lines.join("\n"),
    style: "cursor:help" }, h.issues.length ? "Reads human: " + h.issues.length + " to look at" : "Reads human");
}

// Quick edit: change a generated resume or letter yourself; the PDF is made again
function editLinks(j, only) {
  const out = [];
  for (const [kind, label, has] of [["resume", "resume", j.generated_resume && !j.own_resume],
                                    ["cover", "cover letter", j.generated_cover && !j.own_cover]]) {
    if (only && kind !== only) continue;
    if (has) out.push(" · ", el("a", { href: "#", title: "Change the generated " + label + " in your own words; its PDF is made again",
      onclick: (e) => { e.preventDefault(); editDoc(j, kind, label); } }, "edit " + label));
  }
  return out;
}
async function editDoc(j, kind, label) {
  let doc; try { doc = await api("/api/jobs/text?kind=" + kind + "&url=" + encodeURIComponent(j.url)); }
  catch (e) { return toast(e.message, true); }
  const box = el("textarea", { style: "min-height:55vh;width:100%" }); box.value = doc.text;
  const dialog = el("dialog", { style: "width:min(900px,95vw);border:1px solid var(--border);border-radius:12px;" +
                                       "background:var(--panel);color:var(--text)" },
    el("h2", { style: "margin-top:0" }, "Edit " + label + ": " + (j.title || "")),
    el("p", { class: "sub" }, kind === "resume"
      ? "Keep the section headings (SUMMARY, TECHNICAL SKILLS, EXPERIENCE, PROJECTS, EDUCATION) and \"- \" at the start " +
        "of each bullet. Your changes aren't fact-checked: keep them true. The PDF, ATS score and Reads human check " +
        "are made again when you save."
      : "Keep \"Dear ...,\" at the top and \"Kind regards,\" and your name at the end. The PDF is made again when you save."),
    box,
    el("div", { class: "row" },
      el("button", { class: "btn", onclick: () => guarded(async () => {
        await post("/api/jobs/text", { url: j.url, kind, text: box.value });
        dialog.close(); dialog.remove(); loadJobs();
      }, "Saved: the " + label + " PDF was made again") }, "Save and remake PDF"),
      el("button", { class: "btn secondary", onclick: () => { dialog.close(); dialog.remove(); } }, "Cancel")));
  document.body.append(dialog);
  dialog.showModal();
}

const TAILOR_FAILED = {
  failed_judge: "the fact-check rejected the drafts",
  failed_validation: "the drafts broke a resume rule",
  exhausted_retries: "the AI's replies couldn't be read",
  error: "an error stopped it",
};
function tailorHelp(j) {
  const lines = [];
  if (j.tailor_status === "failed_judge")
    lines.push("Every draft was compared with your real resume and something was invented or stretched,",
               "so none was used. Common when the job asks for more than your resume shows.");
  if (j.tailor_issues) lines.push("", "Last reason: " + j.tailor_issues);
  const left = 5 - j.tailor_attempts;
  lines.push("", left > 0 ? "Tried " + j.tailor_attempts + " of 5 times; it's tried again on the next run."
                          : "Tried 5 times; it won't be tried again automatically.",
             "Try again retries it now (with the Checks set on Find jobs; lenient lets more through).",
             "More ways to get it tailored: Find jobs → What the log means → Getting more jobs tailored.");
  return lines.join("\n");
}

async function loadJobs() {
  const view = $("#job-view").value;
  const query = view === "quick" ? "ready&quick=true" : view;
  let jobs; try { jobs = await api("/api/jobs?view=" + query); } catch (e) { return toast(e.message, true); }
  const total = jobs.length;
  jobs = sortJobs(jobs.filter(kindMatches));
  const low = jobs.filter(isLow);
  if (!showLow.apply) jobs = jobs.filter((j) => !isLow(j));
  $("#jobs-low").replaceChildren(lowNote(low.length, "apply", loadJobs));
  const busy = applyState && applyState.busy;
  $("#jobs").replaceChildren(...jobs.map((j) => {
    const link = j.link;
    // Documents: one line per file, with what you can do to it beside it; Checks: what's been checked about them
    const docs = [];
    const canChange = !j.applied_at && !j.duplicate_of;
    for (const [kind, has, own, label] of [["resume", j.tailored, j.own_resume, "Resume"],
                                           ["cover", j.has_cover, j.own_cover, "Cover letter"]]) {
      if (!has && !(canChange && j.tailored)) continue;
      const file = has ? el("a", { href: "/api/jobs/file?kind=" + kind + "&url=" + encodeURIComponent(j.url), target: "_blank",
        title: own ? "Your own file, used instead of the generated " + label.toLowerCase() : "" },
        own ? "Your " + label.toLowerCase() : label) : el("span", { class: "muted" }, "No " + label.toLowerCase());
      const acts = canChange ? [...editLinks(j, kind), ...ownDocLinks(j, kind)].filter((x) => typeof x !== "string")
        .map((a) => { a.textContent = a.textContent.replace(/^remove my .*/, "remove mine").replace(/ (resume|cover letter)$/, ""); return a; }) : [];
      docs.push(el("div", { class: "doc-row" }, file, acts.length ? el("span", { class: "own-docs" }, ...acts) : ""));
    }
    const checks = [];
    if (j.ats) checks.push(atsBadge(j.ats));
    if (isFlagged(j)) checks.unshift(flagBadge(j));
    if (j.human) checks.push(humanBadge(j.human));
    if (j.tailored && !j.duplicate_of && (j.screen || (!j.applied_at && j.has_description))) checks.push(screenBadge(j));
    const statusText = writing(j) ? (j.tailored ? "Rewriting documents…" : "Writing documents…")
      : j.redo_requested ? "Waiting to be rewritten (the last run stopped first)"
      : j.duplicate_of ? "Same role as the " + (j.duplicate_site || "other") + " listing"
      : j.applied_at ? "Applied" : j.apply_status === "manual" ? "Saved for later"
      : j.apply_status === "failed" ? "Failed: " + (j.apply_error || "") : j.apply_status || (j.tailored ?
        (isFlagged(j) ? "Ready, but check it first: the fact-check found a problem" : "Ready")
      : TAILOR_FAILED[j.tailor_status] ? "No documents: " + TAILOR_FAILED[j.tailor_status] : "Not tailored yet");
    const statusHelp = !j.tailored && TAILOR_FAILED[j.tailor_status] ? tailorHelp(j)
      : isFlagged(j) ? flagHelp(j) : "";
    const actions = [];
    if (j.tailored && !j.applied_at && !j.duplicate_of) {
      actions.push(el("button", { class: "btn", disabled: busy, onclick: () => {
        if (isFlagged(j) && !confirm("The fact-check found a problem with this job's documents:\n\n" +
            (j.tailor_issues || "(no details)") + "\n\nApply anyway? Fix it first with \"edit resume\" if it's wrong.")) return;
        startApply(j.url);
      } }, "Apply"));
    }
    // Apply is the one main button; everything else is in one "More…" menu (Mark applied, Redo, Run again
    // and Reset used to sit side by side and were hard to tell apart)
    const more = [];  // [label, title, action]
    if (j.redo_requested && !writing(j)) {
      more.push(["Cancel the rewrite", "The last run stopped before writing this job's documents: drop it from the queue",
        () => guarded(async () => { await post("/api/jobs/cancel-redo", { url: j.url }); loadJobs(); loadChoose(); },
                      "Rewrite cancelled")]);
    }
    if (j.tailored && !j.applied_at && !j.duplicate_of && !(busy && applyState.job && applyState.job.url === j.url)) {
      more.push(["I applied myself", "You applied to this one yourself (outside the app's browser): move it to Applied",
        () => confirm("Mark \"" + (j.title || "this job") + "\" as applied?") && guarded(async () => {
          await post("/api/jobs/mark-applied", { url: j.url }); loadJobs(); refreshStatus();
        }, "Marked as applied")]);
    }
    if (j.apply_account === "yes" && !j.applied_at && j.apply_site_url) {
      actions.push(el("button", { class: "btn secondary", title: "Open this employer's site in a normal window " +
        "to create an account or sign in (e.g. with Google) before applying", onclick: () => openLogin(j.apply_site_url) },
        "Log in"));
    }
    if ((j.tailored || j.has_cover) && !j.applied_at) {
      more.push(["Write new documents", "Write this job's resume and cover letter again", () => redo(j.url)]);
    } else if (TAILOR_FAILED[j.tailor_status] && !j.applied_at && !j.duplicate_of) {
      actions.push(el("button", { class: "btn secondary", title: "Try writing this job's resume and cover letter again now",
        onclick: () => redo(j.url) }, "Try again"));
    }
    for (const st of rerunSteps(j)) more.push([RERUN_LABEL[st], "Run this one step again for this job", () => rerunStep(st, j)]);
    if (["manual", "failed"].includes(j.apply_status) && !j.applied_at) {
      more.push(["Reset (start this job again)", "Clear the failed or saved-for-later state", () => guarded(async () => {
        await post("/api/jobs/reset", { url: j.url }); loadJobs(); }, "Job reset")]);
    }
    if (more.length) {
      const menu = el("select", { class: "more-menu", "aria-label": "More actions for this job",
        onchange: () => { const i = menu.value; menu.value = ""; if (i !== "") more[Number(i)][2](); } },
        el("option", { value: "" }, "More…"),
        ...more.map(([label, title], i) => el("option", { value: String(i), title }, label)));
      actions.push(menu);
    }
    return el("tr", {},
      el("td", { class: "score", title: j.score_reason ? "Why this score: " + j.score_reason : "",
        style: j.score_reason ? "cursor:help" : "" }, j.fit_score ?? "–"),
      el("td", {}, el("a", { href: webLink(link), target: "_blank", rel: "noopener" }, j.title || link),
        el("div", { class: "muted" }, [j.kind !== "Not stated" ? j.kind : "", j.company, j.site, j.location,
          j.salary, j.applicants].filter(Boolean).join(" · ")),
        j.apply_site_name ? el("div", { class: "muted", title: ACCOUNT_HELP[j.apply_account] || "" },
          "Applies on " + j.apply_site_name + " · " + (ACCOUNT_LABEL[j.apply_account] || j.apply_account)) : "",
        j.also_on ? el("div", { class: "muted" }, "Also on: " + j.also_on) : ""),
      el("td", { title: statusHelp, style: statusHelp ? "cursor:help" : "" }, statusCell(statusText, j)),
      el("td", {}, docs.length ? docs : el("span", { class: "muted" }, "–")),
      el("td", {}, checks.length ? el("div", { class: "checks" }, ...checks) : el("span", { class: "muted" }, "–")),
      el("td", {}, el("div", { class: "job-actions" }, ...actions.filter((a) => a !== " "))));
  }));
  $("#jobs-empty").textContent = jobs.length || low.length ? "" :
    total ? "No " + $("#job-kind").selectedOptions[0].textContent.toLowerCase() + " jobs in this view (" + total +
      " of other types). Choose \"Any job type\" to see them."
    : $("#job-view").value === "ready" ? (status && status.stats && status.stats.total
      ? "No tailored jobs yet: " + status.stats.total + " found, " + (status.stats.scored || 0) + " scored. Choose " +
        "the ones to tailor in Find jobs → Choose jobs to tailor, or pick \"All jobs\" above to see every job found."
      : "No tailored jobs yet. Run \"Find jobs\" first.")
    : $("#job-view").value === "quick" ? "None found yet. Press \"Check where to apply\" to look up where each job applies."
    : "Nothing here yet.";
}
$("#job-view").addEventListener("change", loadJobs);
$("#jobs-more").addEventListener("change", (e) => {  // the toolbar's menu clicks the (hidden) buttons it replaced
  const pick = e.target.value; e.target.value = "";
  if (pick === "locate") $("#locate-jobs").click();
  if (pick === "redo") $("#redo-all").click();
});

// Job type filter and sort (Apply jobs). The type is read from each ad: see look.job_kind.
const KIND_ORDER = ["Permanent", "Temp to perm", "Fixed term", "Contract", "Temp", "Casual", "Not stated"];
const SHORT_KINDS = ["Contract", "Fixed term", "Temp", "Casual", "Temp to perm"];
function kindMatches(j) {
  const want = $("#job-kind").value;
  return !want || (want === "short" ? SHORT_KINDS.includes(j.kind) : j.kind === want);
}
function sortJobs(jobs) {
  const by = $("#job-sort").value, score = (j) => j.fit_score ?? -1;
  const keys = {
    kind: (a, b) => KIND_ORDER.indexOf(a.kind) - KIND_ORDER.indexOf(b.kind) || score(b) - score(a),
    newest: (a, b) => String(b.discovered_at || "").localeCompare(String(a.discovered_at || "")),
    applicants: (a, b) => (a.applicants_count ?? Infinity) - (b.applicants_count ?? Infinity) || score(b) - score(a),
  };
  return keys[by] ? [...jobs].sort(keys[by]) : jobs;
}
for (const id of ["#job-kind", "#job-sort"]) {
  const box = $(id);
  try { const saved = localStorage.getItem("apply" + id); if (saved !== null) box.value = saved; } catch (e) {}
  if (box.selectedIndex < 0) box.selectedIndex = 0;
  box.addEventListener("change", () => { try { localStorage.setItem("apply" + id, box.value); } catch (e) {} loadJobs(); });
}

// Searches a job board blocked or failed last time: Discover → retry just those
const BOARD_NAMES = { linkedin: "LinkedIn", indeed: "Indeed", glassdoor: "Glassdoor", zip_recruiter: "ZipRecruiter" };
function showFailedSearches(f) {
  const boards = f.boards.map((b) => BOARD_NAMES[b] || b).join(", ");
  $("#rerun-discover").textContent = "Discover: retry the searches that failed" +
    (f.searches ? " (" + f.searches + ")" : " (none)");
  $("#discover-failed").textContent = f.searches ? f.searches + " search(es) on " + boards +
    " didn't finish last time: pick \"retry the searches that failed\"." : "";
}

// Run one step again (rerun.py): per job from the Apply list, or for all jobs from Find jobs
const RERUN_LABEL = {
  enrich: "Get the ad again", score: "Score again", cover: "Cover letter only",
  review: "Fact-check again", pdf: "Make the PDFs again", ats: "ATS check again",
  screen: "Recruiter screen again",
};
function rerunSteps(j) {
  if (j.applied_at || j.duplicate_of) return [];
  const steps = ["enrich"];
  if (j.has_description) steps.push("score");
  if (j.generated_resume && j.has_description) steps.push("cover");
  if (j.generated_resume) steps.push("review");
  if (j.generated_resume || j.generated_cover) steps.push("pdf");
  if (j.tailored) steps.push("ats");
  if (j.tailored && j.has_description) steps.push("screen");
  return steps;
}
async function rerunStep(step, job) {
  if (step === "discover_all") return guarded(async () => {
    if (!confirm("Search every job board again with all your searches? Jobs already found are skipped; " +
                 "LinkedIn and Indeed use no AI.")) return;
    await post("/api/pipeline", { stages: ["discover"], min_score: Number($("#min-score").value || 7) });
    pollPipeline();
  });
  await guarded(async () => {
    const body = { step, url: job ? job.url : null, min_score: Number($("#min-score").value || 7),
                   validation: $("#validation").value };
    const info = await post("/api/jobs/rerun", { ...body, dry_run: true });
    if (!info.count) return toast(job ? "That step can't run for this job yet."
      : step === "discover" ? "No failed searches: the last search finished on every board." : "No jobs for that step yet.", true);
    const what = job ? "\"" + (job.title || "this job") + "\""
      : step === "discover" ? info.count + " search(es) on " + info.boards.map((b) => BOARD_NAMES[b] || b).join(", ")
      : info.count + " job(s)";
    if (!confirm(info.what + (step === "discover" ? ": " : " for ") + what + "?\nAI use: " + info.cost + "." +
                 (step === "review" ? "\nThe documents are kept either way; a job that fails shows what was found." : "")))
      return;
    await post("/api/jobs/rerun", body);
    toast("Running it again. Follow along on the Find jobs tab.");
    showTab("find"); pollPipeline(); if (step !== "discover") loadJobs();
  });
}
$("#rerun-all").addEventListener("click", () => rerunStep($("#rerun-step").value, null));
// Picking a step in the menu runs it (it used to be a menu plus a separate Run again button)
$("#rerun-step").addEventListener("change", () => {
  const step = $("#rerun-step").value;
  $("#rerun-step").value = "";
  if (step) rerunStep(step, null);
});

async function redo(url) {
  const all = !url;
  if (all && !confirm("Rewrite the resume and cover letter for every job you haven't applied to? " +
                      "This uses about two AI requests per job (writing and fact-checking).")) return;
  await guarded(async () => {
    const r = await post("/api/jobs/redo", { url, validation: $("#validation").value });
    if (!r.marked) return toast("Nothing to rewrite.");
    toast("Rewriting " + (all ? r.marked + " job(s)" : "this job") +
          ". The old documents stay until the new ones are ready. Follow along on the Find jobs tab.");
    showTab("find"); pollPipeline(); loadJobs();
  });
}
$("#redo-all").addEventListener("click", () => redo(null));
$("#locate-jobs").addEventListener("click", () => guarded(async () => {
  await post("/api/jobs/locate", { min_score: Number($("#min-score").value || 7) });
  toast("Checking each job in the browser window. Follow along on the Find jobs tab.");
  showTab("find"); pollPipeline();
}));
$("#refresh-jobs").addEventListener("click", loadJobs);

async function startApply(url) {
  await guarded(async () => {
    const r = await post("/api/apply", { url });
    if (r.mode === "claude_code" || r.mode === "codex") {
      toast((r.mode === "codex" ? "Codex" : "Claude Code") + " is filling it in: don't type in its Chrome window until " +
            "the log says it's ready. Then check it, submit it yourself, close the window, and choose More… → I applied myself.");
      showTab("find"); pollPipeline();
    } else { pollApply(); }
  });
}
$$("#gate-buttons button").forEach((b) => b.addEventListener("click", () =>
  guarded(async () => { await post("/api/apply/decision", { decision: b.dataset.decision }); pollApply(); })));

function ensureVnc() {
  const wrap = $("#vnc-wrap");
  if (wrap.dataset.ready || !status) return;
  wrap.dataset.ready = "1";
  if (status.vnc_url) {
    wrap.append(el("div", { class: "row" }, el("b", {}, "Live browser"),
      el("a", { href: status.vnc_url, target: "_blank", rel: "noopener", class: "muted" }, "open in a new tab")),
      el("iframe", { class: "vnc", src: status.vnc_url, title: "Live browser" }));
  } else {
    wrap.append(el("p", { class: "muted" }, "When you press Apply, a browser window opens on this computer's desktop."));
  }
}

const RESULT_TEXT = {
  applied: ["Marked as applied", "Nice work. Pick the next job when you're ready."],
  manual: ["Saved for later", "It's parked under \"Saved for later\". Press Reset to try again."],
  "failed:user_declined": ["Won't show this job again", ""],
};
let applyState = null, wasBusy = false;
let uploadsShown = "";
function renderUploads(s) {
  const key = JSON.stringify(s.files || []);
  if (key === uploadsShown) return;  // don't redraw (and lose focus) every poll
  uploadsShown = key;
  const box = $("#upload-files");
  if (!s.files || !s.files.length) return box.replaceChildren();
  const copy = (text) => guarded(() => navigator.clipboard.writeText(text), "Path copied");
  const link = (f) => "/api/jobs/file?kind=" + f.kind + "&url=" + encodeURIComponent(s.job.url);
  box.replaceChildren(
    el("p", { class: "sub", style: "margin:12px 0 4px" },
      "Uploading by hand? In the browser's file picker, open the folder ",
      el("b", {}, s.upload_dir), " (in your home folder). It holds just this job's files:"),
    el("ul", { style: "margin:0" }, ...s.files.map((f) => el("li", {},
      el("b", {}, f.kind === "cover" ? "Cover letter: " : "Resume: "), f.name, " ",
      el("a", { href: link(f), target: "_blank" }, "open"), " · ",
      el("a", { href: "#", onclick: (e) => { e.preventDefault(); copy(f.path); } }, "copy full path")))));
}

async function pollApply() {
  try { applyState = await api("/api/apply"); } catch { return; }
  const s = applyState, job = s.job;
  const jobName = job ? (job.title || "") + (job.site ? " at " + job.site : "") : "";
  let title = "Pick a job below and press Apply", sub = "";
  const forJob = jobName ? ": " + jobName : "";
  if (s.state === "filling") {
    title = "Filling in the form" + forJob + "…";
    sub = "Watch the browser, but wait until it asks you before typing or clicking in it.";
  }
  else if (s.state === "closing") { title = "Closing the browser…"; sub = jobName; }
  else if (s.state === "waiting") {
    title = "Your turn: review and submit" + forJob;
    sub = "Check the form in the browser and fix anything that's wrong. Submit buttons are outlined in red. " +
          "Click Submit in the browser yourself if it looks right, then tell us what you did.";
  } else if (s.state === "done") {
    const [t, d] = RESULT_TEXT[s.result] || ["Didn't finish", (s.result || "").replace(/^failed:/, "")];
    title = t; sub = d;
  } else if (s.state === "error") { title = "Couldn't start"; sub = s.message; }
  $("#apply-title").replaceChildren(s.busy && s.state !== "waiting" ? el("span", { class: "spinner" }) : "", title);
  $("#apply-sub").textContent = sub;
  $("#apply-panel").classList.toggle("gate", s.state === "waiting");
  $("#gate-buttons").style.display = s.state === "waiting" ? "flex" : "none";
  $("#needs").replaceChildren(...(s.state === "waiting" ? s.needs_attention : []).map((n) => el("li", {}, n)));
  renderUploads(s);
  if (wasBusy && !s.busy) { loadJobs(); refreshStatus(); }
  if (wasBusy !== s.busy) { wasBusy = s.busy; loadJobs(); }
}

