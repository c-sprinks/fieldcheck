"""What a badge and a reader said to each other during a watched scan, in plain words."""

import re

from fieldcheck.screen import ACC_LINE, BAD, OK, WARN

# the Proxmark's name for a message -> what it means
PLAIN = (
    ("REQ|WUP|ACTALL|IDENTIFY", "reader looks for a badge"),
    ("ANTICOLL|SELECT", "badge found"),
    ("RATS|PPS", "they agree how to talk"),
    ("AUTH|CHECK|READCHECK", "key check"),
    ("READ", "reader reads the badge"),
    ("UPDATE|WRITE", "reader updates the badge"),
    ("HALT", "reader is finished"),
    ("ECP", "reader looks for a phone"),
)
APPS = (
    ("A000000308", "government badge (PIV / CAC)"),
    ("A0000004400001", "HID Seos"),
    ("A000000440", "HID"),
    ("D27600008501", "NFC Forum data"),
)


def talk_steps(rows):
    """What the reader did, in order, without repeats."""
    steps = []
    for side, data, note in rows:
        if side != "Rdr":
            continue
        app = next((name for number, name in APPS if number in data), None) if "A4" in data[:8] else None
        if app:
            step = f"reader asked for: {app}"
        else:
            step = next((meaning for names, meaning in PLAIN if re.match(names, note)), "private messages")
        if not steps or step != steps[-1]:
            steps.append(step)
    return steps


def scan_story(text):
    """`... list` output -> (status, headline, [(status, line)]). Counts and steps only: no card numbers, no data."""
    rows = []
    for m in re.finditer(r"^ *\d+ \| +\d+ \| (Rdr|Tag) \|(.*?)\|.*?\| ?(.*)$", text, re.M):
        data = re.sub(r"[^0-9A-Fa-f]", "", re.sub(r"\(\d\)", "", m[2])).upper()
        rows.append((m[1], data, m[3].strip()))
    asked = [note for side, _, note in rows if side == "Rdr"]
    answers = len(rows) - len(asked)
    base = [(None, f"reader sent {len(asked)}, badge sent {answers}")]

    def story(status, headline, first, second, *more):
        return status, headline, [*base, (None, first), (None, second), *more]

    if not rows:
        lines = [(None, "reader not sending this kind of signal,"), (None, "or the Proxmark wasn't against it")]
        return WARN, "Heard nothing", lines
    if not answers:
        return story(
            BAD,
            "Badge never answered",
            "the reader is asking. Wrong kind of badge,",
            "a dead badge, or it was held too far away",
        )
    if not asked:
        return WARN, "Only heard the badge", [*base, (None, "move the Proxmark flatter on the reader")]
    talk = [(ACC_LINE, "— In order"), *((None, step) for step in talk_steps(rows)[:40])]
    setup = r"REQA|WUPA|ANTICOLL|SELECT_UID|ECP|HALT|ACTALL|IDENTIFY|SELECT$"
    if all(re.match(setup, note) for note in asked):
        return story(
            WARN,
            "Reader stopped early",
            "it saw the badge but asked for nothing more:",
            "badge type not set up, or serial-only reader",
            *talk,
        )
    checks = [i for i, (side, _, note) in enumerate(rows) if side == "Rdr" and note.startswith("CHECK")]
    if checks and not any(i + 1 < len(rows) and rows[i + 1][0] == "Tag" for i in checks):
        return story(
            BAD,
            "Reader and badge keys differ",
            "the badge refused the reader's key:",
            "custom-key badge or reader, or wrong badge",
            *talk,
        )
    if rows[-1][0] == "Rdr" and not re.match(r"HALT|REQA|WUPA|ACTALL|ECP", rows[-1][2]):
        return story(
            WARN,
            "Badge stopped answering",
            "last word was the reader's. Moved away too soon,",
            "or the badge refused",
            *talk,
        )
    return story(
        OK,
        "Badge and reader talked",
        "if the panel shows nothing, look at the",
        "wiring, the panel or the badge's access",
        *talk,
    )
