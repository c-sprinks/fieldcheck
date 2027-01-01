"""The pages a phone gets, put together from the files in the page folder.

Style and script go into the page itself, so the phone gets everything with one request.
"""

import html
from pathlib import Path

FOLDER = Path(__file__).parent / "page"
# In the order they run: start.js uses all the others.
SCRIPTS = ("requests.js", "players.js", "live.js", "facts.js", "grid.js", "login.js", "status.js", "start.js")


def read(name):
    return (FOLDER / name).read_text(encoding="utf-8").rstrip("\n")


def build(content, *styles):
    """A whole page around this content."""
    style = "\n\n".join(read(name) for name in styles)
    return read("page.html").replace("{{style}}", style).replace("{{content}}", content)


HOME = build(read("home.html").replace("{{script}}", "\n\n".join(map(read, SCRIPTS))), "common.css", "home.css")
SIGN_IN = build(read("sign_in.html"), "common.css")
MANIFEST = read("manifest.json")


def sign_in_page(problem=""):
    """The PIN form. problem = why the last try didn't work."""
    return SIGN_IN.replace("{{problem}}", html.escape(problem))
