"""Load orchestration settings: kit defaults (config.json) deep-merged with
optional project overrides (config.local.json, never touched by the installer)."""
from __future__ import annotations

import json
from pathlib import Path

ORCH = Path(__file__).resolve().parents[1]
DEFAULTS = ORCH / "config.json"
LOCAL = ORCH / "config.local.json"


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load(defaults: Path = DEFAULTS, local: Path | None = LOCAL) -> dict:
    cfg = json.loads(Path(defaults).read_text())
    if local is not None and Path(local).exists():
        cfg = _merge(cfg, json.loads(Path(local).read_text()))
    return cfg
