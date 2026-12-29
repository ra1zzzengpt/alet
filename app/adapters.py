"""Decode only public messages, tool labels and final answers from CLI streams."""

import json
import re

from .store import clean, clip


class Output:
    def __init__(self, fmt, notify, record=None, meter=None):
        self.meter = meter
        self.record = record
        self.partial = ""
        self.fmt = fmt
        self.notify = notify
        self.text = self.final = self.err = self.diag = ""
        self.tools = 0
        self.agy_tools = set()

    def tool(self, name, args=None):
        self.tools += 1
        args = args if isinstance(args, dict) else {}
        label = (
            args.get("description")
            or args.get("filePath")
            or args.get("file_path")
            or args.get("Path")
            or ""
        )
        if self.tools <= 100 or self.tools % 20 == 0:
            summary = clip(f"↳ {name}  {label}", 150)
            if self.record:
                cmd = next(
                    (
                        args.get(k)
                        for k in ("command", "CommandLine", "Command", "cmd", "command_line")
                        if args.get(k)
                    ),
                    "",
                )
                if isinstance(cmd, list):
                    cmd = " ".join(map(str, cmd))
                if not isinstance(cmd, str):
                    cmd = ""
                # Avoid recording common inline credentials, raw tool output, or model reasoning.
                if re.search(
                    r"(?i)bearer\s|authorization:|api[_-]?key|password|token|secret|sk-[\w-]{12,}|://[^/\s]+:[^/\s]+@",
                    cmd,
                ):
                    cmd = "[command hidden: possible credentials]"
                self.record(summary, cmd, "tool")
            else:
                self.notify(summary)

    def progress(self):
        if self.record and self.partial.strip() and not self.partial.lstrip().startswith(("{", "```")):
            self.record(clip(self.partial, 600), "", "progress")
        self.partial = ""

    def agy_event(self, data):
        # Antigravity 1.6 uses event-specific payloads. Do not expose raw tool
        # output or treat partial text from an interrupted run as a report.
        event = data.get("event")
        if event == "step_update":
            step = data.get("step_update") or {}
            info = step.get("tool_info") or {}
            name = step.get("tool_name") or info.get("name")
            index = step.get("step_index")
            if name and (index is None or index not in self.agy_tools):
                self.agy_tools.add(index)
                self.tool(name, info.get("parameters"))
        elif event == "error":
            self.err = str(data.get("error") or data.get("message") or "Antigravity error")[:1600]
        elif event == "result":
            result = data.get("result") or {}
            status = result.get("status")
            response = result.get("response")
            if status != "SUCCESS":
                cause = result.get("error") or result.get("message") or response or "no details"
                self.err = f"Antigravity {status}: {cause}"[:1600]
            elif isinstance(response, str) and response.strip():
                self.final = response
            else:
                self.err = "Antigravity reported success without an answer. Check files before retrying."

    def line(self, line, stderr=False):
        if stderr:
            self.diag = (self.diag + "\n" + clean(line))[-1800:]
            return
        if self.fmt == "text":
            self.text = (self.text + line)[-64000:]
            return
        try:
            data = json.loads(line)
        except ValueError:
            self.diag = (self.diag + "\n" + clean(line))[-1800:]
            return
        if not isinstance(data, dict):
            return
        if self.meter is not None:
            try:
                self.meter.event(data)
            except (ValueError, TypeError, AttributeError, OSError, RuntimeError):
                pass  # Optional telemetry must not break CLI result decoding.
        typ = data.get("type")
        if self.fmt == "agy" and data.get("event"):
            self.agy_event(data)
        elif typ == "error" and self.fmt != "codex":
            self.err = str(data.get("error") or data.get("message") or "CLI error")[:1600]
        elif self.fmt == "freehand":
            if typ == "tool_start":
                self.progress()
                self.tool(data.get("name"), data.get("args"))
            elif typ == "result":
                self.final = str(data.get("summary") or "")
                if data.get("status") in ("error", "interrupted", "stopped_usage_limit"):
                    self.err = self.final or data["status"]
            elif typ == "text":
                self.partial = (self.partial + str(data.get("delta", "")))[-3000:]
                self.text = (self.text + str(data.get("delta", "")))[-64000:]
        elif self.fmt == "opencode":
            part = data.get("part") or {}
            if typ == "text":
                self.partial = str(part.get("text", ""))
                self.text = (self.text + str(part.get("text", "")) + "\n")[-64000:]
            elif typ == "tool_use":
                self.progress()
                self.tool(part.get("tool"), (part.get("state") or {}).get("input"))
        elif self.fmt == "codex":
            item = data.get("item") or {}
            if typ == "item.completed" and item.get("type") == "agent_message":
                self.final = str(item.get("text", ""))
            elif typ == "item.started" and item.get("type") != "reasoning":
                self.tool(item.get("type"), item)
            elif typ == "turn.failed":
                self.err = str(data.get("error"))
        elif self.fmt == "stream":
            if typ == "assistant":
                message = data.get("message") or {}
                for block in message.get("content", []):
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") == "tool_use":
                        self.progress()
                        self.tool(block.get("name"), block.get("input"))
                    elif block.get("type") == "text":
                        self.partial = str(block.get("text", ""))
                        self.text = (self.text + str(block.get("text", "")) + "\n")[-64000:]
            elif typ == "result":
                self.final = str(data.get("result") or "")
                if data.get("is_error"):
                    self.err = self.final or str(data.get("errors", "CLI error"))

    def result(self, code):
        answer = clean(self.final or self.text)
        if self.fmt == "agy" and not (self.err or self.diag or answer):
            self.err = "Antigravity returned no final result event. Check files before retrying."
        if code or self.err or not answer:
            detail = clean(
                self.err
                or self.diag.strip()
                or answer
                or "no response; check the output format and authentication"
            )
            raise ValueError(f"CLI (exit {code}): {detail[-1800:]}")
        return answer[:32000]
