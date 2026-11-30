"""Set up Claude Code or Codex for form filling from Setup's buttons, with no terminal.

Three parts, each a button in Setup -> AI and applying:

1. The program. Claude Code: the same steps as Anthropic's installer (claude.ai/install.sh and
   install.ps1): the latest version's manifest from downloads.claude.ai, the binary for this computer,
   its SHA-256 checked against the manifest, then `claude install` (it puts `claude` in ~/.local/bin).
   Codex: the same package OpenAI's installer uses (codex-package-<target>.tar.gz from
   releases.openai.com), its SHA-256 checked against the release's list, unpacked into the app's own
   folder (~/.applypilot/tools/codex), nothing changed outside it.
2. Signing in: `claude auth login` / `codex login` open the browser (ui/server.py runs them).
3. Browser control. Both agents drive the browser through Playwright's MCP server, which runs on
   Node.js. Instead of asking people to install Node.js, it runs on the Node.js that ships inside
   Playwright (the app's own browser driver): npm (checked against the registry's sha512) installs
   @playwright/mcp into ~/.applypilot/tools/mcp.

Run as `applypilot agent-setup claude|codex|browser-control`, so Setup can show its progress.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

from applypilot import config, tls

CLAUDE_BASE = "https://downloads.claude.ai/claude-code-releases"
CODEX_LATEST = "https://releases.openai.com/codex/channels/latest"
NPM_LATEST = "https://registry.npmjs.org/npm/latest"
MCP_PACKAGE = "@playwright/mcp@latest"
TIMEOUT = 60


def tools_dir() -> Path:
    return config.APP_DIR / "tools"


def _say(text: str) -> None:
    print(text, flush=True)


def _fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "jobapplier"})
    with urllib.request.urlopen(req, timeout=TIMEOUT, context=tls.context()) as r:
        return r.read()


def _download(url: str, dest: Path, label: str) -> Path:
    """Stream a download to `dest`, printing progress every 10%."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "jobapplier"})
    with urllib.request.urlopen(req, timeout=TIMEOUT, context=tls.context()) as r, open(dest, "wb") as out:
        total = int(r.headers.get("Content-Length") or 0)
        done, shown = 0, -10
        while chunk := r.read(1 << 20):
            out.write(chunk)
            done += len(chunk)
            if total and done * 100 // total >= shown + 10:
                shown = done * 100 // total
                _say(f"  {label}: {shown}% of {total // (1 << 20)} MB")
    return dest


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _check(path: Path, expected: str, label: str) -> None:
    if _sha256(path) != expected.lower():
        path.unlink(missing_ok=True)
        raise RuntimeError(f"{label} didn't match its published checksum, so it wasn't used. Try again.")
    _say(f"  {label}: checksum OK")


def _arch() -> str:
    """'arm64' or 'x64'. An Intel build of this app on an Apple Silicon Mac runs under Rosetta and
    reports x86_64; the native arm64 programs are the right ones there (as Anthropic's installer does)."""
    machine = platform.machine().lower()
    if machine in ("arm64", "aarch64"):
        return "arm64"
    if sys.platform == "darwin":
        try:
            out = subprocess.run(["sysctl", "-n", "sysctl.proc_translated"], capture_output=True, text=True,
                                 timeout=5).stdout.strip()
            if out == "1":
                return "arm64"
        except (OSError, subprocess.SubprocessError):
            pass
    if sys.platform == "win32" and os.environ.get("PROCESSOR_ARCHITECTURE", "").upper() == "ARM64":
        return "arm64"
    return "x64"


def _musl() -> bool:
    return any(Path(p).exists() for p in ("/lib/libc.musl-x86_64.so.1", "/lib/libc.musl-aarch64.so.1"))


def _run(cmd: list[str], env: dict | None = None, cwd: Path | None = None) -> None:
    """Run a step, showing its output; raise if it fails."""
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace", env=env, cwd=cwd, creationflags=flags)
    for line in proc.stdout:
        line = line.rstrip()
        if line:
            _say("  " + line)
    if proc.wait():
        raise RuntimeError(f"{Path(cmd[0]).name} stopped with exit code {proc.returncode}")


# -- 1. the programs -------------------------------------------------------------------------------

def claude_platform() -> str:
    arch = _arch()
    if sys.platform == "win32":
        return f"win32-{arch}"
    if sys.platform == "darwin":
        return f"darwin-{arch}"
    return f"linux-{arch}" + ("-musl" if _musl() else "")


def install_claude(run_install: bool = True) -> Path:
    _say("Installing Claude Code (from downloads.claude.ai)…")
    version = _fetch(f"{CLAUDE_BASE}/latest").decode().strip()
    if not version[:1].isdigit() or len(version) > 40:
        raise RuntimeError("downloads.claude.ai didn't give a version (it may be unreachable from here)")
    manifest = json.loads(_fetch(f"{CLAUDE_BASE}/{version}/manifest.json"))
    plat = claude_platform()
    entry = (manifest.get("platforms") or {}).get(plat) or {}
    checksum = str(entry.get("checksum") or "")
    if len(checksum) != 64:
        raise RuntimeError(f"Claude Code {version} has no download for this computer ({plat})")
    name = "claude.exe" if plat.startswith("win32") else "claude"
    binary = _download(f"{CLAUDE_BASE}/{version}/{plat}/{name}",
                       tools_dir() / "downloads" / f"claude-{version}-{plat}{'.exe' if name.endswith('.exe') else ''}",
                       f"Claude Code {version}")
    _check(binary, checksum, f"Claude Code {version}")
    binary.chmod(0o755)
    if not run_install:
        return binary
    _say("Setting up Claude Code…")
    try:
        _run([str(binary), "install"], cwd=binary.parent)  # puts `claude` in ~/.local/bin, as the installer does
    finally:
        binary.unlink(missing_ok=True)
    found = config.agent_cli("claude")
    if not found:
        raise RuntimeError("Claude Code installed, but its `claude` command wasn't found afterwards")
    _say(f"Claude Code is installed: {found}")
    return Path(found)


def codex_target() -> str:
    arch = "aarch64" if _arch() == "arm64" else "x86_64"
    if sys.platform == "win32":
        return f"{arch}-pc-windows-msvc"
    if sys.platform == "darwin":
        return f"{arch}-apple-darwin"
    return f"{arch}-unknown-linux-musl"


def codex_bin_dir() -> Path | None:
    """bin/ of the Codex this app installed, if any."""
    try:
        version = (tools_dir() / "codex" / "current.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    path = tools_dir() / "codex" / version / "bin"
    return path if path.is_dir() else None


def _safe_extract(archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as tar:
        root = dest.resolve()
        for member in tar.getmembers():
            target = (dest / member.name).resolve()
            if (root not in target.parents and target != root) or member.issym() or member.islnk():
                raise RuntimeError(f"Unexpected file in the download: {member.name}")
        try:
            tar.extractall(dest, filter="data")
        except TypeError:  # Python < 3.12
            tar.extractall(dest)  # noqa: S202 - every member checked above


def install_codex() -> Path:
    _say("Installing Codex (from releases.openai.com)…")
    meta = json.loads(_fetch(CODEX_LATEST))
    version = str(meta.get("tag_name") or "").removeprefix("rust-v")
    if not version[:1].isdigit():
        raise RuntimeError("releases.openai.com didn't give a Codex version")
    target = codex_target()
    asset_name = f"codex-package-{target}.tar.gz"
    asset = next((a for a in meta.get("assets") or [] if a.get("name") == asset_name), None)
    if not asset or not str(asset.get("digest", "")).startswith("sha256:"):
        raise RuntimeError(f"Codex {version} has no package for this computer ({target})")
    archive = _download(asset["browser_download_url"], tools_dir() / "downloads" / asset_name, f"Codex {version}")
    _check(archive, asset["digest"].split(":", 1)[1], f"Codex {version}")
    dest = tools_dir() / "codex" / version
    if dest.exists():
        shutil.rmtree(dest)
    _say("Unpacking…")
    try:
        _safe_extract(archive, dest)
    finally:
        archive.unlink(missing_ok=True)
    exe = dest / "bin" / ("codex.exe" if sys.platform == "win32" else "codex")
    if not exe.exists():
        raise RuntimeError("The Codex package had no codex program in it")
    if sys.platform != "win32":
        for f in (dest / "bin").iterdir():
            f.chmod(0o755)
        for f in (dest / "codex-path").glob("*"):
            f.chmod(0o755)
    (tools_dir() / "codex" / "current.txt").write_text(version, encoding="utf-8")
    for old in (tools_dir() / "codex").iterdir():  # earlier versions this app installed
        if old.is_dir() and old.name != version:
            shutil.rmtree(old, ignore_errors=True)
    _say(f"Codex {version} is installed: {exe}")
    return exe


# -- 3. browser control (Playwright's MCP server on Playwright's own Node.js) ---------------------

def bundled_node() -> str | None:
    """The Node.js inside Playwright's driver (shipped with this app)."""
    try:
        from playwright._impl._driver import compute_driver_executable
        node = compute_driver_executable()[0]
    except Exception:
        return None
    return node if node and Path(node).exists() else None


def mcp_script() -> Path | None:
    """@playwright/mcp's command file, if this app installed it."""
    pkg = tools_dir() / "mcp" / "node_modules" / "@playwright" / "mcp"
    try:
        data = json.loads((pkg / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    bin_ = data.get("bin")
    rel = bin_ if isinstance(bin_, str) else next(iter((bin_ or {}).values()), None)
    script = pkg / rel if rel else None
    return script if script and script.exists() else None


def mcp_command() -> tuple[str, list[str]] | None:
    """(command, leading arguments) to start Playwright's MCP server: the copy installed here on
    Playwright's Node.js, else npx when Node.js is installed. None when neither is available."""
    node, script = bundled_node(), mcp_script()
    if node and script:
        return node, [str(script)]
    config.extend_tool_path()
    npx = shutil.which("npx")
    if npx:
        return npx, [MCP_PACKAGE]
    return None


def install_browser_control() -> Path:
    _say("Setting up browser control (Playwright's MCP server)…")
    node = bundled_node()
    if not node:
        raise RuntimeError("Playwright's Node.js wasn't found in this app")
    meta = json.loads(_fetch(NPM_LATEST))
    dist = meta.get("dist") or {}
    integrity = str(dist.get("integrity") or "")
    if not integrity.startswith("sha512-") or not dist.get("tarball"):
        raise RuntimeError("The npm registry didn't give a checked download for npm")
    archive = _download(dist["tarball"], tools_dir() / "downloads" / "npm.tgz", f"npm {meta.get('version', '')}")
    digest = base64.b64encode(hashlib.sha512(archive.read_bytes()).digest()).decode()
    if digest != integrity.removeprefix("sha512-"):
        archive.unlink(missing_ok=True)
        raise RuntimeError("npm didn't match its published checksum, so it wasn't used. Try again.")
    npm_dir = tools_dir() / "npm"
    if npm_dir.exists():
        shutil.rmtree(npm_dir)
    try:
        _safe_extract(archive, npm_dir)
    finally:
        archive.unlink(missing_ok=True)
    npm_cli = npm_dir / "package" / "bin" / "npm-cli.js"
    prefix = tools_dir() / "mcp"
    prefix.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, npm_config_cache=str(tools_dir() / "npm-cache"), npm_config_update_notifier="false",
               PATH=os.pathsep.join([str(Path(node).parent), os.environ.get("PATH", "")]))
    _say(f"Installing {MCP_PACKAGE}…")
    _run([node, str(npm_cli), "install", "--prefix", str(prefix), "--no-audit", "--no-fund",
          "--loglevel", "error", MCP_PACKAGE], env=env)
    script = mcp_script()
    if not script:
        raise RuntimeError("@playwright/mcp didn't install")
    _say("Checking it starts…")
    _run([node, str(script), "--version"])
    _say("Browser control is ready.")
    return script


STEPS = {"claude": install_claude, "codex": install_codex, "browser-control": install_browser_control}


def main(step: str) -> int:
    if step not in STEPS:
        _say(f"Unknown step: {step} (one of {', '.join(STEPS)})")
        return 2
    try:
        STEPS[step]()
    except Exception as e:  # shown in Setup's log
        _say(f"Couldn't finish: {e}")
        return 1
    return 0
