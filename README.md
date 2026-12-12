# Blob Assistant

<img src="integrations/desktop/blob-assistant-256.png" alt="Blob Assistant" width="96" align="right" />

A local-first AI agent for your own computer. It works with **local Ollama models**, your **ChatGPT plan**
(Sign in with ChatGPT — no API key) and **frontier APIs** (Anthropic Claude, Google Gemini, OpenAI, DeepSeek, xAI,
OpenRouter, Groq, Mistral, Kimi Code or any OpenAI-compatible server), with real tools: files and code, terminal, browser, desktop apps, Blender, image generation and more.

Developed by [blobidea.com](https://blobidea.com) · MIT license

---

## Install (one command)

**Linux / macOS**

```bash
curl -fsSL https://raw.githubusercontent.com/siyahkarga/blob-assistant/main/install.sh | bash
```

**Windows 10/11 (PowerShell)**

```powershell
irm https://raw.githubusercontent.com/siyahkarga/blob-assistant/main/install.ps1 | iex
```

The installer gets Git and Python 3.10+ if they are missing, downloads the latest release, creates a private
Python environment (about 30 MB, about a minute) and adds a **Blob Assistant** icon (Linux: app menu + GNOME dock,
macOS: Applications + Dock, Windows: Desktop + Start menu). Then it opens the app at `http://127.0.0.1:8090`.

**Nothing big is downloaded for you** — no models, no browser, no voice engines. Blob Assistant uses what is already
on your computer:

- **Local models:** if [Ollama](https://ollama.com/download) is running, the installed models are detected and the
  best one that fits your GPU (and supports tool calling) is chosen automatically. **Settings → Add-ons & Models**
  lists your models and a few that fit your GPU, with a Download button.
- **Your ChatGPT plan:** **Settings → Providers & Keys → Continue with ChatGPT** (Go, Plus, Pro or Business). Blob
  Assistant registers itself with OpenAI under its own name; usage counts against your plan and you can see and cap
  it in ChatGPT settings → Usage.
- **Remote models:** add a key in **Settings → Providers & Keys** (Claude, Gemini, OpenAI, Kimi Code, …). Each card
  has a step-by-step *How do I get a key?* guide.
- **Add-ons** (Settings → Add-ons & Models, install only if you want them): browser tools (uses your Chrome or
  Edge), spoken replies (Piper), voice input (faster-whisper). Anything you installed yourself is detected.

Manual install from a clone: `git clone https://github.com/siyahkarga/blob-assistant && cd blob-assistant && ./install.sh`

## Update

When a new version is out, an **Update** button appears at the bottom of the sidebar (the app looks every 3 hours,
also while it is open) and a notice says so once; it shows what is new before you update. The same is under
**Settings → General → About**. Blob Assistant downloads the new version, updates its Python packages and restarts
by itself. Your chats, keys and settings are kept: they live
outside the program folder.

## Open and close

- **Click the icon** → starts Blob Assistant in the background (if needed) and opens its window.
- The GPU card at the top of the sidebar holds three controls; pointing at one explains it:
  - **Local models** (switch): off takes every local model out of GPU memory (VRAM) and frees the GPU; online
    models keep working. On loads them again when a chat needs them.
  - **■ Stop**: stops everything running right now (local and online) and frees GPU memory; the app stays open.
  - **⏻ Quit** (or right-click the dock icon → *Shut down everything*): closes Blob Assistant and what it started:
    running chats, the agent's browser, background processes and, if you tick it, programs the agent opened.
- **Settings** is the gear icon at the bottom left.
- Terminal: `scripts/my_assistant_ctl.sh open|start|stop|restart|status` (Windows:
  `.venv\Scripts\python scripts\my_assistant_ctl.py …`).

---

## Features

- **Two personas:** **Assistant** (`/ass`) for everyday questions and **Agent** (`/age`) for real work on your
  computer. Add your own personas as YAML files in `~/.my_assistant/personas/` (see below).
- **Projects, sidebar search & filters:** every Agent chat belongs to a project folder with a `PROJECT.md` that new chats read, so work
  continues where it stopped. Search and filter across projects, chats, archived items and imported agents right from the sidebar (`⌘K` / `Ctrl+K`) — by date range, source, status, sort order, or a unified chronological timeline.
- **Side chat:** open a panel next to a running chat and ask questions about it without disturbing it. The side chat
  sees the main conversation and can look things up, but it never changes anything.
- **Agents talk to each other:** chats in the same project can message each other (`list_project_agents`,
  `send_agent_message`), for example a backend agent telling the frontend agent that an API changed. The message
  shows up in the other chat, which starts working on it at once (or after its current turn). A hop limit stops
  endless back-and-forth.
- **Built for local and frontier models:** per-model profiles (context size, sampling, thinking), a lean tool set for
  local models, streaming, prompt caching and reasoning round-trips for remote APIs, honest output budgets and
  automatic context compaction. Optional *advisor*: a local model can ask a frontier model when it gets stuck.
- **Per-chat settings:** model, reasoning effort, permission mode (Auto / Manual / Plan) and harness mode for each chat.
- **Interactive agent:** clickable choices (`ask_user`), waiting for real events (`wait_for_condition`, e.g. "continue
  when Blender is closed"), task lists, sub-agents, live browser view, terminal, logs and a media vault.
- **VRAM care:** a local model stays loaded while you use it and leaves VRAM 5 minutes after the last request;
  *Local GPU OFF* unloads everything without stopping remote chats.
- **Undo:** the project folder is snapshotted before each Agent turn; *⋯ → Checkpoints* or `/undo` puts the files
  back (your own git repository is never touched).
- **Skills:** reads Agent Skills (`SKILL.md` folders in `~/.my_assistant/skills`, `~/.agents/skills` or a project's
  `.agents/skills`), the format Claude Code, Codex and OpenCode use. Run one with `/skill-name`; the Agent can save
  new ones after asking.
- **Scheduled tasks:** prompts that run by themselves (daily, weekdays, every N hours, once, or cron), each in its
  own chat, with the result optionally sent to you on Telegram, Signal or WhatsApp (*Settings → Scheduled*).
- **MCP server (opt-in):** let Claude Code, Codex, OpenCode and other agents use Blob Assistant's desktop, Blender,
  image and browser tools (*Settings → Add-ons → MCP server* shows the command or config for each).
- **Messaging channels (optional):** Signal, WhatsApp and Telegram. Signal connects from *Contacts → Connect Signal*
  with a QR code, and your Signal contacts come over by themselves (all on *Off* until you choose). The contacts
  screen works like a messenger (photos, pictures and files, most recent first) and has people groups, quick
  actions (a task about a person for your local Assistant, bulk messages) and timed messages that go out word for
  word with no AI in between.
- **Other agents' chats (optional):** one *Import* button in the sidebar's *Other agents* section brings in your
  Claude Code, Codex, Antigravity and OpenCode chats, each agent in its own category grouped by folder, apart from
  your projects. Read them here and continue one in its agent with one click; ✕ closes them all. The agents' own
  files are never changed.
- **Contacts wall:** your contacts, their messages and photos are only given to models on this computer. The
  Assistant always runs on a local model, contact tools refuse online models, agent tools cannot read Blob
  Assistant's data or keys, and agent commands cannot reach Blob Assistant's address or Signal. While you have
  contacts, online models get no desktop, GUI or Blender code tools unless you allow it (*Settings → General →
  Safety*).
- **Voice (add-on):** spoken replies with Piper (small, CPU only; the voice for a language downloads the first time it
  speaks) and voice input with faster-whisper. GPU voices such as Chatterbox are used automatically if you install
  them yourself.

### Subscriptions: what works and why

| Plan | In Blob Assistant |
| :--- | :--- |
| ChatGPT Go / Plus / Pro / Business | **Sign in with ChatGPT** (OpenAI's official flow for open-source apps; Blob Assistant gets its own client id) |
| Kimi Code membership | the plan's **API key** from the Kimi Code console (Kimi's official way for other tools) |
| Claude Pro / Max | not possible — Anthropic does not let other apps use these plans; use an Anthropic API key |
| GitHub Copilot | not yet — needs Blob Assistant's own registered GitHub app; reusing VS Code's sign-in is not allowed |
| Google AI Ultra | not possible today — Google allows only a few partner apps; use a Gemini API key |
| SuperGrok / X Premium, Muse Code | not possible — partner apps / the vendor's own CLI only; use an API key |

Blob Assistant never borrows another program's identity to reach a subscription.

## Your data

Nothing personal is stored in the program folder.

| What | Where (default) |
| :--- | :--- |
| Chats, projects, memory, API keys and sign-ins (encrypted SQLite) | `~/.my_assistant/data/db/memory.sqlite3` |
| New project folders (when you do not pick one) | `~/Documents/BlobAssistant/projects/<name>` |
| `PROJECT.md` of a project | inside the project folder (for existing git repos: `~/.my_assistant/projects/<name>/`) |
| Your settings | `~/.my_assistant/config.yaml` |
| Your own personas / prompt changes | `~/.my_assistant/personas/*.yaml` |
| Your app playbooks | `~/.my_assistant/playbooks/*.yaml` |
| Extra rules for the Agent | `~/.my_assistant/USER.md` |

Config layering: `config/default_config.yaml` → `~/.my_assistant/config.yaml` → `~/.my_assistant/local_config.yaml`
(written by the Settings page) → environment variables.

### Your own personas

Built-in personas live in `config/personas/`. A file with the same `id` in `~/.my_assistant/personas/` overrides
only the fields it sets; a file with a new `id` adds a persona (it appears in the `/` command list).

```yaml
# ~/.my_assistant/personas/ass.yaml — use a specific model and a Turkish prompt for the Assistant
id: ass
model: gemma4:26b
system_prompt: "Sen {owner} için çalışan yardımcı bir asistansın. Tarih: {today}."
```

## Security

- Binds to `127.0.0.1` by default. Requests from other websites are blocked (origin/host checks against CSRF,
  cross-site WebSocket hijacking and DNS rebinding); every API route requires a login session.
- Optional password lock (**Settings → General**), login rate limiting, encrypted API keys, and terminal secrets
  that are injected without ever being shown to the model.
- Dangerous shell commands need approval; the *Plan* mode and side chats are read-only.
- The Agent's commands run in an OS sandbox (bubblewrap on Linux, Seatbelt on macOS) that can write only to the
  project and temp folders; leaving it always asks first.
- Outside-content rule: after the Agent reads web pages, search results, others' messages or MCP results, anything
  that sends data out (messages, `git push`, uploads, ssh, data-carrying URLs) needs your approval.
- The MCP server is off by default, needs a private token and never offers files, shell or messaging.
- Remote access from a phone: `tailscale serve --bg 8090` and turn on the password lock.

Found a security problem? Please open a private security advisory on GitHub instead of a public issue.

## Development

```bash
PYTHONPATH=. .venv/bin/python tests/test_system.py
PYTHONPATH=. .venv/bin/python tests/test_harness_v25.py
PYTHONPATH=. .venv/bin/python tests/test_security.py
PYTHONPATH=. .venv/bin/python tests/test_release_features.py
PYTHONPATH=. .venv/bin/python tests/test_window_placement.py
PYTHONPATH=. .venv/bin/python tests/test_subscriptions.py
PYTHONPATH=. .venv/bin/python tests/test_v13_features.py
```

Compare models on the same checkable tasks:

```bash
PYTHONPATH=. .venv/bin/python scripts/agent_eval.py --target ollama:gemma4:26b --target anthropic:claude-sonnet-4-5
```

A working copy without the installer marker is a *development copy*: the in-app updater never overwrites it.

## License

MIT © [blobidea.com](https://blobidea.com)
