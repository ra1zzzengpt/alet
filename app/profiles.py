"""Local CLI adapters. Authentication always belongs to the underlying CLI."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

NAME = re.compile(r"[a-z][a-z0-9_-]{0,30}")
MODEL = re.compile(r"[a-zA-Z0-9_~][a-zA-Z0-9_./~#:@+%-]{0,199}")


def model_id(value):
    if value in ("default", "-", ""):
        return ""
    if not MODEL.fullmatch(value) or value.startswith(("sk-", "ghp-")):
        raise ValueError("Use a model ID, not an API key. Sign in with /login")
    return value


def materialize(templates, members):
    result = {}
    for name, saved in members.items():
        source = saved["source"]
        if source not in templates:
            result[name] = {
                **saved,
                "cmd": [""],
                "model": saved.get("model", ""),
                "role": "Profile removed",
            }
            continue
        spec = templates[source].copy()
        if saved.get("window"):
            spec["manual_window"] = saved["window"]
        spec.update(
            source=source,
            enabled_session=saved.get("enabled_session", True),
            role=saved.get("role") or spec.get("role", ""),
        )
        model = model_id(saved.get("model", "")) or spec.get("model", "")
        args = spec["cmd"].copy()
        if model:
            fmt = spec.get("format")
            if fmt in ("opencode", "codex"):
                args[2:2] = ["-m", model]
            elif fmt in ("stream", "freehand", "agy"):
                args[1:1] = ["--model", model]
            else:
                raise ValueError("This CLI does not support model selection")
        result[name] = {**spec, "model": model, "cmd": args}
    return result


def catalog(source, spec, project):
    """Only use native listings, public model IDs and a local cache; never fetch keys."""
    if "models" in spec:
        return spec["models"]
    if source == "codex":
        path = Path(os.getenv("CODEX_HOME", Path.home() / ".codex")) / "models_cache.json"
        try:
            items = json.loads(path.read_text())["models"]
            return [
                x["slug"] for x in items if x.get("visibility") != "hide" and MODEL.fullmatch(x["slug"])
            ]
        except (OSError, ValueError, TypeError, KeyError):
            return []
    binary = spec["cmd"][0]
    if binary not in ("opencode", "freehand", "agy"):
        return []
    try:
        proc = subprocess.run(
            [binary, "models"],
            cwd=project,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=10,
            text=True,
            errors="replace",
            env={**os.environ, "NO_COLOR": "1"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    values = []
    for line in proc.stdout.splitlines():
        if not line.strip() or (binary == "agy" and "\t" not in line):
            continue
        value = line.split()[0]
        if binary == "opencode" and "/" not in value:
            continue
        if source == "deepseek" and "deepseek" not in value:
            continue
        if source == "ollama" and not value.startswith("ollama/"):
            continue
        if MODEL.fullmatch(value):
            values.append(value)
    return list(dict.fromkeys(values))


def login_args(board, source):
    spec = board.cfg["agents"].get(source)
    args = spec and spec.get("login")
    if not args or not isinstance(args, list) or not shutil.which(args[0]):
        raise ValueError("No sign-in command available. Select a provider with /login")
    return args


def login(board, source):
    args = login_args(board, source)
    env = os.environ.copy()
    env.pop("FREEHAND_SESSION", None)
    code = subprocess.call(args, cwd=board.project, env=env)
    return f"{source} · Sign-in command exited with code {code}"
