"""The devices of a result as a list, one line each."""

from fieldcheck.keys import CLOSE_KEYS, K_R, TYPE_KEYS, scroll_keys
from fieldcheck.kind_list import KindList
from fieldcheck.network.devices import matches, split_result
from fieldcheck.screen import DIM, FG, WARN, WHITE, W, fit
from fieldcheck.ui import scrolled

LIST_FROM = 4  # fewer devices fit on a page or two with all their details


def show_lines(ui, keys, title, lines, saved=""):
    """Show lines until back is pressed. saved = the note in the title bar."""
    top = 0
    while True:
        ui.results(title, lines, top, saved)
        for key in scroll_keys(keys, 1.0):
            if key in CLOSE_KEYS:
                return
            top = scrolled(top, key, len(lines))


def needs_list(lines):
    return len(split_result(lines)[0]) >= LIST_FROM


class DeviceList(KindList):
    """Shows a result until it is left.

    saved = when it was saved. actions = {key: (its word on the button, what it does)}; what it does may
    return a new title.
    """

    kind_words = {
        "Cameras": "Cam",
        "Access control": "Access",
        "Intercom / paging": "Intercom",
        "Power / fire / intrusion": "Power",
        "Network gear": "Net",
        "Wireless links": "Wireless",
        "Servers / PCs": "PC",
        "Other": "Other",
    }
    search_help = "name, IP, maker or MAC"

    def __init__(self, ui, keys, title, lines, saved, actions, can_rerun=False):
        self.title, self.saved, self.actions = title, saved, actions
        self.leave_keys = (K_R,) if can_rerun else ()
        self.devices, self.summary = split_result(lines)
        self.longest_address = max(map(self.address, self.devices), key=len)
        super().__init__(ui, keys, self.devices)

    def kind_of(self, device):
        return device.kind

    def matches(self, device, query):
        return matches(device, query)

    def note(self):
        return self.saved

    def rows(self):
        """The whole list starts with None, the line that opens the summary."""
        rows = super().rows()
        return rows if self.kind or self.query else [None, *rows]

    def press(self, key):
        if key in self.actions:
            self.title = self.actions[key][1]() or self.title
        else:
            super().press(key)

    def open(self, device):
        """One device's lines, or the summary's."""
        title, lines = (device.name, device.lines[1:]) if device else ("Summary", self.summary)
        show_lines(self.ui, self.keys, title, lines)

    def draw_item(self, d, y, device, selected):
        font = self.ui.s.f[11]
        if device is None:
            warning = next((text for status, text in self.summary if status == WARN), "")
            colour = WHITE if selected else WARN if warning else DIM
            d.text((10, y), fit(d, warning or "Summary of this search", font, W - 20), font=font, fill=colour)
            return
        colour = WHITE if selected else WARN if device.warned else FG
        address_w = d.textlength(self.longest_address, font=font) + 10
        d.text((10, y), self.address(device), font=font, fill=WHITE if selected else DIM)
        d.text((10 + address_w, y), fit(d, device.name, font, W - 20 - address_w), font=font, fill=colour)

    @staticmethod
    def address(device):
        return device.ips[0] if device.ips else "no IPv4"

    def more_keys(self):
        own = {TYPE_KEYS[key].upper(): word for key, (word, _) in self.actions.items()}
        return own | ({"R": "Redo"} if self.leave_keys else {})
