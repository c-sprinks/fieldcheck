"""A list with a button for each kind of thing on it, and a search. The number keys press the buttons."""

from collections import Counter

from fieldcheck.keys import (
    CLOSE_KEYS,
    DOWN_KEYS,
    GO_KEYS,
    K_0,
    K_BKSP,
    K_ENTER,
    K_ESC,
    K_NUM,
    K_S,
    TYPE_KEYS,
    UP_KEYS,
    read_keys,
    scroll_keys,
    step,
)
from fieldcheck.screen import ACC, BAR, DIM, FG, H, W
from fieldcheck.ui import BUTTON_H, TYPE_MAX, first_row

ALL = ""
ROW_H = 16


def edit_query(query, key):
    """One key typed into the search box -> (query, still typing). Every letter types, the arrow keys too."""
    if key == K_ENTER:
        return query, False
    if key == K_ESC:
        return "", False
    if key == K_BKSP:
        return query[:-1], True
    if key in TYPE_KEYS and len(query) < TYPE_MAX:
        return query + TYPE_KEYS[key], True
    return query, True


class KindList:
    """What every list shares. One with its own kind of items adds kind_of, matches, open, draw_item and note."""

    title = ""
    kind_words = {}  # kind: its word on a button, in the order of the buttons
    leave_keys = ()  # run() returns True for these
    search_help = ""  # what can be typed
    example = ""  # a search to try when nothing matches
    when_empty = "No match."

    def __init__(self, ui, keys, items):
        self.ui, self.keys = ui, keys
        self.kind, self.query, self.typing, self.sel = ALL, "", False, 0
        self.hold(items)

    def hold(self, items):
        """List these from now on. The kind and the search stay as they are."""
        self.items = items
        kinds = {self.kind_of(item) for item in items}
        self.kinds = dict(enumerate((kind for kind in self.kind_words if kind in kinds), 1))  # {number key: kind}
        self.find(self.query)

    def find(self, query):
        self.query = query
        self.found = [item for item in self.items if self.matches(item, query)]  # of every kind

    def run(self):
        """Returns True for one of the leave_keys, False for back."""
        while True:
            self.draw()
            for key in read_keys(self.keys, 1.0) if self.typing else scroll_keys(self.keys, 1.0):
                if self.typing:
                    query, self.typing = edit_query(self.query, key)
                    self.find(query)
                    self.sel = 0
                elif key in self.leave_keys:
                    return True
                elif key in CLOSE_KEYS and not self.step_back():
                    return False
                else:
                    self.press(key)

    def step_back(self):
        """Undo the search, then the kind. False when there is nothing left to undo."""
        if not self.query and self.kind == ALL:
            return False
        if self.query:
            self.find("")
        else:
            self.kind = ALL
        self.sel = 0
        return True

    def press(self, key):
        rows = self.rows()
        if key == K_S and self.items:
            self.find("")
            self.typing, self.sel = True, 0
        elif key == K_0:
            self.kind, self.sel = ALL, 0
        elif K_NUM.get(key) in self.kinds:
            self.kind, self.sel = self.kinds[K_NUM[key]], 0
        elif rows and key in UP_KEYS:
            self.sel = step(self.sel, -1, len(rows))
        elif rows and key in DOWN_KEYS:
            self.sel = step(self.sel, 1, len(rows))
        elif rows and key in GO_KEYS:
            self.open(rows[self.sel])

    def rows(self):
        return [item for item in self.found if self.kind in (ALL, self.kind_of(item))]

    def draw(self):
        rows = self.rows()
        filtered = self.kind or self.query
        note = f"{len(rows)} of {len(self.items)}" if filtered else self.note()
        img, d = self.ui.frame(self.title, note, DIM)
        y = self.draw_kinds(d, 25) if self.items else 25
        if self.typing or self.query:
            y = self.draw_search(d, y)
        if not rows:
            self.draw_nothing(d, y + 8)
        fit_on = (H - 16 - y) // ROW_H
        first = first_row(self.sel, fit_on, len(rows))
        for i, item in list(enumerate(rows))[first : first + fit_on]:
            selected = i == self.sel and not self.typing
            if selected:
                d.rounded_rectangle([4, y - 1, W - 4, y + ROW_H - 2], radius=4, fill=ACC)
            self.draw_item(d, y, item, selected)
            y += ROW_H
        if self.typing:
            self.ui.footer(d, {"Esc": "Clear", "Enter": "List"}, self.search_help)
        else:
            self.ui.footer(d, {"Esc": "Back", "S": "Find", **self.more_keys(), "Enter": "Open"})
        self.ui.s.show(img)

    def draw_kinds(self, d, y):
        """A button for each kind that was found, with its key and count. Returns where the next thing goes."""
        counts = Counter(map(self.kind_of, self.found))
        buttons = [("0", f"All-{len(self.found)}")]
        buttons += [(str(number), f"{self.kind_words[kind]}-{counts[kind]}") for number, kind in self.kinds.items()]
        chosen = next((str(number) for number, kind in self.kinds.items() if kind == self.kind), "0")
        for row in self.ui.button_rows(buttons):
            self.ui.button_row(d, y, row, chosen)
            y += BUTTON_H
        return y + 1

    def draw_search(self, d, y):
        d.rounded_rectangle([4, y, W - 4, y + 16], radius=4, fill=BAR)
        text = "Find: " + self.query[-30:] + ("_" if self.typing else "")
        d.text((10, y), text, font=self.ui.s.fb[13], fill=ACC if self.typing else FG)
        return y + 19

    def draw_nothing(self, d, y):
        d.text((14, y), "No match." if self.items else self.when_empty, font=self.ui.s.fb[13], fill=FG)
        if self.items and self.example:
            d.text((14, y + 22), "Try:  " + self.example, font=self.ui.s.f[11], fill=DIM)

    def more_keys(self):
        """The keys that only this list has, as {key: what it does}."""
        return {}
