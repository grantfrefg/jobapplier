"""Claude Code / Codex set up from Setup's buttons (agent_setup.py): no terminal, no Node.js."""

import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path

import pytest

from applypilot import agent_setup, config


@pytest.fixture
def app_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    return tmp_path


def _tar(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _fake_web(monkeypatch, pages: dict[str, bytes]):
    """_fetch and _download served from `pages` (url -> bytes)."""
    monkeypatch.setattr(agent_setup, "_fetch", lambda url: pages[url])

    def download(url, dest, label):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(pages[url])
        return dest
    monkeypatch.setattr(agent_setup, "_download", download)


def _codex_pages(package: bytes, digest: str | None = None) -> dict:
    target = agent_setup.codex_target()
    url = f"https://releases.openai.com/codex/releases/1.2.3/codex-package-{target}.tar.gz"
    meta = {"tag_name": "rust-v1.2.3", "assets": [
        {"name": f"codex-package-{target}.tar.gz", "browser_download_url": url,
         "digest": "sha256:" + (digest or hashlib.sha256(package).hexdigest())}]}
    return {agent_setup.CODEX_LATEST: json.dumps(meta).encode(), url: package}


def test_codex_installs_into_the_apps_folder_and_is_found(app_dir, monkeypatch):
    exe = "codex.exe" if sys.platform == "win32" else "codex"
    _fake_web(monkeypatch, _codex_pages(_tar({f"bin/{exe}": b"#!/bin/sh\necho codex\n", "codex-path/rg": b"x"})))
    path = agent_setup.install_codex()
    assert path == app_dir / "tools" / "codex" / "1.2.3" / "bin" / exe and path.exists()
    assert agent_setup.codex_bin_dir() == path.parent
    assert Path(config.agent_cli("codex")).resolve().as_posix().lower() == path.resolve().as_posix().lower()


def test_a_download_that_fails_its_checksum_is_not_used(app_dir, monkeypatch):
    _fake_web(monkeypatch, _codex_pages(_tar({"bin/codex": b"x"}), digest="0" * 64))
    with pytest.raises(RuntimeError, match="checksum"):
        agent_setup.install_codex()
    assert agent_setup.codex_bin_dir() is None


def test_an_archive_writing_outside_its_folder_is_refused(app_dir, monkeypatch):
    _fake_web(monkeypatch, _codex_pages(_tar({"../../evil": b"x", "bin/codex": b"x"})))
    with pytest.raises(RuntimeError, match="Unexpected file"):
        agent_setup.install_codex()
    assert not (app_dir.parent / "evil").exists()


def test_claude_uses_the_manifest_checksum_and_runs_its_own_install(app_dir, monkeypatch):
    plat = agent_setup.claude_platform()
    name = "claude.exe" if plat.startswith("win32") else "claude"
    binary = b"fake claude"
    base = agent_setup.CLAUDE_BASE
    manifest = {"platforms": {plat: {"checksum": hashlib.sha256(binary).hexdigest(), "size": len(binary)}}}
    _fake_web(monkeypatch, {f"{base}/latest": b"9.9.9\n", f"{base}/9.9.9/manifest.json": json.dumps(manifest).encode(),
                            f"{base}/9.9.9/{plat}/{name}": binary})
    ran = []
    monkeypatch.setattr(agent_setup, "_run", lambda cmd, env=None, cwd=None: ran.append(cmd))
    monkeypatch.setattr(config, "agent_cli", lambda n: "/home/me/.local/bin/claude")
    assert agent_setup.install_claude() == Path("/home/me/.local/bin/claude")
    assert ran and ran[0][1] == "install"
    assert not list((app_dir / "tools" / "downloads").glob("claude-*"))  # the downloaded copy is removed

    manifest["platforms"][plat]["checksum"] = "f" * 64
    _fake_web(monkeypatch, {f"{base}/latest": b"9.9.9", f"{base}/9.9.9/manifest.json": json.dumps(manifest).encode(),
                            f"{base}/9.9.9/{plat}/{name}": binary})
    with pytest.raises(RuntimeError, match="checksum"):
        agent_setup.install_claude()


def test_browser_control_runs_on_playwrights_own_node(app_dir, monkeypatch):
    monkeypatch.setattr(agent_setup, "bundled_node", lambda: "/app/playwright/driver/node")
    monkeypatch.setattr(agent_setup.shutil, "which", lambda name: None)  # no Node.js installed
    assert agent_setup.mcp_command() is None
    pkg = app_dir / "tools" / "mcp" / "node_modules" / "@playwright" / "mcp"
    pkg.mkdir(parents=True)
    (pkg / "package.json").write_text(json.dumps({"bin": {"mcp-server-playwright": "cli.js"}}))
    (pkg / "cli.js").write_text("")
    command, lead = agent_setup.mcp_command()
    assert command == "/app/playwright/driver/node" and lead == [str(pkg / "cli.js")]

    from applypilot.apply import launcher
    cfg = launcher._make_mcp_config(9222)["mcpServers"]
    assert cfg["playwright"]["command"] == "/app/playwright/driver/node"
    assert cfg["playwright"]["args"][0] == str(pkg / "cli.js")
    assert "--cdp-endpoint=http://localhost:9222" in cfg["playwright"]["args"]
    assert "gmail" not in cfg  # the Gmail helper needs Node.js installed: left out without it


def test_unknown_step_and_failures_are_reported_not_raised(app_dir, monkeypatch, capsys):
    assert agent_setup.main("nope") == 2

    def boom():
        raise RuntimeError("no network")
    monkeypatch.setitem(agent_setup.STEPS, "codex", boom)
    assert agent_setup.main("codex") == 1
    assert "Couldn't finish: no network" in capsys.readouterr().out
