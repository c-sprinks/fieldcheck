"""A pretend Proxmark, screen and keypad, so the Cards screens can run without any hardware."""

import json
import re
from collections import namedtuple
from pathlib import Path

from fieldcheck.cards import records
from fieldcheck.cards.app import App
from fieldcheck.keys import K_ESC
from fieldcheck.screen import FG, load_fonts

REPEAT_LIMIT = 200  # far more of one thing than any test needs: the app is going round in circles

Question = namedtuple("Question", "headline lines")
Result = namedtuple("Result", "status headline lines")
Shown = namedtuple("Shown", "right headline lines top answers")


def in_turn(*values):
    """A function that returns these one after another and then keeps returning the last one."""
    waiting = list(values)
    return lambda *_, **__: waiting.pop(0) if len(waiting) > 1 else waiting[0]


def keep(kept, item):
    assert len(kept) < REPEAT_LIMIT, f"the app keeps repeating: {item}"
    kept.append(item)


def texts(lines):
    return [text for _, text in lines]


def undo_file():
    return Path(records.BLANKS, "last.json")


def save_undo(backup, **record):
    """Leave an undo record behind, as an earlier copy would. backup = the bytes that were on the card."""
    path = undo_file().with_name("backup.bin")
    path.write_bytes(backup)
    record = {"bin": str(path), **record}
    undo_file().write_text(json.dumps(record))
    return record


def saved_reads(*images):
    """Stands in for mf_read() and iclass_dump(): one image per call, which also stays behind in {name}.bin."""
    next_image = in_turn(*images)

    def read(*arguments, **_):
        image = next_image()
        if image:
            name = arguments[2] if len(arguments) > 1 else arguments[0]
            Path(records.BLANKS, f"{name}.bin").write_bytes(image)
        return image

    return read


class FakeProxmark:
    """Answers commands and writes the dump files the real client would.

    answers: {start of a command: text, or a function of the command}. The first match counts, no match = "".
    dumps: the file for each dump in turn, the last one for all after it. None = the client saved nothing.
    lines: what `feed` returns for a command that keeps running, one list per call."""

    def __init__(self, answers=None, dumps=(None,), lines=()):
        self.answers = answers or {}
        self.next_dump = in_turn(*dumps)
        self.lines = list(lines)
        self.commands = []
        self.without_undo = []  # commands sent while there was no undo record
        self.p, self.rest, self.sniffing = None, "", False

    def run(self, command, timeout=12):
        keep(self.commands, command)
        if not undo_file().exists():
            self.without_undo.append(command)
        dump = re.search(r" (?:dump|csave) .*-f (\S+)", command)
        content = self.next_dump() if dump else None
        if content is not None:
            Path(dump[1] + ".bin").write_bytes(content)
        for start, answer in self.answers.items():
            if command.startswith(start):
                return answer(command) if callable(answer) else answer
        return ""

    def start(self, command):
        keep(self.commands, command)
        return True

    def feed(self, wait=0.0):
        return self.lines.pop(0) if self.lines else []

    def finish(self, waits=("Done!",), timeout=6):
        return []

    def close(self):
        self.p = None

    def sent(self, text):
        """The commands with this text in them."""
        return [command for command in self.commands if text in command]


class FakeScanner:
    """Stands in for the thread that reads cards by itself. `sees` = what one look finds."""

    def __init__(self, pm3=None):
        self.pm3 = pm3
        self.card = self.last_card = None
        self.fresh = self.busy = self.stop = self.pause = False
        self.sees = []
        self.forgotten = []

    def look(self, *_, **__):
        return self.sees

    def forget(self, key):
        self.forgotten.append(key)

    def start(self):
        pass

    def join(self, timeout=None):
        pass


class FakeScreen:
    """The real fonts, but the picture only goes into `picture`."""

    def __init__(self):
        load_fonts(self)
        self.picture = None

    def show(self, picture):
        self.picture = picture

    def close(self):
        pass


class DrawingApp(App):
    """The app with its real screens and its real key handling, drawing on a pretend screen."""

    def __init__(self):
        super().__init__(FakeScreen(), [], FakeProxmark())
        self.shown = []

    def show(self, title, right, col, big, lines, buttons, top=0, bigcol=FG, answers=None, note=""):
        top = super().show(title, right, col, big, lines, buttons, top, bigcol, answers, note)
        keep(self.shown, Shown(right, big, texts(lines), top, answers))
        return top


class PressingApp(DrawingApp):
    """The same, with these keys pressed one after another, and then Esc."""

    def __init__(self, *presses):
        super().__init__()
        self.presses = list(presses)

    def drop_keys(self):
        pass

    def keys(self, wait=0.25, hold=False):
        return [self.presses.pop(0) if self.presses else K_ESC]


class RecordingApp(App):
    """The app without screens: what it would show is written down, and its questions are answered.

    A yes/no question gets yes, unless its headline is in `declined`. A list of choices gets the next of `picks`,
    and after those Cancel."""

    def __init__(self, answers=None, picks=(), **proxmark):
        super().__init__(FakeScreen(), [], FakeProxmark(answers, **proxmark))
        self.ui.notice = lambda keys, text: keep(self.notices, text)
        self.picks, self.declined = list(picks), ()
        self.questions, self.choices, self.notices, self.results, self.shown = [], [], [], [], []
        self.waits = []

    def wait_enter(self, title, big, lines, yes="", no="", bigcol=FG):
        keep(self.questions, Question(big, texts(lines)))
        return big not in self.declined

    def pick(self, title, names):
        keep(self.choices, title)
        if self.picks:
            return self.picks.pop(0)
        return names.index("Cancel") if "Cancel" in names else None

    def result(self, title, name, st, big, lines):
        keep(self.results, Result(st, big, lines))

    def show(self, title, right, col, big, lines, buttons, top=0, bigcol=FG, answers=None, note=""):
        keep(self.shown, Shown(right, big, texts(lines), top, answers))
        return top

    def busy(self, text, hint="", buttons=None):
        keep(self.waits, text)

    def live(self, cmd, *_, **__):
        return self.pm3.run(cmd)

    def headlines(self):
        return [result.headline for result in self.results]

    def question(self, headline):
        """The small lines under a yes/no question that was asked."""
        return next(question.lines for question in self.questions if question.headline == headline)
