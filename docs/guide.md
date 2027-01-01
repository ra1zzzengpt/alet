# alet user guide

[← Installation and quick start](../README.md)

## Starting a session

```bash
cd ~/my-project
alet                    # empty team and new chat
alet -c                 # continue the last selected session
alet -s 1               # select session 1
alet -C ~/my-project -c # choose a directory explicitly
alet --demo             # offline simulation with a fixed team
```

By default, the project is the current directory. From your home or installation directory, alet uses the `project` setting (default `.`). Each directory has a separate queue. Avoid running overlapping projects that edit the same files.

Type `/` to browse commands or `@` to address an agent. Type to filter, `↑↓` to navigate, `Tab` to complete, `Enter` to select, and `Esc` to dismiss. Mouse users can click menu entries or **×**.

## Providers

Already signed in? Go straight to `/add`. Otherwise use `/login`, choose a provider and confirm the native sign-in command. Enter credentials only in the CLI's own prompt, never in the alet chat or profile file.

| Source | Native sign-in | Model picker |
|---|---|---|
| `freehand` | `freehand login chatgpt` | `freehand models` for the configured provider |
| `codex` | `codex login` | Visible IDs in the local `models_cache.json`, or a custom ID |
| `agy` | `agy login` | `agy models`, using the Antigravity account |
| `claude` | `claude auth login` | `sonnet`, `opus`, `haiku` or a Claude Code model ID |
| `opencode` | `opencode auth login` | `opencode models`, IDs in `provider/model` format |
| `deepseek` | Same as OpenCode | Defaults to `opencode/deepseek-v4.1-flash-free`; filters the OpenCode list for DeepSeek |
| `deepseek-api` | `freehand login deepseek` or `DEEPSEEK_API_KEY` | Freehand using DeepSeek's OpenAI-compatible API; preset or custom model ID |
| `ollama` | None | `ollama/…` entries in OpenCode; requires a running Ollama service and OpenCode configuration |

Adding a profile does not submit a task. A model listing may contact the provider. **Ready** means alet found an enabled CLI, not that sign-in, quota or write access have been verified. Clones run in separate processes but share the same CLI configuration, account and quota. Signing in may change the account used by the CLI outside alet. Removing an agent does not sign you out.

The model picker accepts partial searches and manual IDs. `default` uses the profile's model, falling back to the CLI's own default. `/models` lets you browse a catalog and prepare an `/add` command. `/model` updates an existing member without changing global CLI settings.

## Reading the chat

Your requests start with **◆**. In Kitty, a monochrome logo next to each name identifies the agent’s profile. Other terminals show compact badges such as **FH** or **DS**. Clones and custom names keep the profile’s avatar. Custom profiles without a logo use a symbol such as **●** or **▲**. Names and `@mentions` use the same shade of gray. A vertical rule connects the header to its message. Inverted labels flag errors without relying on color.

- **Summary** shows requests, active steps, reports, replies, notes, errors and completion messages. When a step finishes, its result replaces the start line in this view.
- **Activity** also shows starts, public progress text and tool descriptions when the CLI provides them.
- **Commands** adds command lines reported by tools. Private reasoning and raw tool outputs are not displayed.

Click an activity or the current mode in the footer, or press `F5`, to switch views. Click the speaker header of a message to open its job menu. Use `/log N` to focus on one job and `/log` for the full conversation. Scroll up to pause following new messages. `Ctrl+End` returns to the latest message.

Drag over text in the chat, sidebar or input and release the left mouse button to copy it. alet uses `wl-copy` on Wayland or `xclip`/`xsel` on X11. Otherwise it asks the terminal to copy via OSC 52. If your terminal blocks clipboard writes, press `F6` to use native terminal selection and `F6` again to restore clicks.

Copy an image or screenshot and press `Ctrl+V` (or `F7` if your terminal intercepts it) in the task input. This requires `wl-paste` from `wl-clipboard` on Wayland or `xclip` on X11. Attach up to 8 images per task (PNG, JPEG, WebP or GIF, 20 MB each). `F8` removes the last one and `Ctrl+C` clears the draft. Press `Enter` to send with a prompt or without text to request a description.

Sent images stay in the project's private data directory under `var/` for retries. Each agent working on the job can receive them. Codex and OpenCode get native file attachments; other agents get local file paths and need permission to read them. Use a model that supports images.

The team sidebar scrolls independently. In terminals narrower than 96 columns, open **Team** (`F4`) for agent details. `F1` opens help, `F2` opens chat, `F3` shows jobs. `Ctrl+C` clears the input, not the running job. `Ctrl+D` or `/quit` disconnects the UI without stopping the project queue.

## Context meters

| Indicator | Meaning |
|---|---|
| `ctx` | Last input size reported for the current run. Updated on events, not continuously. |
| `last` | A previous run's reading. Each step starts a new process. |
| `≈` | Rough estimate of the initial prompt only: UTF-8 bytes divided by four. Excludes hidden instructions, tool results and protocol overhead. |
| `?` or `—` | Unknown limit or missing reading. No percentage is shown without a limit. |

Freehand uses the last request count from the launched session's metadata. OpenCode counts step input plus cache reads and writes. Claude reports message input and cache usage, sometimes providing the window only at the end. Antigravity reports input on steps with `usage`. Codex uses `last_token_usage` when available. A cumulative billing total is not a context reading.

The limit comes from CLI events, a local model catalog or `context_windows` in `agents.toml`. Use `/context name 128000` to override the **display** limit or `/context name auto` to reset it. Changing models clears the manual limit. This setting does not affect a model's actual window or pricing. Demo readings are simulated.

## Command reference

| Command | Action |
|---|---|
| `/add source [model or default] [name]` | Example: `/add freehand default architect`. Use `/add` for a guided picker. |
| `/clone name [N]` | Add N copies with the same model and role. Defaults to one. |
| `/team`, `/lead name`, `/role name description` | Inspect members, change the lead or specialize an agent. |
| `/off name`, `/on name`, `/remove name`, `/clear` | Disable, enable, remove one agent or clear the team without deleting messages. |
| `/save name`, `/load name`, `/presets` | Save, replace or list team presets for the project. |
| `/new [title]`, `/sessions`, `/switch N` | Start a session, browse history or open a session by number. |
| `/jobs`, `/show N`, `/log [N]` | List jobs, inspect stages or open a job or session feed. |
| `/note N text` | Add instructions to subsequent steps. Active agents only see notes if they check `alet inbox`. |
| `/pause`, `/resume` | Stop or resume launching steps for the **whole project**. Active steps keep running. |
| `/cancel N` | Stop local process groups. Does not revert files or guarantee cancellation of remote work. |
| `/retry N [agent]` | Repeat failed steps, optionally with a different agent. |
| `/accept N agent` | After manually checking the files, accept one failed work step and continue without rerunning it. |
| `/sources`, `/config`, `/help` | Show available profiles, file locations or help. |

Edit a team or change models while the session has no running or queued work. To prepare another team while a job runs, use `/new`. Names must start with a lowercase ASCII letter and may include lowercase letters, digits, `_` and `-`. Saving a preset replaces any preset of the same name. Sessions have separate teams, messages and prompt history. Job numbers and scheduling are shared across the project.

## Shell commands

```bash
alet sessions
alet -s 2 team
alet new analysis
alet add freehand default
alet models freehand
alet send '@freehand Review the documentation without making changes'
alet jobs
alet log 1
```

Without `-s`, shell commands use the project's last selected session. `-s` also changes that selection. Specify the number explicitly if you use several windows.

## Execution and storage

A background dispatcher runs one job at a time per project. By default, the lead can schedule up to eight work steps before final review. Up to five independent agents can run at once within a stage. Each step has a 1,800-second timeout. Adjust these settings in `agents.toml`. Steps with overlapping declared write paths or the same agent name run sequentially.

This scheduling does **not** isolate files. Work in trusted directories, keep a Git checkpoint and verify the reports. Tools run with their native permissions. Interactive approvals may be unavailable in background mode. Agents get new CLI processes, not control of existing interactive chats. Prompts include the current job, brief context from the last four completed jobs in the session, notes, reports and team messages. Agents can use `alet say` and `alet inbox`.

Each project has a database at `var/<id>/board.sqlite` and a `worker.log` file next to it. Closing the terminal leaves the dispatcher running; rebooting the machine does not automatically restart it. After an interruption, inspect running processes and files before using `/resume` or `/retry`. Uncertain writes are not replayed automatically.

Agents may share code and messages with their providers. Logs and history, including commands, are unencrypted regardless of the visible detail level. alet masks some common inline credentials but cannot guarantee redaction. Some CLIs expose prompts in process arguments or retain their own history. Keep credentials out of the conversation.

## Custom profiles

`agents.toml` is trusted configuration. Each `cmd` is an argument array, not a shell string. The task replaces `{prompt}` or goes to standard input when that placeholder is absent. Supported output formats: `text`, `freehand`, `agy`, `stream`, `opencode`, `codex`.

`agents.local.toml` in the installation directory is ignored by Git. It overrides complete top-level keys, so a line like `parallel = 3` changes concurrency. If overriding the `agents` table, include every profile you want to keep. Restart alet after editing configuration.
