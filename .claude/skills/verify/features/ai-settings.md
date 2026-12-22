# AI and applying

How applications get filled in and which AI writes everything. The step has two parts:
- **Engine:** Browser engine (you submit), Claude Code, or Codex.
- **AI provider:** Gemini, OpenAI or Anthropic key, or a ChatGPT / Claude subscription through its CLI. It also has model, request limits and CapSolver.

**Save settings** writes `.env` (`EXECUTION_ENGINE`, `LLM_PROVIDER`, `*_API_KEY`, `GEMINI_DAILY_LIMIT`…).

## Sub-features

- **Engine radios.** They are `input[name="engine"]`. Switching to Claude Code or Codex asks to confirm, then shows the set-up steps in `#agent-help` (install, browser control, sign in).
- **Provider choice.** `#provider` shows only that provider's fields (`[data-provider=…]`). **Request limits** (`details[data-provider="gemini"]`) is collapsed by default.
- **Masked keys.** Saved keys come back masked, so the real key is never put in the page.
- **The engine badge.** The header's `#engine-badge` names the engine in use.

## How to get to it (user POV)

1. **1. Setup** → **AI and applying**.
2. Pick an engine and a provider, and paste a key.
3. Press **Save settings** and look for "Settings saved".

## Driving it with drive.py

Journey `ai`:
1. Picks the Browser engine.
2. Opens **Request limits** and sets the daily limit to 321.
3. Saves, and checks the toast, `.env`, the engine badge, and that `#gemini` doesn't show the seeded key.

## Gotchas

- **Request limits starts collapsed.** Its fields aren't visible until you click the summary, and filling a hidden field times out.
- **Leave the set-up and test buttons alone.** Switching to Claude Code or Codex opens a `confirm()` and the set-up buttons download real tools, so a journey there must accept the dialog and stop before **Install**. Test AI and Test browser call the network with the fake key.
