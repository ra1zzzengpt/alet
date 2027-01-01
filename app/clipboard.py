"""Desktop clipboard access, with an OSC 52 fallback for copying text."""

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


IMAGE_TYPES = {
    "image/png": ("png", b"\x89PNG\r\n\x1a\n"),
    "image/jpeg": ("jpg", b"\xff\xd8\xff"),
    "image/webp": ("webp", b"RIFF"),
    "image/gif": ("gif", b"GIF8"),
}
MAX_IMAGE_BYTES = 20_000_000


def paste_image():
    """Return (extension, bytes) for a supported desktop clipboard image."""
    commands = []
    if os.getenv("WAYLAND_DISPLAY"):
        commands.append((["wl-paste", "--list-types"], ["wl-paste", "--no-newline", "--type"]))
    if os.getenv("DISPLAY"):
        xclip = ["xclip", "-selection", "clipboard", "-out", "-target"]
        commands.append((xclip + ["TARGETS"], xclip))

    def read(cmd):
        return subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=2
        ).stdout

    for targets, fetch in commands:
        try:
            available = read(targets).splitlines()
            for mime, (extension, signature) in IMAGE_TYPES.items():
                if mime.encode() not in available:
                    continue
                data = read(fetch + [mime])
                if len(data) > MAX_IMAGE_BYTES:
                    raise ValueError("Clipboard image exceeds 20 MB")
                if not data.startswith(signature) or (extension == "webp" and data[8:12] != b"WEBP"):
                    raise ValueError("Invalid image on clipboard")
                return extension, data
            raise ValueError("No PNG, JPEG, WebP or GIF on clipboard")
        except (OSError, subprocess.SubprocessError):
            continue
    raise ValueError("Cannot read clipboard · use wl-paste on Wayland or xclip on X11")
