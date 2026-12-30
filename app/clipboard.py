"""Copy a selection to the desktop, or ask the terminal over OSC 52."""

import os
import subprocess
from base64 import b64encode

from prompt_toolkit.output.vt100 import Vt100_Output


def copy_text(text, output):
    data = text.encode("utf-8")
    commands = []
    if os.getenv("WAYLAND_DISPLAY"):
        commands.append(["wl-copy"])
    if os.getenv("DISPLAY"):
        commands.extend(
            [["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]]
        )
    for command in commands:
        try:
            subprocess.run(
                command,
                input=data,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=1,
                check=True,
            )
            return "Copied to clipboard"
        except (OSError, subprocess.SubprocessError):
            continue

    if isinstance(output, Vt100_Output):
        output.write_raw("\x1b]52;c;" + b64encode(data).decode("ascii") + "\x07")
        output.flush()
        return "Sent to terminal clipboard · F6 for native selection"
    return "Clipboard unavailable · F6 for native selection"
