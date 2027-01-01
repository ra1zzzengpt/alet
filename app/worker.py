"""One short-lived scheduler per project. SQLite is the control channel."""

import asyncio
import fcntl
import json
import os
import signal
import time

from .adapters import Output
from .context import Meter
from .plan import conflict, parse_plan, prompt
from .store import ROOT, clip, config


async def terminate(proc):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            break
        if sig == signal.SIGTERM:
            await asyncio.sleep(0.8)
    await proc.wait()


async def execute(board, step):
    who, num = step["agent"], step["job"]
    board.require(who)
    spec = board.agents[who]
    output = Output(
        spec.get("format", "text"),
        lambda msg: board.emit(num, who, msg, "tool"),
        lambda msg, detail, kind: board.emit(num, who, msg, kind, detail),
    )
    text = prompt(board, step)
    # Keep argv below Linux's single-argument limit even with large UTF-8 reports.
    if len(text.encode()) > 120000:
        text = text[:10000] + "\n…\n" + text[-19000:]
    images = [board.dir / "images" / name for name in json.loads(board.job(num)["images"])]
    args = spec["cmd"].copy()
    if images:
        for path in images:
            if not path.is_file():
                raise ValueError(f"Missing attached image: {path.name}")
        flag = {"codex": "--image", "opencode": "--file"}.get(spec.get("format"))
        if flag:
            args[2:2] = [arg for path in images for arg in (flag, str(path))]
        else:
            text += "\n\nOwner's attached images (open read-only):\n" + "\n".join(
                f'"{path}"' for path in images
            )
    output.meter = Meter(board, step, spec, text)
    cmd = [s.replace("{prompt}", text) for s in args]
    via_stdin = not any("{prompt}" in s for s in spec["cmd"])
    env = os.environ.copy()
    env.pop("FREEHAND_SESSION", None)
    env.update(
        ALET_PROJECT=str(board.project),
        ALET_JOB=str(num),
        ALET_AGENT=who,
        ALET_SESSION=str(board.sid),
        ALET_PHASE=step["phase"],
        ALET_DEMO=str(int(board.demo)),
        PATH=str(ROOT) + os.pathsep + env.get("PATH", ""),
        NO_COLOR="1",
    )
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=board.project,
        env=env,
        start_new_session=True,
        limit=8 * 1024 * 1024,
        stdin=asyncio.subprocess.PIPE if via_stdin else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    async def read(stream, stderr):
        async for line in stream:
            output.line(line.decode(errors="replace"), stderr)

    try:
        async with asyncio.timeout(board.cfg["timeout"]):
            if via_stdin:
                proc.stdin.write(text.encode())
                proc.stdin.close()
            await asyncio.gather(read(proc.stdout, False), read(proc.stderr, True), proc.wait())
    except BaseException:
        await terminate(proc)
        raise
    return output.result(proc.returncode)


def expand(board, step, result):
    team = {a for a, status in board.roster().items() if status == "ready"}
    plan = parse_plan(result, team, board.cfg["max_steps"], board.project)
    if isinstance(plan, str):
        return plan
    num = step["job"]
    for agent, stage, task, files in plan:
        board.add_step(num, agent, "work", stage, task, files)
    board.add_step(num, step["agent"], "review", plan[-1][1] + 1, "Integration and final checks")
    return "Plan:\n" + "\n".join(
        f"{stage} · @{agent}  {task}  [{', '.join(files) or 'read only'}]"
        for agent, stage, task, files in plan
    )


async def run_step(board, step):
    num, who = step["job"], step["agent"]
    state = "done"
    try:
        result = await execute(board, step)
    except asyncio.CancelledError:
        result, state = "Process stopped", "cancelled"
    except TimeoutError:
        result, state = f"Timed out after {board.cfg['timeout']}s", "failed"
    except Exception as exc:  # noqa: BLE001 - record adapter failures without dropping sibling tasks
        result, state = str(exc) or type(exc).__name__, "failed"
    with board.tx():
        if board.job(num)["state"] == "stopping":
            state = "cancelled"
        elif state == "done" and step["phase"] == "plan":
            try:
                result = expand(board, step, result)
            except (TypeError, ValueError, OSError, RecursionError) as exc:
                result, state = f"Plan rejected: {exc}. Response: {result[:1500]}", "failed"
        board.db.execute(
            "UPDATE steps SET state=?, result=?, ended=? WHERE id=?",
            (state, result, time.time(), step["id"]),
        )
        board.emit(num, who, result, "error" if state == "failed" else "result", phase=step["phase"])


def schedule(board, tasks):
    """One active job. Run independent steps at the earliest unfinished stage."""
    with board.tx():
        job = board.one("SELECT * FROM jobs WHERE state IN ('running','stopping') ORDER BY id LIMIT 1")
        if not job and not board.paused:
            job = board.one("SELECT * FROM jobs WHERE state='queued' ORDER BY id LIMIT 1")
            if job:
                board.db.execute("UPDATE jobs SET state='running' WHERE id=?", (job["id"],))
        if not job:
            return False
        board.sid = job["sid"]
        num = job["id"]
        steps = board.rows("SELECT * FROM steps WHERE job=? ORDER BY stage,id", num)
        running = [s for s in steps if s["state"] == "running"]
        pending = [s for s in steps if s["state"] == "queued"]
        failed = any(s["state"] == "failed" for s in steps)
        if job["state"] == "stopping":
            if running:
                for s in running:
                    task = tasks.get(s["id"])
                    if task and not task.cancelling():
                        task.cancel()
                return True
            state, message = "cancelled", "Job cancelled"
        elif failed or not (running or pending):
            if running:
                return True
            state, message = (
                ("failed", f"Failed · /retry {num} [agent]") if failed else ("done", "Job complete")
            )
        else:
            if board.paused:
                return bool(running)
            stage = min(s["stage"] for s in pending + running)
            # Standalone OpenCode servers can race during cold startup. Stagger
            # launches only; independent sessions keep running concurrently.
            oc_agents = {name for name, spec in board.agents.items() if spec.get("format") == "opencode"}
            oc_starting = any(
                s["agent"] in oc_agents and time.time() - s["started"] < 0.6 for s in running
            )
            for s in pending:
                if len(running) >= board.cfg["parallel"] or s["stage"] != stage:
                    break
                if any(conflict(s, other) for other in running):
                    continue
                if s["agent"] in oc_agents:
                    if oc_starting:
                        continue
                    oc_starting = True
                board.db.execute(
                    "UPDATE steps SET state='running', started=? WHERE id=?", (time.time(), s["id"])
                )
                activity = {
                    "plan": "Planning the work…",
                    "direct": "Working…",
                    "review": "Reviewing the changes…",
                }.get(s["phase"], clip(s["task"], 120))
                board.emit(num, s["agent"], activity, "start", phase=s["phase"])
                tasks[s["id"]] = asyncio.create_task(run_step(board, s))
                running.append(s)
            return True
        board.db.execute("UPDATE jobs SET state=? WHERE id=?", (state, num))
        board.emit(num, "alet", message, "error" if state == "failed" else "info")
        return True


def recover(board):
    # A previous dispatcher died before recording an outcome. Never replay a write automatically.
    with board.tx():
        for step in board.rows("SELECT * FROM steps WHERE state='running'"):
            num = step["job"]
            board.sid = board.one("SELECT sid FROM jobs WHERE id=?", num)[0]
            state = "cancelled" if board.job(num)["state"] == "stopping" else "failed"
            board.db.execute(
                "UPDATE steps SET state=?, ended=? WHERE id=?", (state, time.time(), step["id"])
            )
            board.emit(
                num,
                "alet",
                "Lost contact with the CLI. Queue paused. Check processes and files before retrying.",
                "error",
            )
            board.set("paused", "1")


async def loop(board):
    recover(board)
    tasks = {}
    idle = 0
    heartbeat = 0
    while idle < 10:
        if time.monotonic() >= heartbeat:
            board.set("heartbeat", str(time.time()))
            heartbeat = time.monotonic() + 3
        for key in list(tasks):
            if tasks[key].done():
                tasks.pop(key).result()
        if not tasks:
            board.cfg = config(board.demo)
        if schedule(board, tasks):
            idle = 0
        else:
            idle += 1
        await asyncio.sleep(0.24)


def worker(board):
    with board.lock.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        asyncio.run(loop(board))
    # Close the race with a concurrent submit while the lock was still held.
    if not board.paused and board.one(
        "SELECT 1 FROM jobs WHERE state IN ('queued','running','stopping')"
    ):
        board.wake()
