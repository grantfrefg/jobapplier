"""Jobapplier configuration: paths, platform detection, user data."""

import os
import platform
import shutil
from pathlib import Path

# User data directory — all user-specific files live here
APP_DIR = Path(os.environ.get("APPLYPILOT_DIR", Path.home() / ".applypilot"))

# Core paths
DB_PATH = APP_DIR / "applypilot.db"
PROFILE_PATH = APP_DIR / "profile.json"
RESUME_PATH = APP_DIR / "resume.txt"
RESUME_PDF_PATH = APP_DIR / "resume.pdf"
SEARCH_CONFIG_PATH = APP_DIR / "searches.yaml"
ENV_PATH = APP_DIR / ".env"

# Generated output
TAILORED_DIR = APP_DIR / "tailored_resumes"
COVER_LETTER_DIR = APP_DIR / "cover_letters"
LOG_DIR = APP_DIR / "logs"

# Chrome worker isolation
CHROME_WORKER_DIR = APP_DIR / "chrome-workers"
APPLY_WORKER_DIR = APP_DIR / "apply-workers"

# Package-shipped config (YAML registries)
PACKAGE_DIR = Path(__file__).parent
CONFIG_DIR = PACKAGE_DIR / "config"


def get_chrome_path() -> str:
    """Auto-detect Chrome/Chromium executable path, cross-platform.

    Override with CHROME_PATH environment variable.
    """
    env_path = os.environ.get("CHROME_PATH")
    if env_path and Path(env_path).exists():
        return env_path

    system = platform.system()

    if system == "Windows":
        candidates = [
            Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))
            / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
        ]
    elif system == "Darwin":
        candidates = [
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
        ]
    else:  # Linux
        candidates = []
        for name in ("google-chrome", "google-chrome-stable", "chromium-browser", "chromium"):
            found = shutil.which(name)
            if found:
                candidates.append(Path(found))

    for c in candidates:
        if c and c.exists():
            return str(c)

    # Fall back to PATH search
    for name in ("google-chrome", "google-chrome-stable", "chromium-browser", "chromium", "chrome"):
        found = shutil.which(name)
        if found:
            return found

    # Edge is Chromium too (and ships with every Windows PC)
    for c in _edge_candidates():
        if c.exists():
            return str(c)

    raise FileNotFoundError(
        "Chrome/Chromium not found. Install Chrome or set CHROME_PATH environment variable."
    )


def get_chrome_user_data() -> Path:
    """Default Chrome user data directory, cross-platform."""
    system = platform.system()
    if system == "Windows":
        return Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data"
    elif system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "Google" / "Chrome"
    else:
        return Path.home() / ".config" / "google-chrome"


def ensure_dirs():
    """Create all required directories."""
    for d in [APP_DIR, TAILORED_DIR, COVER_LETTER_DIR, LOG_DIR, CHROME_WORKER_DIR, APPLY_WORKER_DIR]:
        d.mkdir(parents=True, exist_ok=True)


def load_profile() -> dict:
    """Load user profile from ~/.applypilot/profile.json."""
    import json
    if not PROFILE_PATH.exists():
        raise FileNotFoundError(
            f"Profile not found at {PROFILE_PATH}. Run `applypilot init` first."
        )
    from applypilot.profile_options import without_placeholders
    # Example values left from the template ("Your City") are never used as facts
    return without_placeholders(json.loads(PROFILE_PATH.read_text(encoding="utf-8")))


def load_search_config() -> dict:
    """Load search configuration from ~/.applypilot/searches.yaml ({} until one is saved).

    Never the bundled example: that's software-engineering searches in San Francisco, and
    using it silently sent people in other fields (and countries) after the wrong jobs.
    """
    import yaml
    if not SEARCH_CONFIG_PATH.exists():
        return {}
    return yaml.safe_load(SEARCH_CONFIG_PATH.read_text(encoding="utf-8")) or {}


def load_sites_config() -> dict:
    """Load sites.yaml configuration (sites list, manual_ats, blocked, etc.)."""
    import yaml
    path = CONFIG_DIR / "sites.yaml"
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def is_manual_ats(url: str | None) -> bool:
    """Check if a URL routes through an ATS that requires manual application."""
    if not url:
        return False
    sites_cfg = load_sites_config()
    domains = sites_cfg.get("manual_ats", [])
    url_lower = url.lower()
    return any(domain in url_lower for domain in domains)


def load_blocked_sites() -> tuple[set[str], list[str]]:
    """Load blocked sites and URL patterns from sites.yaml.

    Returns:
        (blocked_site_names, blocked_url_patterns)
    """
    cfg = load_sites_config()
    blocked = cfg.get("blocked", {})
    sites = set(blocked.get("sites", []))
    patterns = blocked.get("url_patterns", [])
    return sites, patterns


# ---------------------------------------------------------------------------
# Location filtering (shared by every discovery source)
# ---------------------------------------------------------------------------

_REMOTE_WORDS = ("remote", "anywhere", "work from home", "wfh", "distributed")

# Abbreviation -> full name, so "Sydney, NSW" also accepts "New South Wales"
AU_STATES = {
    "nsw": "New South Wales", "vic": "Victoria", "qld": "Queensland",
    "wa": "Western Australia", "sa": "South Australia", "tas": "Tasmania",
    "act": "Australian Capital Territory", "nt": "Northern Territory",
}


# Places in Greater London that job boards name on their own ("Croydon", "Canary Wharf"):
# a search in London keeps them ("City of London", "East London" already contain "London")
LONDON_AREAS = (
    "Canary Wharf", "Shoreditch", "Westminster", "Mayfair", "Holborn", "Farringdon", "Clerkenwell",
    "King's Cross", "Kings Cross", "Paddington", "Southwark", "Lambeth", "Camden",
    "Islington", "Hackney", "Tower Hamlets", "Stratford", "Greenwich", "Lewisham", "Croydon",
    "Bromley", "Wimbledon", "Kingston upon Thames", "Richmond", "Hammersmith", "Fulham",
    "Kensington", "Chelsea", "Ealing", "Hounslow", "Heathrow", "Uxbridge", "Harrow", "Wembley",
    "Barnet", "Enfield", "Romford", "Ilford", "Sutton", "Bexley", "Woolwich", "Docklands",
)


def location_accept_patterns(location: str) -> list[str]:
    """Accept patterns for a location like "Sydney, NSW" -> Sydney, NSW, New South Wales
    (and "London" -> London plus the London areas boards name on their own)."""
    patterns: list[str] = []
    for part in (p.strip() for p in location.split(",")):
        if not part or part.lower() in _REMOTE_WORDS:
            continue
        patterns.append(part)
        full = AU_STATES.get(part.lower())
        if full:
            patterns.append(full)
        if part.lower() in ("london", "greater london"):
            patterns += ["London", *LONDON_AREAS]
    return list(dict.fromkeys(patterns))


def fix_resume_file() -> None:
    """A resume saved letter-spaced ("P o w e r  B I", as some PDFs copy out) is rewritten as normal words, so the
    AI and the fact checks read it (its tools and employers all came out "not in the resume")."""
    try:
        text = RESUME_PATH.read_text(encoding="utf-8")
    except OSError:
        return
    from applypilot.scoring.facts import unspace
    fixed = unspace(text)
    if fixed != text:
        RESUME_PATH.with_name(RESUME_PATH.name + ".bak").write_text(text, encoding="utf-8")  # the original, kept
        RESUME_PATH.write_text(fixed.strip() + "\n", encoding="utf-8")


def load_location_filter(search_cfg: dict | None = None) -> tuple[list[str], list[str]]:
    """(accept, reject) location patterns from searches.yaml."""
    if search_cfg is None:
        search_cfg = load_search_config()
    accept = list(search_cfg.get("location_accept") or [])
    reject = list(search_cfg.get("location_reject_non_remote") or [])
    return accept, reject


# Names a remote job may give for the search's own country ("Remote - Australia", "Remote, APAC")
REMOTE_HOME = {
    "au": ("Australia", "AU", "AUS", "ANZ", "APAC", "APJ", "Asia Pacific", "Oceania",
           *AU_STATES, *AU_STATES.values(), "Sydney", "Melbourne", "Brisbane", "Perth", "Adelaide", "Canberra",
           "Hobart", "Darwin", "Gold Coast", "Newcastle", "Wollongong", "Geelong"),
    "uk": ("United Kingdom", "UK", "Great Britain", "GB", "England", "Scotland", "Wales", "Northern Ireland",
           "EMEA", "Europe", "London", "Manchester", "Birmingham", "Leeds", "Glasgow", "Edinburgh", "Bristol",
           "Liverpool", "Cardiff", "Belfast", "Sheffield", "Newcastle upon Tyne", "Nottingham", "Cambridge",
           "Oxford", "Reading"),
}
# Other countries and regions a remote job may name: such a job is dropped even when an abbreviation of yours
# also appears ("Remote, WA, US" is Washington, not Western Australia). Your own market's names don't count.
FOREIGN_PLACES = (
    "US", "USA", "U.S.", "United States", "America", "Americas", "North America", "LATAM", "Latin America",
    "Canada", "Mexico", "Brazil", "Argentina", "Colombia", "Chile", "UK", "United Kingdom", "England", "Ireland",
    "Europe", "EMEA", "EU", "Germany", "France", "Spain", "Portugal", "Italy", "Netherlands", "Belgium",
    "Poland", "Romania", "Czech Republic", "Czechia", "Hungary", "Ukraine", "Sweden", "Norway", "Denmark",
    "Finland", "Switzerland", "Austria", "Greece", "Turkey", "Israel", "UAE", "Dubai", "Saudi Arabia",
    "Egypt", "South Africa", "Nigeria", "Kenya", "India", "Pakistan", "Bangladesh", "Sri Lanka", "Philippines",
    "Vietnam", "Thailand", "Malaysia", "Indonesia", "Singapore", "China", "Hong Kong", "Taiwan", "Japan",
    "Korea", "New Zealand", "Australia",
)
# Words a remote location can have that don't name a place ("Fully remote", "Remote-first, worldwide")
_REMOTE_FILLER = {
    "remote", "anywhere", "work", "from", "home", "wfh", "distributed", "fully", "only", "based", "in", "the",
    "location", "locations", "position", "job", "or", "and", "any", "friendly", "first", "flexible", "office",
    "hybrid", "on", "site", "onsite", "worldwide", "global", "globally", "time", "zone", "timezone", "within",
    "country", "role", "opportunity", "possible", "option", "optional", "ok", "available",
    # hours, time zones and kinds of work ("Remote (AEST hours)", "Remote, Full-time", "work with us")
    "full", "part", "partial", "telecommute", "telework", "teleworking", "hours", "hour", "business", "aest",
    "aedt", "awst", "acst", "acdt", "aet", "nzst", "gmt", "bst", "utc", "cet", "contract", "permanent", "casual",
    "temporary", "temp", "with", "us", "you", "your", "team", "days", "week", "per", "a",
}
_home_cache: dict = {}


def _remote_home_names(accept: list[str] | None = None) -> tuple[str, ...]:
    """REMOTE_HOME for your places' country ("London" -> the UK's), else the market in use (the search's
    country, cached until searches.yaml changes)."""
    wanted = {a.lower() for a in accept or ()}
    for names in REMOTE_HOME.values():
        if wanted & {n.lower() for n in names}:
            return names
    try:
        stamp = SEARCH_CONFIG_PATH.stat().st_mtime
    except OSError:
        stamp = None
    if _home_cache.get("stamp", object()) != stamp:
        from applypilot import market
        try:
            key = market.current().key
        except Exception:
            key = "au"
        _home_cache.update(stamp=stamp, names=REMOTE_HOME.get(key, ()))
    return _home_cache["names"]


def location_ok(location: str | None, accept: list[str], reject: list[str]) -> bool:
    """Should a job at `location` be kept?

    Unknown locations are kept. A remote job is kept when it names nowhere else ("Remote", "Remote -
    worldwide") or names one of your places or your search's country ("Remote - Sydney", "Remote, Australia");
    one naming another country or city ("Remote - Poland", "US-Remote") is dropped: every remote job used to
    be kept, so a Sydney search showed jobs in Poland and the US. Otherwise reject patterns win, then the
    job must match an accept pattern -- unless no accept patterns are configured, in which case everything
    not rejected is kept. Patterns match whole words, so "WA" doesn't match "Warsaw".
    """
    import re
    if not location:
        return True
    loc = location.lower()

    def _hit(pattern: str) -> bool:
        return re.search(rf"(?<!\w){re.escape(pattern.lower())}(?!\w)", loc) is not None

    def _foreign(place: str) -> bool:
        # A short code ("US", "UK", "EU") counts only in capitals: "work with us" names no country
        if len(place.replace(".", "")) <= 3:
            return re.search(rf"(?<!\w){re.escape(place)}(?!\w)", location) is not None
        return _hit(place)

    if any(r in loc for r in _REMOTE_WORDS):
        if not accept:
            return True  # no places set: every remote job is in reach
        mine = [*accept, *_remote_home_names(accept)]
        mine_low = {m.lower() for m in mine}
        # A full name of yours ("Australia", "Sydney") wins over a foreign one; a short abbreviation ("WA")
        # doesn't, since it may be another country's ("Remote, WA, US")
        if any(_hit(m) for m in mine if len(m) > 3):
            return True
        if any(_foreign(f) for f in FOREIGN_PLACES if f.lower() not in mine_low):
            return False
        if any(_hit(m) for m in mine):
            return True
        return not [w for w in re.findall(r"[a-z]+", loc) if w not in _REMOTE_FILLER]

    if any(_hit(r) for r in reject):
        return False
    if not accept:
        return True
    return any(_hit(a) for a in accept)


def source_allowlist(search_cfg: dict, key: str) -> set[str] | None:
    """Names listed under `key` (e.g. smart_extract_sites), or None = use all."""
    if key not in search_cfg or search_cfg[key] is None:
        return None
    return {str(v).lower() for v in search_cfg[key]}


def load_blocked_sso() -> list[str]:
    """Load blocked SSO domains from sites.yaml."""
    cfg = load_sites_config()
    return cfg.get("blocked_sso", [])


def load_job_url_templates() -> dict[str, str]:
    """Site name -> job link template, for sites whose results carry an id but no link (sites.yaml)."""
    return {s["name"]: s["job_url"] for s in load_sites_config().get("sites", [])
            if isinstance(s, dict) and s.get("name") and s.get("job_url")}


def load_base_urls() -> dict[str, str | None]:
    """Load site base URLs for URL resolution from sites.yaml."""
    cfg = load_sites_config()
    return cfg.get("base_urls", {})


# ---------------------------------------------------------------------------
# Default values — referenced across modules instead of magic numbers
# ---------------------------------------------------------------------------

DEFAULTS = {
    "min_score": 7,
    "max_apply_attempts": 3,
    "max_tailor_attempts": 5,
    "poll_interval": 60,
    "apply_timeout": 300,
    "viewport": "1280x900",
    "score_batch_size": 10,  # jobs scored per LLM request
}


def load_env():
    """Load environment variables from ~/.applypilot/.env if it exists."""
    from dotenv import load_dotenv
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH)
    # Also try CWD .env as fallback
    load_dotenv()


# ---------------------------------------------------------------------------
# Execution engine — which driver performs Stage 6 (auto-apply)
# ---------------------------------------------------------------------------

ENGINE_CLAUDE_CODE = "claude_code"
ENGINE_LOCAL_PLAYWRIGHT = "local_playwright"
ENGINE_CODEX = "codex"  # OpenAI's Codex CLI drives the browser, like Claude Code
EXECUTION_ENGINES = (ENGINE_CLAUDE_CODE, ENGINE_LOCAL_PLAYWRIGHT, ENGINE_CODEX)
AGENT_ENGINES = {ENGINE_CLAUDE_CODE: "claude", ENGINE_CODEX: "codex"}  # engine -> its CLI

# Default Gemini model, for every stage, when LLM_MODEL isn't set
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
LOCAL_ENGINE_DEFAULT_MODEL = DEFAULT_GEMINI_MODEL

# ---------------------------------------------------------------------------
# AI provider: which model writes resumes, scores jobs and fills forms
# ---------------------------------------------------------------------------

PROVIDER_GEMINI = "gemini"
PROVIDER_OPENAI = "openai"
PROVIDER_ANTHROPIC = "anthropic"
PROVIDER_LOCAL = "local"
# Your ChatGPT or Claude plan, through its own CLI signed in on this computer (llm_cli.py)
PROVIDER_CODEX_CLI = "codex_cli"
PROVIDER_CLAUDE_CLI = "claude_cli"
# provider -> (env var holding its key or URL, default model, display name).
# The subscription providers have no key ("") and default to their CLI's own model ("").
PROVIDERS = {
    PROVIDER_GEMINI: ("GEMINI_API_KEY", DEFAULT_GEMINI_MODEL, "Google Gemini"),
    PROVIDER_OPENAI: ("OPENAI_API_KEY", "gpt-5-mini", "OpenAI (ChatGPT)"),
    PROVIDER_ANTHROPIC: ("ANTHROPIC_API_KEY", "claude-opus-5-5", "Anthropic (Claude)"),
    PROVIDER_LOCAL: ("LLM_URL", "local-model", "Local model server"),
    PROVIDER_CODEX_CLI: ("", "", "ChatGPT subscription (via Codex)"),
    PROVIDER_CLAUDE_CLI: ("", "", "Claude subscription (via Claude Code)"),
}
SUBSCRIPTION_CLIS = {PROVIDER_CODEX_CLI: "codex", PROVIDER_CLAUDE_CLI: "claude"}  # provider -> its CLI
_AUTO_ORDER = (PROVIDER_LOCAL, PROVIDER_GEMINI, PROVIDER_OPENAI, PROVIDER_ANTHROPIC)


def get_llm_provider() -> str | None:
    """The provider to use: LLM_PROVIDER when it's set and has its key (or, for a
    subscription, its CLI is installed), else the first one with a key (a local server
    URL, then Gemini, OpenAI, Anthropic). A subscription is only used when chosen."""
    chosen = os.environ.get("LLM_PROVIDER", "").strip().lower()
    if chosen in SUBSCRIPTION_CLIS:
        if agent_cli(SUBSCRIPTION_CLIS[chosen]):
            return chosen
    elif chosen in PROVIDERS and os.environ.get(PROVIDERS[chosen][0], "").strip():
        return chosen
    for provider in _AUTO_ORDER:
        if os.environ.get(PROVIDERS[provider][0], "").strip():
            return provider
    return None


def provider_key(provider: str | None) -> str:
    """The provider's API key (or, for a local server, its URL; "" for a subscription)."""
    if provider not in PROVIDERS or not PROVIDERS[provider][0]:
        return ""
    return os.environ.get(PROVIDERS[provider][0], "").strip()


def _model_fits(provider: str, model: str) -> bool:
    m = model.lower()
    if provider == PROVIDER_GEMINI:
        return m.startswith("gemini")
    if provider == PROVIDER_ANTHROPIC:
        return m.startswith("claude")
    if provider in (PROVIDER_OPENAI, PROVIDER_CODEX_CLI):
        return not m.startswith(("gemini", "claude"))
    if provider == PROVIDER_CLAUDE_CLI:
        return m.startswith("claude") or m in ("opus", "sonnet", "haiku", "fable")
    return True


def get_llm_model(provider: str | None = None) -> str:
    """LLM_MODEL when it names a model of this provider, else the provider's default
    (so switching provider never sends a Gemini model name to OpenAI)."""
    provider = provider or get_llm_provider() or PROVIDER_GEMINI
    model = os.environ.get("LLM_MODEL", "").strip()
    if provider == PROVIDER_CODEX_CLI and not model:
        model = os.environ.get("CODEX_MODEL", "").strip()  # the Codex apply engine's model setting
    if model and _model_fits(provider, model):
        return model
    return PROVIDERS.get(provider, PROVIDERS[PROVIDER_GEMINI])[1]

# Persistent browser profile for the local engine (keeps SEEK/Workday logins)
LOCAL_BROWSER_PROFILE_DIR = APP_DIR / "local-playwright-profile"
# The current application's resume and cover letter, in a visible folder so
# they're easy to pick in the browser's file picker (~/.applypilot is hidden).
# Holds only the job being applied to.
UPLOAD_DIR = Path(os.environ.get("APPLYPILOT_UPLOAD_DIR", Path.home() / "Jobapplier uploads"))


def get_execution_engine() -> str:
    """Return the configured apply engine from EXECUTION_ENGINE.

    Unset, empty, or unrecognised values fall back to "claude_code" so the
    original paid Claude Code flow stays the default.
    """
    raw = os.environ.get("EXECUTION_ENGINE", "").strip().lower()
    if raw in EXECUTION_ENGINES:
        return raw
    if raw:
        import logging
        logging.getLogger(__name__).warning(
            "Unknown EXECUTION_ENGINE=%r — falling back to %r. Valid values: %s",
            raw, ENGINE_CLAUDE_CODE, ", ".join(EXECUTION_ENGINES),
        )
    return ENGINE_CLAUDE_CODE


def get_local_engine_model() -> str:
    """Model the local engine fills forms with: the chosen provider's (see get_llm_model)."""
    return get_llm_model()


def has_playwright() -> bool:
    """True if the Playwright Python package is importable."""
    import importlib.util
    return importlib.util.find_spec("playwright") is not None


# Where the desktop app keeps Playwright's Chromium (outside the app bundle,
# so installing it never touches a signed .app / Program Files).
BROWSERS_DIR = APP_DIR / "browsers"


def playwright_browsers_dir() -> Path:
    """Directory Playwright installs browsers into (honours PLAYWRIGHT_BROWSERS_PATH)."""
    env = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if env and env != "0":
        return Path(env)
    system = platform.system()
    if system == "Windows":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ms-playwright"
    if system == "Darwin":
        return Path.home() / "Library" / "Caches" / "ms-playwright"
    return Path.home() / ".cache" / "ms-playwright"


def has_playwright_chromium() -> bool:
    """True if a Playwright-managed Chromium has been downloaded."""
    root = playwright_browsers_dir()
    return root.is_dir() and any(root.glob("chromium-*"))


def find_system_browsers() -> list[str]:
    """Installed Chrome / Edge / Chromium executables the local engine can drive.

    Edge ships with every Windows PC, so Windows users normally need no download.
    """
    found: list[str] = []
    try:
        found.append(get_chrome_path())
    except FileNotFoundError:
        pass

    candidates = _edge_candidates()
    if platform.system() == "Darwin":
        candidates.append(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    for c in candidates:
        if c.exists() and str(c) not in found:
            found.append(str(c))
    return found


def _edge_candidates() -> list[Path]:
    """Where Microsoft Edge is installed (Chromium, so the engines can drive it)."""
    system = platform.system()
    if system == "Windows":
        return [Path(os.environ.get(var, default)) / "Microsoft/Edge/Application/msedge.exe"
                for var, default in (("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
                                     ("PROGRAMFILES", r"C:\Program Files"))]
    if system == "Darwin":
        return [Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")]
    return [Path(p) for p in map(shutil.which, ("microsoft-edge", "microsoft-edge-stable")) if p]


def _tool_dirs() -> list[Path]:
    """Where installers put the claude / codex / npx commands. A double-clicked app
    (above all on a Mac) doesn't get the terminal's PATH, so it looks here too."""
    home = Path.home()
    dirs = [home / ".local/bin", home / ".claude/local", home / ".npm-global/bin",
            home / ".volta/bin", home / ".bun/bin"]
    if platform.system() == "Windows":
        dirs += [Path(os.environ.get("APPDATA", home / "AppData/Roaming")) / "npm",
                 Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "nodejs",
                 Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local")) / "Microsoft/WinGet/Links"]
    else:
        dirs += [Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
    dirs += sorted((home / ".nvm/versions/node").glob("*/bin"), reverse=True)  # nvm: newest Node first
    from applypilot.agent_setup import codex_bin_dir  # Codex installed by Setup's button, in the app's folder
    codex = codex_bin_dir()
    return ([codex] if codex else []) + dirs


def extend_tool_path() -> None:
    """Add the usual install folders of claude, codex and npx to PATH (once).
    Child processes inherit it, so the agents can start npx for the browser too."""
    current = os.environ.get("PATH", "").split(os.pathsep)
    extra = [str(d) for d in _tool_dirs() if d.is_dir() and str(d) not in current]
    if extra:
        os.environ["PATH"] = os.pathsep.join(current + extra)


def agent_cli(name: str) -> str | None:
    """Full path of an agent CLI ("claude" or "codex"), or None if it isn't installed.
    A full path matters on Windows, where npm installs them as .cmd files."""
    extend_tool_path()
    return shutil.which(name)


def is_desktop_app() -> bool:
    """True when running as the double-click desktop app (friend mode)."""
    return os.environ.get("APPLYPILOT_DESKTOP") == "1"


# ---------------------------------------------------------------------------
# Tier system — feature gating by installed dependencies
# ---------------------------------------------------------------------------

TIER_LABELS = {
    1: "Discovery",
    2: "AI Scoring & Tailoring",
    3: "Full Auto-Apply",
}

TIER_COMMANDS: dict[int, list[str]] = {
    1: ["init", "run discover", "run enrich", "status", "dashboard"],
    2: ["run score", "run tailor", "run cover", "run pdf", "run"],
    3: ["apply"],
}


def get_tier() -> int:
    """Detect the current tier based on available dependencies.

    Tier 1 (Discovery):            Python + pip
    Tier 2 (AI Scoring & Tailoring): + LLM API key
    Tier 3 (Full Auto-Apply):       + Claude Code CLI + Chrome
                                    (or Codex CLI with EXECUTION_ENGINE=codex;
                                     or, with EXECUTION_ENGINE=local_playwright,
                                     an AI key + Playwright)
    """
    load_env()

    if not get_llm_provider():
        return 1

    if get_execution_engine() == ENGINE_LOCAL_PLAYWRIGHT:
        if has_playwright():
            return 3
        return 2

    has_agent = agent_cli(AGENT_ENGINES.get(get_execution_engine(), "claude")) is not None
    try:
        get_chrome_path()
        has_chrome = True
    except FileNotFoundError:
        has_chrome = False

    if has_agent and has_chrome:
        return 3

    return 2


def check_tier(required: int, feature: str) -> None:
    """Raise SystemExit with a clear message if the current tier is too low.

    Args:
        required: Minimum tier needed (1, 2, or 3).
        feature: Human-readable description of the feature being gated.
    """
    current = get_tier()
    if current >= required:
        return

    from rich.console import Console
    _console = Console(stderr=True)

    missing: list[str] = []
    if required >= 2 and not get_llm_provider():
        chosen = os.environ.get("LLM_PROVIDER", "").strip().lower()
        if chosen in SUBSCRIPTION_CLIS:
            missing.append(f"The {SUBSCRIPTION_CLIS[chosen]} CLI for your subscription — install it and sign in "
                           "(Setup shows how), or choose another AI in Setup")
        else:
            missing.append("AI API key — run [bold]applypilot init[/bold] or set GEMINI_API_KEY, OPENAI_API_KEY "
                           "or ANTHROPIC_API_KEY")
    if required >= 3 and get_execution_engine() == ENGINE_LOCAL_PLAYWRIGHT:
        if not has_playwright():
            missing.append("Playwright — run [bold]pip install playwright && playwright install chromium[/bold]")
    elif required >= 3:
        if get_execution_engine() == ENGINE_CODEX and not agent_cli("codex"):
            missing.append("Codex — Setup → AI and applying → Install Codex, then Sign in")
        elif get_execution_engine() == ENGINE_CLAUDE_CODE and not agent_cli("claude"):
            missing.append("Claude Code — Setup → AI and applying → Install Claude Code, then Sign in")
        try:
            get_chrome_path()
        except FileNotFoundError:
            missing.append("Chrome/Chromium — install or set CHROME_PATH")

    _console.print(
        f"\n[red]'{feature}' requires {TIER_LABELS.get(required, f'Tier {required}')} (Tier {required}).[/red]\n"
        f"Current tier: {TIER_LABELS.get(current, f'Tier {current}')} (Tier {current})."
    )
    if missing:
        _console.print("\n[yellow]Missing:[/yellow]")
        for m in missing:
            _console.print(f"  - {m}")
    _console.print()
    raise SystemExit(1)
