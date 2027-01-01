"""The list of devices on the screen."""

import pytest

from fieldcheck import keys, screen
from fieldcheck.network import app
from fieldcheck.network.device_list import DeviceList, needs_list
from fieldcheck.network.records import LOGS, keep_log
from fieldcheck.network.report import KIND_WORD, device_short, totals
from fieldcheck.screen import WARN
from fieldcheck.ui import UI

from .samples import AXIS

NO_BRAND = {"name": "", "group": "", "try": ""}
K_1, K_2, K_3, K_4, K_9 = 2, 3, 4, 5, 10
LETTERS = {letter: code for code, letter in keys.TYPE_KEYS.items()}


def device(name, ip, kind="Cameras"):
    return device_short(name, {ip}, "ac:cc:8e:01:02:03", NO_BRAND, (), kind=kind)


def result(*blocks):
    lines = [line for block in blocks for line in block]
    return totals(lines) + [(WARN, "Heard, not searched: 192.168.1.x")] + lines


FIVE = result(
    device("dome", "10.0.0.1"),
    device("bullet", "10.0.0.2"),
    device("panel", "10.0.0.3", "Access control"),
    device("switch", "10.0.0.4", "Network gear"),
    device("other camera", "10.0.0.241"),
)


class Watched(DeviceList):
    """Keeps what was on the list each time that changed, and what was opened."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.seen, self.opened = [], []

    def draw(self):
        super().draw()
        rows = [row.name if row else "summary" for row in self.rows()]
        if not self.seen or rows != self.seen[-1]:
            self.seen.append(rows)

    def open(self, device):
        self.opened.append(device.name if device else "summary")
        super().open(device)


@pytest.fixture
def show(zero, keypad, paper):
    """Open a list, press these keys and leave."""

    def show(lines, *codes, actions=None, can_rerun=False):
        listed = Watched(UI(paper), [keypad.fd], "Find devices", lines, "saved 3:52 PM", actions or {}, can_rerun)
        keypad.tap(*codes)
        listed.returned = listed.run()
        return listed

    return show


def test_few_devices_are_shown_with_all_their_details():
    assert not needs_list(result(device("a", "10.0.0.1"), device("b", "10.0.0.2"), device("c", "10.0.0.3")))
    assert needs_list(FIVE)


def test_the_whole_list_starts_with_the_summary(show):
    assert show(FIVE, keys.K_ESC).seen[-1] == ["summary", "dome", "bullet", "panel", "switch", "other camera"]


def test_devices_are_listed_with_their_whole_address(show):
    listed = show(FIVE, keys.K_ESC)
    assert [listed.address(row) for row in listed.devices][:2] == ["10.0.0.1", "10.0.0.2"]


def test_number_shows_one_kind_and_zero_shows_all(show):
    seen = show(FIVE, K_1, K_2, K_3, keys.K_0, keys.K_ESC).seen
    assert seen[1:] == [["dome", "bullet", "other camera"], ["panel"], ["switch"], seen[0]]


def test_number_without_a_kind_changes_nothing(show):
    assert len(show(FIVE, K_4, K_9, keys.K_ESC).seen) == 1


def test_kinds_that_were_found_are_numbered_without_gaps(show):
    assert show(FIVE, keys.K_ESC).kinds == {1: "Cameras", 2: "Access control", 3: "Network gear"}


def test_a_search_does_not_renumber_the_kinds(show):
    seen = show(FIVE, keys.K_S, LETTERS["w"], keys.K_ENTER, K_3, keys.K_ESC, keys.K_ESC, keys.K_ESC).seen
    assert ["switch"] in seen


def test_search_narrows_with_every_letter(show):
    typed = [LETTERS[c] for c in "ome"]
    seen = show(FIVE, keys.K_S, *typed, keys.K_ENTER, keys.K_ESC, keys.K_ESC).seen
    assert seen[1:3] == [["dome", "panel", "switch", "other camera"], ["dome"]]


def test_search_looks_only_at_the_kind_on_the_screen(show):
    typed = [LETTERS[c] for c in "0 24"]
    listed = show(FIVE, K_1, keys.K_S, *typed, keys.K_ENTER, keys.K_ESC, keys.K_ESC, keys.K_ESC)
    assert listed.seen[-3] == ["other camera"]


def test_number_picks_a_kind_from_what_was_found(show):
    seen = show(FIVE, keys.K_S, LETTERS["l"], keys.K_ENTER, K_1, K_2, keys.K_ESC, keys.K_ESC, keys.K_ESC).seen
    assert seen[1:4] == [["bullet", "panel"], ["bullet"], ["panel"]]


def test_arrow_letters_type_in_a_search(show):
    assert show(FIVE, keys.K_S, LETTERS["x"], keys.K_ENTER, keys.K_ESC, keys.K_ESC).seen[-2] == []


def test_back_undoes_the_search_then_the_kind_then_leaves(show):
    listed = show(FIVE, K_1, keys.K_S, LETTERS["d"], keys.K_ENTER, keys.K_ESC, keys.K_ESC, keys.K_ESC)
    assert listed.seen[-3:] == [["dome"], ["dome", "bullet", "other camera"], listed.seen[0]]
    assert listed.returned is False


def test_enter_opens_the_device_it_is_on(show):
    listed = show(FIVE, K_1, keys.K_DOWN, keys.K_ENTER, keys.K_ESC, keys.K_ESC, keys.K_ESC)
    assert listed.opened == ["bullet"]


def test_enter_on_an_empty_list_does_nothing(show):
    listed = show(FIVE, keys.K_S, LETTERS["z"], keys.K_ENTER, keys.K_ENTER, keys.K_ESC, keys.K_ESC)
    assert listed.opened == []


def test_right_arrow_opens_and_never_starts_the_search_again(show):
    listed = show(FIVE, keys.Z_RIGHT, keys.K_ESC, keys.K_ESC, can_rerun=True)
    assert listed.opened == ["summary"] and listed.returned is False


def test_r_runs_the_check_again_only_where_that_is_possible(show):
    assert show(FIVE, keys.K_R, can_rerun=True).returned is True
    assert show(FIVE, keys.K_R, keys.K_ESC).returned is False


def test_a_new_name_becomes_the_title(show):
    listed = show(FIVE, keys.K_N, keys.K_ESC, actions={keys.K_N: ("Name", lambda: "gate 4")})
    assert listed.title == "gate 4"


def test_an_action_without_a_name_keeps_the_title(show):
    listed = show(FIVE, keys.K_V, keys.K_ESC, actions={keys.K_V: ("Video", lambda: None)})
    assert listed.title == "Find devices"


def test_every_kind_with_hundreds_of_devices_still_shows_devices(show, paper):
    many = [device(f"{kind} {n}", f"10.0.{i}.{n}", kind) for i, kind in enumerate(KIND_WORD) for n in range(1, 151)]
    listed = show(result(*many), keys.K_S, LETTERS["1"], keys.K_ENTER, keys.K_ESC, keys.K_ESC)
    assert len(listed.devices) == 150 * len(KIND_WORD)
    assert all(picture.size == (screen.W, screen.H) for picture in paper.pictures)


@pytest.mark.parametrize(
    "typing, buttons",
    [
        (True, ["Esc.Clear", "Enter.List"]),
        (False, ["Esc.Back", "S.Find", "V.Video", "N.Name", "R.Redo", "Enter.Open"]),
    ],
)
def test_every_button_fits_on_one_line(paper, monkeypatch, typing, buttons):
    """The shared fixture fails when two of them overlap or one goes past the edge."""
    ui, drawn = UI(paper), []
    draw_button = ui.button

    def button(d, x, y, width, key, words, **kwargs):
        drawn.append((y, x, f"{key}.{words}"))
        draw_button(d, x, y, width, key, words, **kwargs)

    monkeypatch.setattr(ui, "button", button)
    actions = {keys.K_V: ("Video", None), keys.K_N: ("Name", None)}
    listed = DeviceList(ui, [], "", FIVE, "", actions, can_rerun=True)
    listed.typing = typing
    listed.draw()
    bottom = max(y for y, _, _ in drawn)
    assert [text for y, _, text in sorted(drawn) if y == bottom] == buttons
    assert not {text for y, _, text in drawn if y != bottom} & set(buttons)


def test_check_with_many_devices_opens_the_list(zero, keypad, paper, monkeypatch):
    zero.devices = {f"192.168.0.{n}": (f"ac:cc:8e:00:00:{n:02x}", AXIS) for n in range(90, 96)}
    monkeypatch.setattr(app, "wait_for_cable", lambda *args: True)
    monkeypatch.setattr(app, "run_with_progress", lambda ui, fds, check: check.run())
    shown = []
    monkeypatch.setattr(app.DeviceList, "run", lambda self: shown.append(self))
    app.run_check(UI(paper), [keypad.fd], app.SEARCHES[1])
    assert len(shown[0].devices) == 6
    assert [words for words, _ in shown[0].actions.values()] == ["Video", "Name"]


def test_saved_run_opens_as_the_same_list(zero, keypad, paper):
    path = keep_log("Find devices", FIVE)
    run = LOGS.list()[0]
    keypad.tap(K_2, keys.K_ESC, keys.K_ESC)
    assert LOGS.open_run(UI(paper), [keypad.fd], [run], run) == [run]
    listed = DeviceList(UI(paper), [], "", LOGS.read(path), "", {})
    assert listed.devices == DeviceList(UI(paper), [], "", FIVE, "", {}).devices
