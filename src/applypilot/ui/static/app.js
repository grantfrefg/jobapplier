const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
let status = null;

// ---------- helpers ----------
async function api(path, opts = {}) {
  const headers = opts.body && !(opts.body instanceof FormData) ? { "Content-Type": "application/json" } : {};
  const r = await fetch(path, { ...opts, headers });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : r.statusText);
  return data;
}
const post = (p, b = {}) => api(p, { method: "POST", body: b instanceof FormData ? b : JSON.stringify(b) });

function toast(msg, bad = false) {
  const t = $("#toast");
  t.textContent = msg; t.className = bad ? "bad" : ""; t.style.display = "block";
  clearTimeout(t._h); t._h = setTimeout(() => (t.style.display = "none"), 3500);
}
async function guarded(fn, okMsg) {
  const panel = clickedPanel;  // the Setup step whose button started this (set as the click began)
  try { await fn(); if (okMsg) toast(okMsg); if (panel) markSaved(panel); return true; }
  catch (e) { toast(e.message, true); return false; }
}
function el(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") n.className = v; else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) n.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) n.append(k instanceof Node ? k : document.createTextNode(k ?? ""));
  return n;
}
// Job links come from job boards: only ever make web addresses clickable
const webLink = (u) => (/^https?:\/\//i.test(u || "") ? u : null);
const human = (k) => k.replace(/_/g, " ").replace(/\b\w/, (c) => c.toUpperCase());

// ---------- tabs ----------
$$("nav button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
function showTab(name) {
  $$("nav button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  $$("section.tab").forEach((s) => s.classList.toggle("active", s.id === "tab-" + name));
  try { localStorage.setItem("ap-tab", name); } catch {}
  if (name === "apply") { loadJobs(); ensureVnc(); }
  if (name === "find") loadChoose();
  if (name === "setup") loadAnswers().catch(() => {});
}

// Links that open another tab (Guide → Setup, ...), optionally scrolling to a card
document.addEventListener("click", (e) => {
  const a = e.target.closest("[data-goto]");
  if (!a) return;
  e.preventDefault();
  showTab(a.dataset.goto);
  const target = a.dataset.focus && document.getElementById(a.dataset.focus);
  const panel = target && target.closest(".setup-panel");
  if (panel) showStep(panel.dataset.step, true);
  if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
  else window.scrollTo(0, 0);
});

// ---------- setup steps: one part of Setup at a time, with a menu ----------
// Setup was one 6,500px page with nine Save buttons; the step that matters most (industry and skills)
// sat 4,000px down, and it was easy to fill a card in and scroll on without saving.
let clickedPanel = null;
document.addEventListener("click", (e) => {  // capture: runs before the button's own handler
  clickedPanel = e.target.closest && e.target.closest("button") ? e.target.closest(".setup-panel") : null;
  setTimeout(() => (clickedPanel = null));
}, true);
const PAIRED_STEPS = { skills: "profile", profile: "skills" };  // one Save stores both parts of the profile
function markSaved(panel) {
  delete panel.dataset.dirty;
  const pair = PAIRED_STEPS[panel.dataset.step];
  if (pair) delete document.querySelector(`.setup-panel[data-step="${pair}"]`).dataset.dirty;
  renderSteps();
}
function markDirty(e) {
  const panel = e.target.closest(".setup-panel");
  if (!panel || panel.dataset.autosave || e.target.closest("#answers") || e.target.type === "file") return;
  if (!panel.dataset.dirty) { panel.dataset.dirty = "1"; renderSteps(); }
}
document.addEventListener("input", markDirty);
document.addEventListener("change", markDirty);
const steps = () => $$(".setup-panel");
let currentStep = null;
function stepDone(step) {
  const c = (status && status.checks) || {};
  return { ai: !!c.llm_key, resume: !!c.resume_txt, profile: !!c.profile, search: !!c.searches,
           skills: !!c.profile && !!(status && status.industry) && !((status && status.example_skills) || []).length &&
        !!(status && status.skills_listed),
         }[step];
}
function renderSteps() {
  $("#setup-steps").replaceChildren(...steps().map((p, i) => {
    const done = stepDone(p.dataset.step);
    return el("button", { type: "button", class: "setup-step" + (p.dataset.step === currentStep ? " active" : ""),
                          "aria-current": p.dataset.step === currentStep ? "step" : false,
                          onclick: () => showStep(p.dataset.step) },
      el("span", { class: "step-mark" + (done ? " done" : "") }, done ? "✓" : String(i + 1)),
      el("span", {}, p.dataset.title),
      p.dataset.dirty ? el("span", { class: "step-unsaved", title: "Changes not saved yet" }, "unsaved") : "");
  }));
}
function showStep(step, force = false) {
  const all = steps(), from = all.find((p) => p.dataset.step === currentStep);
  if (!force && from && from.dataset.dirty && step !== currentStep &&
      !confirm(`"${from.dataset.title}" has changes you haven't saved. Leave without saving?`)) return;
  if (!all.some((p) => p.dataset.step === step)) step = all[0].dataset.step;
  currentStep = step;
  all.forEach((p) => p.classList.toggle("active", p.dataset.step === step));
  const i = all.findIndex((p) => p.dataset.step === step);
  $("#step-back").style.visibility = i > 0 ? "" : "hidden";
  $("#step-next").style.visibility = i < all.length - 1 ? "" : "hidden";
  if (i < all.length - 1) $("#step-next").textContent = "Next: " + all[i + 1].dataset.title + " →";
  try { localStorage.setItem("ap-step", step); } catch {}
  renderSteps();
}
function moveStep(by) {
  const all = steps(), i = all.findIndex((p) => p.dataset.step === currentStep);
  showStep(all[Math.max(0, Math.min(all.length - 1, i + by))].dataset.step);
  $(".setup-layout").scrollIntoView({ block: "start" });
}
$("#step-back").addEventListener("click", () => moveStep(-1));
$("#step-next").addEventListener("click", () => moveStep(1));
window.addEventListener("beforeunload", (e) => {
  if (steps().some((p) => p.dataset.dirty)) { e.preventDefault(); e.returnValue = ""; }
});
{ let saved = null; try { saved = localStorage.getItem("ap-step"); } catch {} showStep(saved || "ai", true); }

// ---------- status ----------
async function refreshStatus() {
  try { status = await api("/api/status"); } catch { return; }
  showFailedSearches(status.discover_failed || { searches: 0, boards: [] });
  showSubscriptionCli();
  const local = status.engine === "local_playwright";
  engineBadge();
  $("#data-dir").textContent = status.data_dir;
  $$(".data-dir").forEach((c) => (c.textContent = status.data_dir));
  const b = status.budget, bb = $("#budget-badge");
  bb.style.display = b ? "" : "none";
  if (b) {
    bb.textContent = b.left + " of " + b.limit + " Gemini requests left today";
    bb.className = "badge " + (b.left === 0 ? "warn" : b.pipeline_left === 0 ? "warn" : "ok");
    bb.title = "Resets in about " + b.resets_in_hours + " hours (midnight US Pacific time)";
    $("#budget-detail").textContent = "Today: " + b.used + " used, " + b.pipeline_left +
      " left for finding and preparing jobs, " + b.left + " in total (" + b.apply_reserve +
      " kept for applying). Resets in about " + b.resets_in_hours + " hours.";
  }
  document.body.classList.toggle("desktop", status.desktop);
  $("#quit").style.display = status.desktop ? "" : "none";
  if (status.desktop) {
    $("#engine-sub").textContent = "Choose how applications get filled in, and the AI that reads job forms and " +
      "your resume. Gemini is free; OpenAI and Claude use your own paid key.";
  }

  const c = status.checks;
  const items = [
    [status.provider && status.provider.endsWith("_cli") ? "AI ready (" + status.provider_name + ")" : "AI key saved",
     c.llm_key, "ai"],
    ["Resume text", c.resume_txt, "resume"],
    ["Resume PDF (optional)", c.resume_pdf, "resume"],
    ["Profile", c.profile, "profile"],
    [status.industry ? "Industry: " + status.industry
       : "Industry: choose yours (it sets your skill boxes)", c.profile && !!status.industry, "skills"],
    [status.example_skills && status.example_skills.length
       ? "Skills list: remove the examples you don't use (" + status.example_skills.join(", ") +
         "), then tick 'My skills list is accurate'"
       : status.skills_listed === false ? "Skills list: add the skills and tools you use" : "Skills list",
     c.profile && !(status.example_skills || []).length && status.skills_listed !== false, "skills"],
    ["Job search", c.searches, "search"],
    local ? ["Browser ready", c.playwright && c.browser, "ai"]
      : [(status.engine === "codex" ? "Codex" : "Claude Code") + " installed and browser control set up",
         c.agent_cli && c.browser_control, "ai"],
  ];
  $("#checklist").replaceChildren(...items.map(([t, ok, step]) => el("li", { class: ok ? "done" : "" },
    step ? el("a", { href: "#", onclick: (e) => { e.preventDefault(); showStep(step); } }, t) : t)));
  renderSteps();
  // "Tier 3: Full Auto-Apply" meant nothing to people: the badge now only says how much of Setup is left
  const left = items.filter(([t, ok]) => !ok && !t.includes("(optional)")).length;
  const tb = $("#tier-badge");
  tb.textContent = left === 1 ? "Setup: 1 thing left" : `Setup: ${left} things left`;
  tb.className = "badge warn";
  tb.style.display = left ? "" : "none";

  const s = status.stats;
  $("#stats").replaceChildren(...[
    ["Found", s.total], ["Scored", s.scored], ["Tailored", s.tailored],
    ["Cover letters", s.with_cover_letter], ["Ready", s.ready_to_apply], ["Applied", s.applied],
  ].map(([l, v]) => {
    // Each tile opens the list it counts
    const [tab, view] = { Found: ["apply", "all"], Scored: ["find", ""], Tailored: ["apply", "all"],
                          "Cover letters": ["apply", "all"], Ready: ["apply", "ready"], Applied: ["apply", "applied"] }[l];
    return el("button", { type: "button", class: "stat", title: "Show these jobs", onclick: () => {
      if (view) $("#job-view").value = view;
      showTab(tab);
      if (tab === "find") $("#choose-card").scrollIntoView({ behavior: "smooth", block: "start" });
    } }, el("b", {}, String(v)), el("span", {}, l));
  }));
}

