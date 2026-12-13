# Changelog

## 1.3.23

- **Zero-flicker UI under heavy VRAM load (Linux Wayland + NVIDIA).**
  - Fixed three frontend compositor triggers during live streaming: removed global `scroll-behavior: smooth` on
    `.chat-messages` (smooth scrolling now applies only to explicit Jump-to-Top/Bottom clicks), stopped
    `updateWorkingIndicator()` from firing scroll animations on every 280 ms progress tick when height hasn't grown,
    coalesced `stream_delta` Markdown renders (~64 ms), and replaced per-frame `box-shadow` animations with cheap
    `opacity` keyframes.
  - Added automatic Low-VRAM Safe Compositor mode (`body.vram-tight`) when GPU VRAM reaches `≥88%` or `≤1.5 GB` free,
    pausing decorative infinite CSS animations so Chromium's GPU tile pool stays calm.
  - Defaulted `app.launcher_software_gpu` to `"auto"` in `scripts/my_assistant_ctl.py`, automatically launching Blob
    Assistant's standalone app window with `--disable-gpu --disable-gpu-compositing` (0 MiB VRAM) on Linux Wayland +
    NVIDIA systems to eliminate Wayland GPU tile duplication/corruption completely (override anytime with `false`).
- **Faster `qwen4` multi-level thinking & KV-cache-preserving context pruning.**
  - Wired `qwen4`'s native Ollama thinking levels (`low` → `false`, `medium` → `"low"`, `high` → `"high"`,
    `extra` → `"xhigh"`) in `core/llm/model_profiles.py` and `core/llm/ollama.py` (with automatic boolean fallback for
    older Ollama builds), cutting routine `Medium` / `Low` wall-clock latency dramatically.
  - Added hysteresis pruning to `_prune_inflight_messages()` (reclaims ~28% headroom in one batch instead of trimming 1
    item on every single step), keeping llama.cpp's KV prefix cache warm across long tool loops.
  - Fixed `memory/profiler.py` background profiling when `llm.background_model` is `"auto"` or points to a deleted model:
    prefers a chat model already resident in VRAM (avoiding model swaps) and always runs with `effort="low"`.

## 1.3.22

- **Multi-line terminal TUI progress bars redraw cleanly in place.** Upgraded the PTY terminal renderer to support
  vertical cursor movement (`CSI A` / `CSI B` / `CSI E` / `CSI F`) and erase-below (`CSI 0J`) across a rolling row
  buffer, fixing repeated `pulling manifest` lines during multi-line `ollama pull` / `docker pull` / `pip` downloads.

## 1.3.21

- **Real Interactive PTY Terminal (`/ws/terminal`).** Upgraded Blob Assistant's built-in Terminal on Linux/macOS from
  blocking one-shot `POST /api/terminal/exec` (which hid output until completion, timed out at 60s, rejected `sudo`, and
  printed raw ANSI escape codes) to a **real persistent interactive bash PTY over WebSocket**:
  - **Live streaming output** with clean ANSI colors and in-place `\r` / CSI progress bars (such as `ollama pull`, `curl`,
    `pip`, `cargo` — zero `[?2026h` escape garbage, no 60s timeout).
  - **Real `sudo` & password prompt support:** automatically detects PTY `ECHO` disable (`termios`), switches the input to
    a masked password field (`🔒`), and sends the password directly to the PTY without echoing or storing it in history.
  - **Interactive input & controls:** supports `[Y/n]` prompts, `■ Ctrl+C` (`SIGINT`) button + shortcut, `↻` shell
    restart, persistent `cd`/`export`/virtualenvs, and automatic resize.

## 1.3.20

- **Single direction-aware chat scroll button (`↑` OR `↓`).** Never shows both scroll arrows together: shows only `↑` at
  the bottom or while scrolling up, and only `↓` at the top or while scrolling down — still centered at the bottom,
  revealed on proximity/scroll, and auto-hidden after 1 second.
- **Added `qwen4` & `inkling` local model profiles.** Configured `think: true` and `num_ctx: 32768` defaults in
  `core/llm/model_profiles.py` for `qwen4` and `inkling-2-mini`.

## 1.3.19

- **Zero-argument & small-model tool call recovery (`gemma3:4b`, etc.).** Fixed `parse_leaked_tool_calls()` rejecting
  zero-argument tool calls such as `` ```tool_call\n{"name": "blender_open"}\n``` `` when the model omits the
  `"arguments"` key, plus added recovery for flattened top-level arguments and zero-arg `` ```tool_code\nfn()\n``` ``
  fences (strictly allowlisted to active tools). Also raised the text `<tool_call>` bridge tool cap from 18 to 40 and
  preserved prior assistant tool calls in message history so small non-tool-calling models don't lose loaded Blender or
  desktop tools.

## 1.3.18

- **Centered, auto-hiding Jump-to-Top / Jump-to-Bottom buttons.** Moved the chat scroll navigation buttons (`↑` / `↓`)
  from the bottom-right corner (where they overlapped right-aligned messages and timestamps) to the **bottom center** in
  a horizontal pill pair. They stay hidden by default so nothing is obscured, smoothly appear when the cursor approaches
  the bottom-center zone or while scrolling, and automatically fade out after **1 second**.

## 1.3.17

- **GPU / Wayland compositor stability under heavy VRAM load.** Removed GPU-heavy `backdrop-filter: blur(...)` passes
  over scrolling chat streams (`.scroll-nav-btn`, `.chat-find-bar`, `#auth-overlay`) so Chromium/Brave on Linux
  Wayland + NVIDIA won't lose compositor tiles into black/transparent patches when VRAM is saturated by local models or
  3D apps. Added amber/red VRAM pressure color warnings (`≥82%` / `≥92%`) on the sidebar GPU bar and an optional
  `app.launcher_software_gpu: true` mode for a completely VRAM-free UI window.
- **No stray empty project folders for scheduled contact messages.** Scheduled AI contact tasks now pass
  `auto_workspace=False` so they never spawn empty `2026-12-12_scheduled_ai_message_to_*` folders in the `PROJECTS` list.
- **Contact chat search active indicator.** Fixed `.cd-find` button highlight when the contact search bar is open.

## 1.3.16

- **Recipient-language-first cadence & stop footers.** Fixed false-positive Turkish detection on English messages
  (e.g. containing `"her"`) and hardcoded `"tr"` fallbacks on incoming contacts. Automated schedule footers and stop
  confirmations now follow the **recipient's own chat language** first, falling back to the sent message's language and
  then the user's active UI language (synced via `/api/system/ui-lang`).
- **In-chat search button now toggles open/close.** Clicking the search button a second time in main chat, contact chat,
  or imported agent chat now closes the search bar and clears highlights (with an active indicator while open).

## 1.3.15

- **Structured formats & language matching for AI timed messages.** AI contact messages now enforce the exact language of
  the instruction and format cleanly for messengers — with **Auto (AI chooses)** as the default plus 6 fast presets
  (**News / Briefing**, **Weather**, **Finance / Market**, **Reminder**, **Summary / Digest**, **Casual / Chat**) in both
  Quick Actions and Edit Timed Message.
- **Schedule cadence & recipient self-stop.** Repeating contact messages can show their schedule cadence and let recipients
  stop them directly (ON by default for AI mode, toggleable anytime):
  - **Signal & WhatsApp:** instant stop via reply (`DURDUR`, `STOP`, `İPTAL` or natural phrases like *"sus artık"*,
    *"konuşmayı kes"*, *"stop messaging me"*) or a 1-tap `🛑` emoji reaction on the message.
  - **Telegram Bot:** real 1-tap clickable **⏹ Stop / Durdur** inline button plus reply keywords.
  - Multi-recipient schedules remove only the person who opted out without stopping the schedule for everyone else.
- **AI timed messages now listen to the recipient.** Every AI scheduled run reads the contact's recent replies so the
  Assistant can respond naturally to questions/preferences — and if the recipient asks to stop even in conversational
  phrasing, the AI sends a brief polite goodbye and pauses the schedule automatically.
- **Search bar & icon polish.** Moved the sidebar *Search chats & projects* bar above `+ New Chat`, and unified every
  in-chat search button and search-bar icon (main chat, contact chat, imported agent chat) to the same monochrome line-art
  SVG icon.

## 1.3.14

- **AI-generated dynamic timed messages to contacts.** Timed contact messages now support **two modes**:
  - **Fixed text** (`mode="static"`, `≥15s`): fast model-free timer sending exact text verbatim.
  - **AI generates each time** (`mode="ai"`, `≥15s`): runs the local Assistant (with `web_search` and tools, enforced by
    the Contacts Wall) on every tick and delivers the freshly generated reply directly to the contact without repeating
    earlier messages. Available both by asking the Assistant directly and from **Actions → Timed message** / **Edit**.
- **Sidebar quick-access `ACTIONS` section.** Placed right below *Contacts & Inbox* on the main page so every active or
  paused action/timer can be seen, paused/resumed, edited, or deleted in one click.
- **Signal delivery/read receipts & live typing indicator.** Outbound Signal messages now show live `✓` (sent), `✓✓`
  (delivered), and blue `✓✓` (read) status ticks, and incoming Signal typing events show a live *"typing…"* indicator in
  the contact header, message stream, and contacts list.
- **In-chat search (`🔍` / `Ctrl+F`) and Jump-to-Top (`↑`) / Jump-to-Bottom (`↓`)** across all chat types: project
  chats, standalone chats, contact chats, and imported agent chats.
- **UI polish & TTS resilience.** Fixed anchored edit modals clipping off the right screen edge, reorganized **Settings →
  General** into a clean balanced 2-column layout without stretched card gaps, and added automatic fallback to an
  installed local TTS engine (such as Piper) when Chatterbox/PyTorch is not installed.

## 1.3.13

- **Quick Actions (`⋯`) right on main-page sidebar contacts.** Every contact in the sidebar now shows a `⋯` menu
  button (plus right-click menu) to open **Actions**, **Timed message**, or **Send message** directly from the main
  page without navigating away.
- **View, edit, pause and delete timed messages directly on each contact.** Contacts with scheduled messages display an
  `⏰` badge in the sidebar and Contacts list, a live **Timed messages** panel directly inside the contact screen, and
  an existing-schedules section inside **Actions → Timed message** — with one-click **Pause / Resume**, inline **Edit**
  (text & schedule including `Every…`), and **Delete**, synced live via WebSocket.
- **Complete 10-language UI translations.** Filled all 731 UI strings across all 10 supported languages (`en`, `tr`,
  `de`, `es`, `fr`, `it`, `pt`, `ru`, `ja`, `zh`), wired `data-i18n` across modals, drawers, sidebar sections, context
  menus and Settings cards, and localized Voice Profiles labels, Channel statuses, VRAM status and WhatsApp bridge
  messages. Also cleaned example voice filenames from `voice/tts.py` comments (no user audio files are ever bundled).

## 1.3.12

- **Claude Code Desktop pinned chats in the sidebar.** Imported Claude Code sessions now read starred/pinned flags
  (read-only) from Claude Desktop's local session metadata and display a collapsible **Pinned** group at the top of
  Claude Code, pin badges inside folders and Timeline view, and full support for the sidebar **Pinned** filter.
- **Timed & repeating contact messages via Assistant or Contact Actions.** Added `schedule_contact_message` (guarded by
  the Contacts Wall — local models only — and requiring explicit user approval before activating) and fixed local tool
  routing so asking the Assistant for repeating contact messages (e.g. *every 30s*, *every 5m*, daily, or one-time) works
  directly instead of refusing. The scheduler now supports second-level intervals (`every 15s+`) for model-free timed
  contact messages with instant wake-up, and the Contact Actions **Timed message** tab includes an **Every…** interval
  option (`seconds` / `minutes` / `hours`).

## 1.3.11

- **Fix Other Agents section missing after startup.** The new sidebar filter bar initialized the agent-chats cache
  object before the initial fetch ran, which caused the sidebar to skip loading *Other agents* (Claude Code, Codex,
  Antigravity, OpenCode) on boot.

## 1.3.10

- **Advanced sidebar filters & timeline view.** Click the filter button inside the sidebar search bar to narrow projects,
  chats and imported agents by **date** (Today, 7 days, 30 days, 30d+, or a custom From/To date range), **source** (Blob,
  Claude Code, Codex, Antigravity, OpenCode — multi-select), **status** (Pinned, Unread / Active, Archived, Folder
  exists), **sort order** (Newest, Oldest, A–Z, Most chats), and **view mode** (By folder or a single chronological
  **Timeline** across all folders). Active filters appear as removable chips under the search bar with a live result
  count and one-click Reset.

## 1.3.9

- **Search projects, chats and other agents from the sidebar.** A search box under *New Chat* (`⌘K` / `Ctrl+K`, `Esc` to
  clear) filters pinned chats, projects and their chats, standalone chats, archived items and imported chats from Claude
  Code, Codex, Antigravity and OpenCode together — accent-insensitive, multi-word, auto-expanding matching folders and
  highlighting matches (without the 6-chat fold limit while searching).
- **All Claude Code chats appear in their real order.** Claude Code chats whose first message starts with a large pasted
  screenshot (>512 KiB) are no longer dropped when reading their folder and title. Sorting now uses the timestamp of the
  last actual message rather than the file's modification time, so background metadata writes from Claude Code no longer
  push months-old chats ahead of recent ones.

## 1.3.8

- **Imported chats look like the agent's own app.** Replies are plain text, not boxes; only your messages sit in
  bubbles, and a long one folds to a few lines with *Show more*. Each run of tool steps is one quiet line, such as
  "Ran 16 commands and messaged an agent", that opens into every step: its command, file or search, and the start
  of what came back (click a step to see it). A date line shows where the day changes, your messages show their
  time, and the header says when the chat was last used.
- **Pictures in imported chats.** Screenshots you pasted into Claude Code show in your message, and pictures a tool
  took (a browser screenshot, say) show next to its step; click one to see it large. Codex chats show theirs while
  the file still exists. Pictures are read from the agent's own files, only for chats you imported.
- Codex and OpenCode steps carry the same details and times; Antigravity keeps no steps or times to show.

## 1.3.7

- **Local models, Stop and Quit are one group, each explained.** The three controls sit together in the GPU card
  at the top of the sidebar, and pointing at one says what it does at once. *GPU ON* is now a **Local models**
  switch: off takes every local model out of GPU memory (VRAM) and frees the GPU, while online models keep working;
  the GPU line then reads *Local models off*. **Stop** stops everything running right now and frees GPU memory;
  the app stays open. **Quit** (was *Shut down*) closes Blob Assistant and what it started. In a narrow sidebar
  the group takes two rows, so no label is cut.
- **Settings is one icon at the bottom left.**
- **A new version shows up while the app is open.** The app looks every 3 hours (was once a day); when a new
  version is out a green **Update** button appears at the bottom of the sidebar and a notice says so once. The
  button opens what is new, with *Update now* and *Later*.

## 1.3.6

- **Codex, Antigravity and OpenCode chats join Claude Code.** The sidebar's *Other agents* section has one *Import*
  button that brings in the chats of every agent found on this computer; each agent is its own category (agent →
  folder → chat), apart from your own projects. ⟳ imports them all again, ✕ in the header closes them all, and
  each agent has its own ✕. Opening a chat shows the conversation, read only; *Continue in terminal* runs
  `codex resume`, `agy --conversation` or `opencode -s` in the chat's folder. The agents' own files and databases
  are only read (databases are opened read-only), never changed. Codex's file lists around your message become
  one 📎 line, and the same "not your words" rule as for Claude Code applies.

## 1.3.5

- **Claude Code chats show only your own messages as yours.** When Claude Code runs out of room it summarises the
  chat and stores that summary as if you had written it; these now appear as a small *summarised here · show* note
  you can open. Background-task notices, messages from other sessions, app events, command output and
  interruption notices are no longer shown as your messages; slash commands you typed appear as `/name args` and
  `!` shell commands as `! command`. Chats are titled from your first real message.

## 1.3.4

- **Your Claude Code chats, in their own section.** If Claude Code is on this computer, a *Claude Code* section
  appears in the sidebar with one *Import* button: it brings in all your Claude Code chats, grouped by the folder
  they ran in (chats in a worktree count as their project's), newest first, with the names Claude Code gave them.
  Your own projects and chats are not touched. Clicking a chat shows the conversation, read only; *Continue in
  terminal* opens it in Claude Code (`claude --resume`), or *Copy command* gives you the line to run. ⟳ imports
  again (new chats come in only then) and ✕ closes them all; nothing is deleted. Claude Code's files are only read,
  never changed. Other agents (Codex, Antigravity, OpenCode) will join the same way.
- **Popups stay in place.** Confirmations and small windows open centred on the button you pressed (a menu's
  *Delete* too), over the app as it is, instead of a dark, blurred cover over the whole program (which looked as if
  it had closed or broken).
  Windows that open by themselves sit in the middle with only a light shade. A click beside a popup closes it like
  Cancel; an agent's approval request, a password or a PIN still wait for your answer. The lock screen keeps its
  full cover.
- **Platform logos done right.** Contact rows show the bare Signal, WhatsApp and Telegram logo shapes in grey right
  after the name (short even for someone on all three), instead of coloured circles that looked like "online".
- **A calmer sidebar.** The open project no longer gets a frame; the open chat has a soft highlight that fades out
  from left to right (the open contact too).
- The default confirmation title is translated, and log lines no longer repeat their level and name.

## 1.3.3

- **Contacts wall: online models never reach your contacts.** Your contacts, their messages and photos are only
  given to models that run on this computer. This is enforced in code, not by a setting a model could change:
  - The Assistant (the persona that can see contacts) always runs on a local model. Choosing an online model for it,
    or giving an online persona the contacts tools, is refused; contact replies and contact tasks use a local model.
  - Contact tools refuse to run in a turn whose model is not local, and a turn that can see contacts cannot hand work
    to another model or agent (advisor, sub-agents, agent messages).
  - Agent tools cannot read Blob Assistant's database, keys, logs, contact pictures or the Signal, WhatsApp and
    Telegram data folders, and cannot change Blob Assistant's own program files.
  - Commands an agent runs get their own process space inside the sandbox, without secret environment variables;
    Blob Assistant's folders are hidden from them. Signal now talks to Blob Assistant over a private socket instead
    of a network port, and Blob Assistant's own address refuses requests that come from an agent's command or from
    its own tools (the agent's browser cannot open it either).
  - While you have contacts, online models do not get desktop control, GUI automation, local-app or Blender code
    tools, since they could see contacts on the screen. You can allow this in *Settings → General → Safety*.
  - Limits: on Linux without `passt`, sandboxed commands of online models still share this computer's network (Signal
    and Blob Assistant's address are protected as above); there is no command sandbox on Windows, so online models
    run no commands there while you have contacts; agents outside Blob Assistant (Claude Code, Codex …) have their
    own shell and are not covered.
- **The app no longer freezes for seconds.** On a slow or busy disk every save waited for the disk to confirm, and a
  log line could hold the whole app; sending a message, opening a new chat or switching people could take 10+
  seconds. Saves and log lines no longer wait for the disk, and the contacts screen asks Signal only for the profile
  photos that are on screen, two at a time, so photos never hold up your messages. A text you send to a person
  shows in the chat at once as "sending…" and you can write the next one while Signal confirms it.
- **New chat opens at once,** from any screen: the top *+ New chat* opens a chat without a project, a project's +
  opens one in that project.
- **Add people to a group.** A group now has *+ Add members*: tick people in a searchable list. A new empty group
  opens this list by itself. The group's delete button is a plain ✕.
- **Clearer contact rows.** The app a person is on is shown as a small text tag ("Signal", "WhatsApp") instead of a
  coloured dot that looked like "online"; it is left out when the list is already filtered to one app.
- **Safety settings fixed.** The checkboxes in *Settings → General → Safety* took the full width and pushed their
  labels out of the card.

## 1.3.2

- **Signal contacts import reliably.** Large contact lists no longer fail silently (a 64 KiB line limit cut
  signal-cli's answer off). After linking, Blob Assistant asks your phone to send the contact list and keeps
  importing for a few minutes as it arrives, and tells you when people were added. Connecting twice at once no
  longer starts a second Signal connection, the QR code disappears while connecting, and if Signal refuses the
  link (403) you are told to link again with a new QR code.
- **A messenger-style contacts screen.** People you talked to most recently come first, with their profile photo
  (or coloured initials), the last message and its time; phone numbers are not shown. The sidebar has a Signal,
  WhatsApp and Telegram section with the last three people each, and *All contacts* opens the full list. Each
  person shows which of the three apps they are on.
- **Delete people.** ⋯ → *Delete* (or right-click) removes a person and their messages and AI notes from Blob
  Assistant; nothing changes on your phone, and a later import does not bring them back.
- **Pictures and files in contact chats.** Received pictures show in the chat (click to open), voice messages
  play, other files can be opened. The + button next to the message box sends a picture or file.
- **Off, Draft and Auto explained.** The reply mode is a clear three-way switch with a short explanation and a
  "1 hour Auto" button that goes back to Off by itself.
- **AI notes are honest about where they come from.** The notes about a person are written by your local
  background model only after about 10 messages, in your language, leave out what they cannot tell, and stay
  folded away until you open them. You can clear them.
- **Quick actions for a person.** Click a person's name (or ⋯ → *Actions*) to give your local Assistant a task about
  them (summarise our chat, draft a message, what did I promise …), send a message now, schedule a **timed
  message**, put them in groups, or change their reply mode. A task about contacts is only handed to a local model.
- **Timed messages.** Send a text once, every day, on weekdays or every week at a time you choose ("Kaya, every
  day at 10:00"). It goes out word for word, with no AI in between, and appears in *Settings → Scheduled*, where
  you can pause or delete it. Its recipients cannot be changed by anything else later.
- **People groups and bulk actions.** Make groups (Family, Work …) and select several people with ☑. A group or a
  selection can be messaged (each person separately, never a group chat, after you confirm), given to the
  Assistant as a task, switched to Off/Draft/Auto, or deleted at once. Groups are stored encrypted.

## 1.3.1

- **Connect Signal without editing files.** *Contacts → Connect Signal* (also in *Settings → Messaging*) finds a
  Signal account already on this computer, or links Blob Assistant to your phone with a QR code (Signal →
  Settings → Linked devices → +), like Signal Desktop. If Signal has removed an old link, it says so and offers the
  QR code.
- **Your Signal contacts come over by themselves.** After connecting, every named contact is added (blocked and
  unnamed ones are skipped; two different people with the same name stay separate). They all start on *Off*, so
  nobody gets an automatic reply until you choose. *Import contacts* refreshes the list later.
- **Messages that cannot be sent say why.** If Signal is not connected, or Signal refuses a message, you see the
  reason, and the text stays in the box instead of disappearing. Enter sends; Shift+Enter starts a new line. The
  inbox shows whether each channel is connected.
- **Contacts search.** The inbox list has a search box (name or number); the sidebar shows only the contacts you
  talk to (at most 8) and an "All contacts" link.
- **Clearer sidebar and header.** New Chat and New Project are the same kind of button; the open project and chat
  stand out more; the + next to a project is bigger and always visible. Voice and Memory are two round icons next
  to the chat title, apart from the buttons that open side panels (Side chat now sits with those). In narrow windows
  the panel buttons show only their icons.

## 1.3.0

- **Undo for the Agent's file changes.** Before each Agent turn the project folder is snapshotted (a hidden git
  copy outside the project; your own git repository is never touched). *⋯ → Checkpoints* lists each turn with the
  files it changed and puts the folder back as it was; `/undo` reverts the last turn. Restoring first saves the
  current state, so an undo can itself be undone. Big folders like `node_modules`, `.venv` and build output are
  skipped; checkpoints are forgotten after 30 days.
- **Sandbox for commands.** The Agent's terminal commands run in an OS sandbox (bubblewrap on Linux, Seatbelt on
  macOS): they can write only to the project folder and temp/cache folders, so a wrong command cannot touch the
  rest of your files. Running a command outside the sandbox always asks you first. *Settings → General → Safety*
  turns it off, or blocks the network inside it.
- **Outside-content rule.** Web pages, search results, other people's messages and MCP results are marked as
  outside content. Once a task has read some, anything that would send data out (messages to contacts, `git push`,
  uploads with curl, ssh/scp, creating GitHub issues, URLs carrying data) asks you first, so a hidden instruction
  on a web page cannot quietly leak your files. This also holds for sub-agents and messages between agents.
- **Skills (SKILL.md).** Blob Assistant reads Agent Skills, the open format Claude Code, Codex, OpenCode and others
  use: folders with a `SKILL.md` in `~/.my_assistant/skills`, `~/.agents/skills` or a project's
  `.agents/skills`/`.claude/skills`. The Agent sees each skill's name and description, loads the full instructions
  when a task matches, and you can run one with `/skill-name` (they appear in the `/` menu). The Agent can save a
  procedure that worked as a new skill, always after asking. *Settings → Add-ons → Skills* lists them.
- **MCP server.** Other agents (Claude Code, Codex, OpenCode, pi, Hermes …) can use Blob Assistant's desktop, window,
  screenshot, Blender, image-generation and browser tools over the Model Context Protocol (`/mcp` on the app, or
  `scripts/blob_mcp.py` for agents that start a local command). Off until you turn it on in *Settings → Add-ons →
  MCP server*, which shows a ready-made command or config for each agent. It needs a private token, never offers
  files, shell or messaging, and actions that need approval wait for you in Blob Assistant.
- **Scheduled tasks.** A prompt can run by itself at set times (every day at 9, weekdays, every 2 hours, once on a
  date, or any cron schedule), each in its own chat "⏰ name", with the Agent or the Assistant. The result can also
  be sent to you on Telegram, Signal or WhatsApp. Set them up in *Settings → Scheduled* or just ask the Agent
  ("every weekday at 9, summarize the news"); creating one always asks you first. Nothing is approved on your
  behalf while a task runs.

## 1.2.0

- **Use your ChatGPT plan — no API key.** Settings → Providers & Keys → *Continue with ChatGPT* (Go, Plus, Pro or
  Business). This is OpenAI's official "Sign in with ChatGPT" flow for open-source apps: Blob Assistant registers
  under its own name, your sign-in stays encrypted on this computer, tokens renew by themselves and *Sign out*
  revokes them at OpenAI. Chats then run on `api.openai.com` with your plan's usage (a *Manage usage* link opens
  ChatGPT's usage settings; limit errors say so instead of retrying). Signing in from a phone or another computer:
  paste the address the browser ends on.
- **Kimi Code** provider: use a Kimi Code membership with the plan's API key (Kimi's official way for other tools).
- **How do I get a key?** — step-by-step guides on the Claude, Gemini, OpenAI and Kimi Code cards.
- Settings explains which subscriptions cannot be used and why (Claude Pro/Max, GitHub Copilot, Google AI Ultra,
  SuperGrok, Muse Code): Blob Assistant never borrows another program's sign-in.
- Requests to model APIs identify themselves as Blob Assistant.

## 1.1.5

- Browser panel: the graphics button now shows the real mode before the browser opens (it showed "CPU" while the
  GPU was on, so clicking it turned the GPU off).

## 1.1.4

- Built-in browser is much faster: it now renders with the GPU by default (a WebGL page went from ~10 CPU cores
  to ~0.3; about 100 MB of video memory). `capabilities.browser_gpu: false` keeps the old CPU-only mode.
- The live browser view behaves like a real browser: hover, drag (sliders, selections), double-click, right-click,
  smooth trackpad/mouse-wheel scrolling, keyboard shortcuts (Ctrl+A, Ctrl+Z, Shift+arrows …), paste, and finger
  scrolling on phones. Clicks no longer wait for a screenshot, and your input never waits for the agent's work.
- The browser identifies itself as a normal, current desktop Chrome (some sites blocked "HeadlessChrome").

## 1.1.3

- Files the agent produces in a turn (renders, generated images, videos, 3D exports, PDFs …) are shown under the
  reply as "Outputs" and appear in the Media panel under Output — also when they were saved outside the project.
- Side chat: attach images and files (📎 button, paste, or drag and drop).
- Side chat: drag its left edge to make it wider or narrower (double-click resets); the width is remembered.

## 1.1.2

- Update and Restart no longer leave the window on "Blob Assistant is closed": the window shows "Restarting…",
  waits for the new version and reloads by itself. A window that reconnects after any restart also reloads, so it
  always runs the current interface.

## 1.1.1

- Claude 5.x (Opus/Sonnet/Haiku 5.5, Fable): fixed "Invalid signature in thinking block — bound to a different
  conversation" errors in long agent turns. When the request changes mid-turn (new tools loaded, old tool output
  trimmed), earlier thinking is now dropped by the API instead of failing the request (thinking binding controls);
  if a request is still rejected, it is resent once without the old thinking blocks.

## 1.1.0

- Much smaller install: about 30 MB of Python packages and nothing else — no models, no browser download, no voice
  engines. Browser tools, spoken replies (Piper) and voice input (faster-whisper) are now add-ons you can install
  from **Settings → Add-ons & Models**; things you installed yourself are detected.
- Local models: the installed Ollama models are detected and the best one that fits your GPU and supports tool
  calling is chosen automatically (also when Ollama starts after Blob Assistant). Settings lists your models with
  their capabilities, lets you pick the default, and offers models that fit your GPU to download.
- Models without native tool calling (e.g. Gemma 3): their text tool calls are recognised in every common format, so
  raw `tool_call` text no longer shows up in the chat; they are not asked to use tools for simple greetings.
- A clear message instead of an error when no model is available yet.

## 1.0.1

- Windows: the app no longer stops at start-up on systems with a non-UTF-8 code page; commands run without
  flashing console windows; the agent uses Microsoft Edge or Chrome (no extra Chromium download); the terminal
  panel uses PowerShell; the agent is told which operating system it runs on.
- Windows installer: green progress lines, visible package progress, finds Python reliably (ignores the
  Microsoft Store stub), and no longer pauses when you click into the window.
- Built-in voice: Piper (small, CPU only) is installed with the app. The voice for a language downloads the first
  time a reply is spoken (~60 MB). Larger engines (faster-whisper, Chatterbox, Fish, Qwen3-TTS) are detected
  automatically when you install them yourself — nothing heavy is installed by default.
- macOS: the agent uses an installed Chrome, Chromium or Edge.

## 1.0.0 — first public release

- New name and icon: **Blob Assistant** (by blobidea.com), version and About card in Settings, version line in the sidebar.
- One-command installers for Linux, macOS (`install.sh`) and Windows (`install.ps1`) with app menu / Dock / Start menu icons.
- In-app update: checks GitHub releases, updates files and packages, restarts by itself.
- Side chat: a read-only panel next to a chat that can see it and answer questions without disturbing it.
- Agent-to-agent messages between chats of the same project (`list_project_agents`, `send_agent_message`) with a hop limit.
- Agent harness for local and frontier models: model profiles, output budgets, streaming, prompt caching, reasoning
  round-trips (Anthropic, OpenAI Responses, Gemini), cross-turn transcripts, repeated-error advisor.
- Security: origin/host guard (CSRF, cross-site WebSocket, DNS rebinding), security headers, login rate limiting,
  no shell=True launches, hardened XML parsing, updated dependencies.
- Process lifecycle: everything the assistant starts is tracked and closed by *Shut down*; the agent's browser closes
  itself when idle; local models leave VRAM 5 minutes after the last request.
- Personas: Assistant and Agent built in; personal personas and prompt changes live in `~/.my_assistant/personas/`.
