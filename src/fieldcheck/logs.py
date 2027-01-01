"""Saved runs: writing them, naming them, and the screen that lists and searches them.

A run is one text file named YYYYMMDD-HHMMSS-check-name.txt. Its first line is a header, the rest are
the result lines, each with its status in the first five columns.
"""

import calendar
import glob
import os
import re
from datetime import datetime, timedelta

from fieldcheck.keys import CLOSE_KEYS, K_N, scroll_keys
from fieldcheck.kind_list import KindList
from fieldcheck.screen import ACC_LINE, BAD, DIM, FG, OK, WARN, WHITE, W, fit
from fieldcheck.shell import read
from fieldcheck.ui import scrolled

NAME_MARK = " — name: "  # before the run's name, at the end of the header


def log_name(path):
    """The name given to a saved run ("gate 4"), or ""."""
    return read(path).partition("\n")[0].partition(NAME_MARK)[2].strip()


def set_log_name(path, name):
    """Write a run's name, or remove it when empty. The file is replaced whole, so a power cut can't lose it."""
    try:
        with open(path, errors="replace") as f:
            head, newline, rest = f.read().partition("\n")
        head = head.partition(NAME_MARK)[0] + (NAME_MARK + name.strip() if name.strip() else "")
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            f.write(head + newline + rest)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        return False
    return True


def name_run(ui, keys, path):
    """Ask for a run's name and save it. Returns the name now on the log."""
    old = log_name(path)
    new = ui.ask_text(keys, "Name this check", old, "gate 4   lobby door   reader 12")
    if new is not None and new != old and not set_log_name(path, new):
        ui.notice(keys, "Could not save the name")
    return log_name(path)


def parse_file_name(path):
    """(when it ran, "quick-check") from a log's file name, or None when it isn't one of ours."""
    m = re.match(r"(\d{8})-(\d{6})-(.+)\.txt$", os.path.basename(path))
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S"), m.group(3)
    except ValueError:
        return None


def split_date(query):
    """Take a date out of a search: 12-23, 12 23, 12/23 or dec 23, each with or without a year.

    Returns ((month, day, year or None), the rest of the query), or (None, query) without one.
    """
    m = re.search(r"\b([a-z]{3,}) (\d{1,2})\b(?: (\d{4})\b)?", query)
    month = next((i for i in range(1, 13) if m and calendar.month_name[i].lower().startswith(m.group(1))), 0)
    if not month:
        m = re.match(r"(\d{1,2})[ /-](\d{1,2})(?:[ /-](\d{2}|\d{4}))?(?= |$)", query)
        month = int(m.group(1)) if m else 0
        if not 1 <= month <= 12:
            return None, query
    return (month, int(m.group(2)), m.group(3)), query[: m.start()] + query[m.end() :]


def log_matches(path, query):
    """Does a saved run match what was typed? A date in the query must be the run's date, and every other
    word must be in its name, check, date, weekday or text.
    """
    parsed = parse_file_name(path)
    if not parsed:
        return False
    when, check = parsed
    date, rest = split_date(" ".join(query.lower().split()))
    if date:
        month, day, year = date
        if (when.month, when.day) != (month, day) or (year and not str(when.year).endswith(year)):
            return False
    dates = {
        f"{when.month}{when.day}",
        f"{when.month}{when.day:02d}",
        f"{when:%m%d}",
        f"{when:%m%d%y}",
        f"{when:%m%d%Y}",
        f"{when:%Y%m%d}",
        f"{when:%Y-%m-%d}",
        str(when.year),
        f"{when:%b}".lower(),
        f"{when:%B}".lower(),
        f"{when:%A}".lower(),
        f"{when:%a}".lower(),
    }
    text = " ".join([log_name(path), check.replace("-", " "), read(path).partition("\n")[2]]).lower()
    # Whole words only, or "gate 4" would match every log that mentions a Gateway. The last word may be half typed.
    words = rest.split()
    return all(
        word in dates
        or re.search(r"(?<![a-z0-9])" + re.escape(word) + ("" if i == len(words) - 1 else r"(?![a-z0-9])"), text)
        for i, word in enumerate(words)
    )


class Logs:
    """The saved runs of one part of the app.

    kinds = {button: a pattern for the file names that belong to it}. The one without a pattern gets the rest.
    """

    def __init__(self, folder, app, search_hint, kinds):
        self.folder, self.app, self.search_hint, self.kinds = folder, app, search_hint, kinds

    def kind_of(self, path):
        _, check = parse_file_name(path)
        rest = next(kind for kind, names in self.kinds.items() if not names)
        return next((kind for kind, names in self.kinds.items() if names and re.search(names, check)), rest)

    def save(self, name, lines, header="", raw=()):
        """Save a result list and return its path. raw = messages to keep word for word, in raw/ under the same name."""
        os.makedirs(self.folder, exist_ok=True)
        now = datetime.now()
        path = self.new_path(now, re.sub(r"[^\w·-]+", "-", name.lower()).strip("-"))
        mark = {OK: "OK  ", BAD: "FAIL", WARN: "WARN"}
        with open(path, "w") as f:
            f.write(f"{self.app} — {name} — {now:%Y-%m-%d %H:%M:%S}{header}\n")
            for status, text in lines:
                f.write(f"{mark.get(status, '    ')} {' '.join(text.splitlines())}\n")  # one row stays one row
        if raw:
            os.makedirs(f"{self.folder}/raw", exist_ok=True)
            with open(f"{self.folder}/raw/{os.path.basename(path)}", "w") as f:
                f.write("\n\n".join(raw) + "\n")
        return path

    def new_path(self, when, check):
        """A file name nobody has yet: a second run in the same second gets the next one."""
        while os.path.exists(path := f"{self.folder}/{when:%Y%m%d-%H%M%S}-{check}.txt"):
            when += timedelta(seconds=1)
        return path

    def list(self):
        """Every saved run, newest first: [(path, "12-20-26 1:54 PM", "gate 4 · Direct device")]."""
        runs = []
        for path in sorted(glob.glob(f"{self.folder}/*.txt"), reverse=True):
            parsed = parse_file_name(path)
            if not parsed:
                continue
            when, check = parsed
            name = log_name(path)
            what = (name + " · " if name else "") + check.replace("-", " ").capitalize()
            runs.append((path, when.strftime("%m-%d-%y %I:%M %p").replace(" 0", " "), what))
        return runs

    def read(self, path):
        """A saved run as (status, text) lines, as it was shown."""
        statuses = {"OK": OK, "FAIL": BAD, "WARN": WARN}
        lines = []
        try:
            with open(path, errors="replace") as f:
                rows = f.read().splitlines()[1:]
        except OSError:
            return [(BAD, "Could not read log")]
        for row in rows:
            text = row[5:]
            lines.append((ACC_LINE if text.startswith("— ") else statuses.get(row[:4].strip()), text))
        return lines or [(None, "(empty)")]

    def browse(self, ui, keys):
        LogList(self, ui, keys).run()

    def open_run(self, ui, keys, every, run):
        """Show one saved run until back is pressed; N names it. Returns the list of runs, read again if one was."""
        path, when, what = run
        lines, top = self.read(path), 0
        reading = True
        while reading:
            ui.results(what, lines, top, when, {"N": "Name"})
            for k in scroll_keys(keys, 1.0):
                if k == K_N:
                    name_run(ui, keys, path)
                    every = self.list()
                    what = next((w for p, _, w in every if p == path), what)
                elif k in CLOSE_KEYS:
                    reading = False
                else:
                    top = scrolled(top, k, len(lines))
        return every


class LogList(KindList):
    """The list of saved runs."""

    title = "Logs"
    search_help = "a date or a word"
    when_empty = "No saved runs yet."

    def __init__(self, logs, ui, keys):
        self.logs, self.example = logs, logs.search_hint
        self.kind_words = {kind: kind for kind in logs.kinds}
        super().__init__(ui, keys, logs.list())

    def kind_of(self, run):
        return self.logs.kind_of(run[0])

    def matches(self, run, query):
        return not query.strip() or log_matches(run[0], query)

    def note(self):
        return f"{len(self.items)} saved" if self.items else None

    def open(self, run):
        """Show it. It may have a new name afterwards, so the list is read again."""
        self.hold(self.logs.open_run(self.ui, self.keys, self.items, run))
        self.sel = next((i for i, (path, *_) in enumerate(self.rows()) if path == run[0]), 0)

    def draw_item(self, d, y, run, selected):
        _, when, what = run
        font = self.ui.s.f[11]
        d.text((10, y), when, font=font, fill=WHITE if selected else DIM)
        d.text((134, y), fit(d, what, font, W - 144), font=font, fill=WHITE if selected else FG)
