"""Two-cell monochrome provider marks, with text badges outside Kitty."""

import os
from base64 import b64encode
from pathlib import Path

from prompt_toolkit.output import ColorDepth
from prompt_toolkit.output.vt100 import Vt100_Output

BADGES = {
    "freehand": "FH",
    "codex": ">_",
    "agy": "AG",
    "claude": "CL",
    "opencode": "OC",
    "deepseek": "DS",
    "ollama": "OL",
}
# Kitty reads the image ID from the foreground RGB of each placeholder.
# Give both cells explicit (row, column) marks so either can repaint independently.
IMAGE_IDS = {key: i * 0x010101 for i, key in enumerate(BADGES, 201)}
PLACEHOLDER = "\U0010eeee\u0305\u0305\U0010eeee\u0305\u030d"
AVATAR_STYLES = {
    "badge": "bg:#dddddd #161616 bold",
    **{f"logo-{key}": f"#{image_id:06x}" for key, image_id in IMAGE_IDS.items()},
}


def kitty_logos(output):
    if (
        not isinstance(output, Vt100_Output)
        or output.term != "xterm-kitty"
        or os.getenv("TMUX")
        or ColorDepth.from_env() not in (None, ColorDepth.TRUE_COLOR)
    ):
        return ""
    # Each bundled PNG fits in a single 4096-byte base64 payload. Virtual
    # placements scroll and disappear with the text, without cursor movement.
    commands = []
    for key, image_id in IMAGE_IDS.items():
        path = Path(__file__).with_name("logos") / f"{key}.png"
        try:
            png = path.read_bytes()
        except OSError:
            return ""
        data = b64encode(png).decode("ascii")
        commands.append(f"\x1b_Ga=T,f=100,i={image_id},U=1,c=2,r=1,q=2;{data}\x1b\\")
    return "".join(commands)
