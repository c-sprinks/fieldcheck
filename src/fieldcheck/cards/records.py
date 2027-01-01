"""Saved card reads: one text file per card per day, with every scan of that card in it."""

import os
import re
import time

from fieldcheck.cards.chips import card_lines
from fieldcheck.logs import Logs
from fieldcheck.paths import LOG_DIR
from fieldcheck.screen import ACC_LINE, BAD, OK, SEP, WARN

SCANS = "— scans"  # the line between the card's details and its scans
MARK_WIDTH = 5  # "OK   " in front of every line


def clock_time(when=None):
    """A time as '1:54:03 PM'. when = seconds, None = now."""
    return time.strftime("%I:%M:%S %p", time.localtime(when)).lstrip("0")


def card_rows(chips):
    first = chips[0]
    return [
        (OK if first.good else WARN, first.kind),
        *((None, f"{label} {value}".strip()) for label, value in first.big),
        *card_lines(chips),
    ]


def split_log(path):
    """A card's record -> (header, card rows, scan rows) as raw text lines."""
    with open(path) as f:
        rows = f.read().splitlines()
    at = next((i for i, row in enumerate(rows) if row[MARK_WIDTH:] == SCANS), len(rows))
    return rows[0], rows[1:at], rows[at + 1 :]


class CardLogs(Logs):
    """The saved runs of Cards. A card's record is listed and shown by its scans."""

    def list(self):
        """Past checks, last scanned on top, with that time and the count. The file name keeps the first time."""
        out = []
        for path, when, what in super().list():
            key = os.path.basename(path)[:15]
            try:
                scans = split_log(path)[2]
                clock = re.search(r"\d+:\d\d:\d\d [AP]M", scans[-1])[0]
                at = time.strptime(key[:8] + " " + clock, "%Y%m%d %I:%M:%S %p")
                key = time.strftime("%Y%m%d-%H%M%S", at)
                when = time.strftime("%m-%d-%y %I:%M %p", at).replace(" 0", " ")
                what = f"{len(scans)}x  {what}"
            except (OSError, IndexError, TypeError, ValueError):
                pass  # a result, not the record of a card
            out.append((key, path, when, what))
        return [row[1:] for row in sorted(out, reverse=True)]

    def read(self, path):
        """An opened record: the card, then its scans newest first, then the details."""
        rows = super().read(path)
        at = next((i for i, row in enumerate(rows) if row[1] == SCANS), None)
        if at is None:
            return rows
        top = next((i for i, row in enumerate(rows[1:at], 1) if row[0] is not None or row[1] == SEP), at)
        scans = rows[at + 1 :]
        details = rows[top:at]
        if details and details[0][1] != SEP:  # a second chip brings its own line
            details = [(None, SEP), (ACC_LINE, "— Details"), *details]
        heading = f"— {len(scans)} scan{'s' * (len(scans) != 1)}, newest first"
        return [*rows[:top], (None, SEP), (ACC_LINE, heading), *scans[::-1], *details]


KINDS = {
    "Cards": "",
    "Copies": "copied|copy|put-back|undo|wipe|cut-off",
    "Compared": "^same-(card|number)$|^different-cards$|^can-t-tell",
    "Readers": "reader|wires|^watched",
}
LOGS = CardLogs(f"{LOG_DIR}/cards", "Cards", "12-23   dec 23   4567   hid prox   config", KINDS)
BLANKS = LOGS.folder + "/blanks"  # what was on a card before a copy, for undo


def remove_dump(path):
    """Remove the files a Proxmark dump left. It picks another name when the file is there already."""
    for ending in (".bin", ".json"):
        if os.path.exists(path + ending):
            os.remove(path + ending)


def key_file(backup):
    """The file with the keys of a MIFARE backup. backup = its .bin file, or that name without the ending."""
    return backup.removesuffix(".bin") + "-key.bin"


def keep_private():
    """Card backups hold keys: nobody else on this computer may read them, nor the files the Proxmark client writes."""
    os.umask(0o077)
    for folder in (LOGS.folder, BLANKS):
        os.makedirs(folder, exist_ok=True)
        os.chmod(folder, 0o700)  # makedirs leaves a folder that is there already as it is


def to_storage(path):
    """Wait until a file, or what a folder lists, would survive a dead battery."""
    handle = os.open(path, os.O_RDONLY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def swap_in(path, text):
    """Replace a file whole: after a dead battery there is the old one or the new one, never half of it."""
    with open(path + ".tmp", "w") as f:
        f.write(text)
    to_storage(path + ".tmp")
    os.replace(path + ".tmp", path)
    to_storage(os.path.dirname(path))


def write_log(path, head, body, scans):
    swap_in(path, "\n".join([head, *body, " " * MARK_WIDTH + SCANS, *scans]) + "\n")


def raw(rows):
    """Rows the way Logs.save() writes them."""
    marks = {OK: "OK", BAD: "FAIL", WARN: "WARN"}
    return [f"{marks.get(status, ''):4} {text}" for status, text in rows]


def record_of_today(body):
    """Today's record of the card with these rows, as (path, header, scan rows), or None."""
    try:
        paths = [path for path, *_ in LOGS.list()]
    except (OSError, IndexError, ValueError):
        return None
    for path in paths:
        if not os.path.basename(path).startswith(time.strftime("%Y%m%d")):
            continue
        try:
            head, rows, scans = split_log(path)
        except (OSError, IndexError, ValueError):
            continue  # one damaged file must not stop every new card from being saved
        if rows == body:
            return path, head, scans
    return None


def log_scan(chips):
    """Add a scan to the card's record of today, or start one. Returns (path, scans so far); path is "" if not saved."""
    readable = any(chip.good for chip in chips)
    body = raw(card_rows(chips))
    line = raw([(OK, clock_time() + "  read") if readable else (WARN, clock_time() + "  seen, number not readable")])
    try:
        known = record_of_today(body)
        if known:
            path, head, scans = known
            write_log(path, head, body, scans + line)
            return path, len(scans) + 1
        path = LOGS.save(re.sub(r"[^A-Za-z0-9 -]", "", chips[0].slug), card_rows(chips))
        head, rows, _ = split_log(path)
        write_log(path, head, rows, line)
        return path, 1
    except (OSError, IndexError, ValueError):
        return "", 1


def rewrite_card(path, chips):
    """Replace the card's details and keep its scans. False = it could not be saved."""
    try:
        head, _, scans = split_log(path)
        write_log(path, head, raw(card_rows(chips)), scans)
    except (OSError, IndexError, ValueError):
        return False
    return True


def note_scan(path, note, scan=0):
    """Put a note on a scan: 'after panel reset'. scan = its number, 0 = the newest. False = it could not be saved."""
    try:
        head, body, scans = split_log(path)
        scans[scan - 1] += " · " + note
        write_log(path, head, body, scans)
    except (OSError, IndexError, ValueError):
        return False
    return True
