<div align="center">

<img src="docs/brand/alet.svg" width="324" alt="alet" />

**Agent tool from Let**

Run a team of coding agents from one terminal. Pick models, split tasks, and follow the conversation.

![Linux](https://img.shields.io/badge/Linux-terminal-232323?style=flat-square&logo=linux&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.11%2B-353535?style=flat-square&logo=python&logoColor=white)
![UI](https://img.shields.io/badge/TUI-mouse_%2B_keyboard-494949?style=flat-square)

[Install](#install) · [Build a team](#build-a-team) · [Controls](#controls) · [Full guide](docs/guide.md)

![A demo conversation in alet: a user request, a plan, two agent reports and a final review](docs/terminal.png)

</div>

`alet` coordinates **Freehand, Codex, Claude Code, OpenCode and Antigravity**. Each CLI handles its own sign-in, model calls, tools and permissions. You can also use the DeepSeek API through Freehand or local Ollama models through OpenCode.

With one agent, your request goes straight to that agent. With a team, the lead can answer directly or divide the work into steps, run independent steps in parallel and review the result. To bypass delegation, address an agent by name: `@dev check the failing tests`.

## Install

You need **Linux, Bash** and either [uv](https://docs.astral.sh/uv/) or **Python 3.11+ with venv and pip**.

Clone this repository or extract **Code → Download ZIP**. From the directory containing `install.sh`, run:

```bash
bash install.sh
alet --demo
```

In the demo, type any request and press **Enter**. The simulation runs locally with sample agents and context readings. It needs no accounts, keys or other CLIs.

The installer creates `.venv` and a link in `~/.local/bin` without `sudo`. Keep the source directory in place. If your shell cannot find `alet`, add `export PATH="$HOME/.local/bin:$PATH"` to your shell configuration. Set `ALET_BIN_DIR` to choose another installation directory.

## Build a team

Install at least one [supported CLI](docs/guide.md#providers), then run `alet` in a project directory. Use `alet -c` instead to continue the most recently selected session.

1. Click **+ Agent** or type `/add`. Pick a CLI and model. If needed, use **Sign in** or `/login` to open the CLI's own login flow.
2. The first agent becomes the lead. Add more agents or click an agent to clone it, assign a role or change its model.
3. Describe an outcome. For example: “Add search to the dashboard. Split the API and UI work, then check both.”

To build a team with Freehand and three DeepSeek workers, enter these lines inside alet:

```text
/add freehand default
/add deepseek default
/clone deepseek 2
/role deepseek3 Test the API and cover edge cases
/save dev
```

Use `/load dev` to reuse this team in a fresh session without copying its history. Open **Sessions** to return to a previous conversation. Clones share their provider account and quota.

## Controls

| Action | Mouse | Keyboard |
|---|---|---|
| Manage the team | **+ Agent** or an agent's name | `/add`, `/model`, `/clone`, `/remove` |
| Find a command or model | Choose a menu item | `/`, type to filter, `↑↓`, `Tab`, `Enter`, `Esc` |
| Inspect a job | Click its number | `F3`, `/show 1`, `/log 1` |
| Change detail level | Click an activity or the footer mode | `F5` · Summary → Activity → Commands |
| Inspect context | Click an agent → Set context display limit | `F4`, `/context name auto` |
| Read history | Scroll over either panel | `PgUp/Dn`, `Ctrl+Home/End` |
| Select text in the terminal | Disable mouse capture | `F6` to toggle |
| Leave jobs running | Click **exit** | `Ctrl+D` or `/quit` |

The monochrome interface uses a consistent symbol for each agent in chat and in the team list. Look for **◆** next to your requests and **Plan**, **Report** or **Review** next to replies. Summary hides redundant start lines once results arrive.

The context meter compares the last known input size with the model's context window. `ctx` means current run, `last` means previous run, `≈` marks a prompt-only estimate, and `?` means the limit is unknown. [How context is measured →](docs/guide.md#context-meters)

> [!IMPORTANT]
> Agents can edit project files and send code to their providers. alet does not bypass CLI permissions. Path scheduling is not a sandbox. Save a clean checkpoint before starting. Local history and commands are stored unencrypted in `var/`. Never put credentials in the chat.

## Update or uninstall

For a Git checkout, run `git pull --ff-only` and then `bash install.sh`. To remove the command, run `bash install.sh --uninstall`. This keeps the checkout, environment and sessions. Back up `var/` before deleting the directory.

## Development

```bash
.venv/bin/python -m unittest discover -s tests -v
```

[User guide](docs/guide.md) · [CLI profiles](agents.toml) · [Installer](install.sh)
