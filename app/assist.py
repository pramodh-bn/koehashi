"""The files of the Assist page: a customer changes a simulated delivery in ASL.

The desk is made up and its rules run in the page (assist/desk.js), so the
server only hands out files. The clips for the desk's replies are looked up by
name, and one that is not there is simply not found.
"""

import re
from pathlib import Path

FOLDER = Path(__file__).resolve().parent / "assist"
PAGE = "/assist"
FILES = {"/assist/" + name: name for name in ("assist.css", "clips.js", "desk.js", "flow.js", "page.js", "replay.js", "signing.js")}
REPLIES = ("greeting", "clarify_intent", "clarify_day", "day_unavailable", "out_of_scope", "offer_1", "offer_2", "clarify_choice",
           "confirm_1", "confirm_2", "goodbye", "retry")
PREVIEW = "offer_asl"  # an ASL clip that nobody fluent has checked; served only with --clip-preview


def clip(folder, path, preview=False):
    """The video of one reply, or None. Videos are never kept in the repository."""
    name = re.fullmatch(r"/assist/clips/(\w+)\.mp4", path)
    if not name or name.group(1) not in REPLIES + ((PREVIEW,) if preview else ()):
        return None
    try:
        return (folder / "clips" / (name.group(1) + ".mp4")).read_bytes()
    except OSError:
        return None
