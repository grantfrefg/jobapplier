// ---------- browser ----------
async function refreshBrowser() {
  let b; try { b = await api("/api/browser"); } catch { return; }
  const names = b.system.map((p) => p.split(/[\\/]/).pop().replace(/\.exe$/i, ""));
  $("#browser-state").textContent = b.system.length
    ? "Found: " + names.join(", ") + ". You're all set."
    : b.playwright_chromium ? "Jobapplier's own browser is installed. You're all set."
    : "No Chrome or Edge found. Install Google Chrome, or press Install browser.";
  $("#install-browser").style.display = (b.system.length || b.playwright_chromium) && !b.install ? "none" : "";
  const inst = b.install, log = $("#install-log");
  log.style.display = inst ? "block" : "none";
  $("#install-browser").disabled = !!(inst && inst.running);
  if (inst) { log.textContent = inst.log.join("\n"); log.scrollTop = log.scrollHeight; }
  $("#login-open").style.display = b.login_open ? "none" : "";
  $("#login-close").style.display = b.login_open ? "" : "none";
  $("#login-state").textContent = b.login_open
    ? "Login window open. Sign in, then close the window (its X) to save the logins." : "";
  return inst && inst.running;
}
async function openLogin(url) {
  await guarded(async () => {
    await post("/api/browser/login", url ? { url } : {});
    await refreshBrowser();
    toast("A normal browser window opened. Sign in there, then close it to save the logins.");
  });
}
$("#login-open").addEventListener("click", () => openLogin());
$("#login-close").addEventListener("click", () => guarded(async () => {
  await post("/api/browser/login/close"); await refreshBrowser();
}, "Login window closed"));
setInterval(() => { if ($("#login-close").style.display !== "none") refreshBrowser(); }, 3000);

$("#install-browser").addEventListener("click", () => guarded(async () => {
  await post("/api/browser/install");
  const t = setInterval(async () => { if (!(await refreshBrowser())) { clearInterval(t); refreshStatus(); } }, 1500);
}, "Downloading the browser…"));
$("#test-browser").addEventListener("click", async (e) => {
  e.target.disabled = true; toast("Opening a test window…");
  await guarded(() => post("/api/browser/test"), "The browser works.");
  e.target.disabled = false;
});
$("#quit").addEventListener("click", () => guarded(async () => {
  if (!confirm("Quit Jobapplier?")) return;
  await post("/api/shutdown");
  showQuit();
}));

// ---------- closing the tab quits the desktop app ----------
// Most people close the tab rather than press Quit, and the app then kept running unseen. This tab says
// hello every 15 s and goodbye as it closes; the desktop app quits when no tab is left (a search or an
// application still running finishes first). A reload says goodbye and hello again, so it doesn't quit.
const TAB_ID = (crypto.randomUUID && crypto.randomUUID()) || String(Math.random()).slice(2);
let tabMisses = 0;
async function tabHello() {
  try {
    await post("/api/tab", { id: TAB_ID });
    tabMisses = 0;
  } catch {
    // The app has quit (or was closed another way): say so rather than leave a page that does nothing
    if (status && status.desktop && ++tabMisses >= 2) showQuit();
  }
}
function showQuit() {
  document.body.replaceChildren(el("main", {}, el("div", { class: "card" },
    el("h2", {}, "Jobapplier has quit"), el("p", { class: "sub" }, "You can close this tab. Open the app again any time."))));
}
tabHello();
setInterval(tabHello, 15000);
window.addEventListener("pagehide", () => {
  try { navigator.sendBeacon("/api/tab/bye", new Blob([JSON.stringify({ id: TAB_ID })], { type: "application/json" })); }
  catch {}
});

// ---------- long help text: the first sentence, then "more" ----------
// Almost every card opened with a paragraph of small grey text; it read like a manual. The first sentence
// stays, the rest opens on "more". Inline parts (bold, links) move whole.
const HELP_SELECTOR = ".setup-panel p.sub, .setup-panel p.why, .setup-panel small.help, #tab-find .card > p.sub";
function shortenHelp(root = document) {
  for (const p of root.querySelectorAll(HELP_SELECTOR)) {
    if (p.dataset.short || p.textContent.length < 170) continue;
    p.dataset.short = "1";
    let seen = 0, cut = null;
    for (const node of [...p.childNodes]) {
      if (node.nodeType === 3) {
        const m = /[.!?]\s/.exec(node.textContent.slice(Math.max(0, 50 - seen)));
        if (m) {
          const at = Math.max(0, 50 - seen) + m.index + 1;
          cut = node.splitText(at);
          break;
        }
      }
      seen += node.textContent.length;
    }
    if (!cut || !cut.textContent.trim() && !cut.nextSibling) continue;
    const rest = el("span", { class: "more-text" });
    let n = cut;
    while (n) { const next = n.nextSibling; rest.append(n); n = next; }
    if (rest.textContent.trim().length < 40) { p.append(...rest.childNodes); continue; }  // not worth hiding
    const link = el("button", { type: "button", class: "more-link", "aria-expanded": "false",
      onclick: () => { const open = p.classList.toggle("expanded");
                       link.textContent = open ? " less" : " more"; link.setAttribute("aria-expanded", String(open)); } },
      " more");
    p.append(rest, link);
  }
}

// ---------- boot ----------
(async () => {
  await refreshStatus();
  refreshBrowser();
  await Promise.all([loadSettings(), loadResume(), loadWriting(), loadStories(), loadSearches(), loadProfile(), loadAnswers()]).catch((e) => toast(e.message, true));
  shortenHelp();
  // First launch (nothing set up, no tab remembered): start with the guide
  let tab = status && !status.checks.profile && !status.checks.resume_txt ? "guide" : "setup";
  try { tab = localStorage.getItem("ap-tab") || tab; } catch {}
  showTab(tab);
  pollPipeline(); pollApply();
  setInterval(pollPipeline, 1500);
  setInterval(pollApply, 1500);
  setInterval(refreshStatus, 6000);
})();
