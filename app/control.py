import os
import shutil
import time

from .profiles import catalog, login
from .store import CONFIG, PHASES, STATES, clip

COMMANDS = {
    "add": "Add an agent",
    "clone": "Clone an agent",
    "model": "Change model",
    "context": "Set context display limit",
    "login": "Sign in through the native CLI",
    "remove": "Remove an agent",
    "team": "Show team",
    "lead": "Choose team lead",
    "role": "Set agent role",
    "off": "Disable an agent",
    "on": "Enable an agent",
    "clear": "Remove all agents",
    "save": "Save team preset",
    "load": "Load team preset",
    "presets": "List saved teams",
    "sources": "Available providers",
    "models": "Browse models",
    "new": "Start a session",
    "sessions": "Session history",
    "switch": "Open a session",
    "jobs": "Show jobs",
    "show": "Inspect job steps",
    "log": "View a job or session log",
    "note": "Add a job note",
    "pause": "Pause the project queue",
    "resume": "Resume the queue",
    "cancel": "Cancel a job",
    "retry": "Retry failed steps",
    "accept": "Accept existing files",
    "config": "Show local paths",
    "help": "Help",
    "quit": "Disconnect",
}
HELP = """alet   /   Agent tool from Let
  /add                    Choose a CLI and model. The first agent leads the team.
  /login                  Sign in through the native CLI
  /add freehand default   Add Freehand with its default model
  /add opencode ID dev    Specify a source, model ID and custom name
  /clone deepseek 2       Make two copies with the same model and role
  /model [agent]          Select a model, or use default to reset it
  /context agent N        Set the display limit in tokens, or use auto
  /role agent text        Describe the role for the planner
  /remove name   /clear   Remove one or all agents without deleting messages
  /save web   /load web   Save or replace the team; /presets lists saved teams
  /new [name]  /sessions  Start or open a session; alet -c resumes the last one
  F5                      Summary → Activity → Commands
JOBS
  text                    Ask the lead to delegate and review the work
  @agent text             Assign directly without planning
  /jobs                   List jobs
  /show N                 Inspect job stages, agents and status
  /log [N]                Open a specific job or the session feed
  /note N text            Leave a note for future steps and alet inbox
  /cancel N               Stop without reverting file changes
  /retry N [name]         Retry failed steps, optionally with a different agent
  /accept N name          Accept the files of a failed step without rerunning it
  /pause   /resume        Pause or resume new steps across this project
TEAM
  /team                   Show status, context and roles
  /on name   /off name    Enable or disable an agent
  /lead name              Choose the lead for new jobs
  /config                 Show paths to project, configuration and data
SHORTCUTS
  F1 Help   F2 Chat   F3 Jobs   F4 Team   F6 Toggle mouse
  Ctrl+V or F7 Paste image   F8 Remove last image
  Drag to select text and release to copy it to the clipboard
  Wheel or PgUp/Dn to scroll   Ctrl+↑↓ by line   Ctrl+Home/End first/latest
  ↑ ↓ Input history   Esc Close   Ctrl+C Clear   Ctrl+D or /quit Disconnect"""


def stamp(when):
    return time.strftime("%H:%M:%S", time.localtime(when))


def team_lines(board):
    agents = board.agents
    if not agents:
        yield "No agents yet · /add to connect one"
    for name, status in board.roster().items():
        spec = agents[name]
        role = f"{spec['source']} · {spec['model'] or 'default'} · {spec['role']}"
        yield f"{'◆' if name == board.lead else '·'} {name:<13} {status:<9} {role}"


def job_lines(board, job=None):
    jobs = [board.job(job)] if job else board.rows("SELECT * FROM my_jobs ORDER BY id DESC LIMIT 50")
    if not jobs:
        yield "No jobs yet."
    for j in jobs:
        title = j["title"] if job else clip(j["title"], 78)
        yield f"#{j['id']}  {STATES[j['state']]}  ·  {title}"
        if job or j["state"] in ("running", "queued", "stopping"):
            for s in board.rows("SELECT * FROM steps WHERE job=? ORDER BY stage,id", j["id"]):
                yield f"   {s['stage']} · {s['agent']}  {PHASES[s['phase']]}  {STATES[s['state']]}  {s['task'] if job else clip(s['task'], 48)}"
                if job and s["phase"] == "work":
                    yield "       paths: " + s["files"]


def number(arg):
    arg = arg.removeprefix("#")
    if not arg.isdecimal() or not 0 < int(arg) < 2**63:
        raise ValueError("Enter a job number, for example 1")
    return int(arg)


def command(board, cmd, arg="", *, images=()):
    arg = arg.strip()
    name = arg.lstrip("@")
    if cmd == "send":
        if arg.startswith("@"):
            parts = arg.split(maxsplit=1)
            if len(parts) != 2 and not images:
                raise ValueError("Usage: @name task")
            job = board.submit(parts[1] if len(parts) == 2 else "", parts[0][1:], images)
        else:
            job = board.submit(arg, images=images)
        return f"#{job} queued" + (" · paused · /resume to start" if board.paused else "")
    if cmd in ("cancel", "retry", "accept", "note"):
        n, _, text = arg.partition(" ")
        board.change(
            cmd,
            number(n),
            text.strip().removeprefix("@") if cmd in ("retry", "accept") else text.strip(),
        )
        return "Note saved · active agents must check their inbox to see it" if cmd == "note" else "Done"
    if cmd in (
        "context",
        "on",
        "off",
        "lead",
        "role",
        "remove",
        "clear",
        "save",
        "load",
        "add",
        "model",
        "clone",
    ):
        return board.edit_team(cmd, arg)
    if cmd == "sources":
        return "\n".join(
            f"{k:<15} {v.get('title', k)} · {'installed' if shutil.which(v['cmd'][0]) else 'missing CLI'}"
            for k, v in board.cfg["agents"].items()
        )
    if cmd == "login":
        return login(board, name)
    if cmd == "models":
        source = board.members.get(name, {}).get("source", name)
        if source not in board.cfg["agents"]:
            raise ValueError("Choose a provider · /sources")
        return (
            "\n".join(catalog(source, board.cfg["agents"][source], board.project))
            or "No catalog available · type a model ID manually"
        )
    if cmd == "new":
        board.start(arg)
        return f"New session #{board.sid}"
    if cmd == "switch":
        board.switch(number(arg))
        return f"Session #{board.sid}"
    if cmd == "sessions":
        return "\n".join(
            f"{'◆' if board.sid == r['id'] else '·'} {r['id']}  {r['title']}  {r['lead']}"
            for r in board.rows("SELECT * FROM sessions ORDER BY id DESC")
        )
    if cmd == "presets":
        return (
            "\n".join(
                f"{r['name']}  ·  {r['lead']}" for r in board.rows("SELECT * FROM presets ORDER BY name")
            )
            or "No saved teams · /save name"
        )
    if cmd in ("pause", "resume"):
        with board.tx():
            board.set("paused", "1" if cmd == "pause" else "0")
            msg = "Queue paused · active steps will finish" if cmd == "pause" else "Queue resumed"
            board.emit(None, "alet", msg)
        if cmd == "resume":
            board.wake()
        return msg
    if cmd == "team":
        return "\n".join(team_lines(board))
    if cmd == "jobs":
        return "\n".join(job_lines(board))
    if cmd == "show":
        return "\n".join(job_lines(board, number(arg)))
    if cmd == "log":
        events = board.events(number(arg) if arg else None, 1000)
        return (
            "\n".join(f"{stamp(e['ts'])}  #{e['job'] or '-'}  {e['who']}  {e['body']}" for e in events)
            or "No messages yet"
        )
    if cmd == "config":
        return f"Project: {board.project}\nProfiles: {CONFIG}\nData: {board.dir}"
    if cmd in ("say", "inbox"):
        job = number(os.environ.get("ALET_JOB", ""))
        who = os.environ.get("ALET_AGENT")
        if not board.one("SELECT 1 FROM steps WHERE job=? AND agent=? AND state='running'", job, who):
            raise ValueError("Only agents with a running step can use this command")
        if cmd == "say":
            if not arg:
                raise ValueError("Message text required")
            board.emit(job, who, arg[:4000], "chat")
            return "Message sent"
        return (
            "\n".join(
                f"{e['who']}: {e['body']}"
                for e in board.events(job, 500)
                if e["kind"] in ("chat", "note", "result")
            )
            or "No messages"
        )
    if cmd == "help":
        return HELP
    raise ValueError("Unknown command. See /help")
