"""Offline simulation. No external tools, no project mutations."""

import json
import os
import sys
import time


def emit(**fields):
    print(json.dumps(fields, ensure_ascii=False), flush=True)


sys.stdin.read()
phase = os.environ["ALET_PHASE"]
name = os.environ["ALET_AGENT"]
emit(
    type="model_call",
    last_context_tokens={"freehand": 21600, "deepseek": 38250, "agy": 61800}[name],
    context_window=100000,
)
time.sleep(0.55)
if phase == "plan":
    text = json.dumps(
        {
            "steps": [
                {
                    "agent": "deepseek",
                    "stage": 1,
                    "task": "Implement the search API",
                    "files": ["src/api"],
                },
                {"agent": "agy", "stage": 1, "task": "Build the search panel", "files": ["src/ui"]},
            ]
        },
        ensure_ascii=False,
    )
elif phase == "review":
    emit(type="tool_start", name="Review API and UI compatibility")
    time.sleep(0.8)
    text = "**Demo complete.** Both agents reported back. No models were called or files changed."
else:
    emit(type="tool_start", name="Read project files")
    time.sleep(1)
    emit(type="text", delta="Checking how the interface handles an empty search.")
    emit(
        type="tool_start",
        name="bash",
        args={"command": "make test", "description": "Run integration tests"},
    )
    time.sleep(1)
    text = (
        "Added `GET /search` with pagination and an empty result test."
        if name == "deepseek"
        else "Connected the search field and added loading and empty states."
    )
emit(type="result", summary=text, status="done")
