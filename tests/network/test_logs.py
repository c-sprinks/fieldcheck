"""Saved runs: writing, reading back, naming and searching them."""

import pytest

from fieldcheck import keys
from fieldcheck.logs import Logs, log_matches, log_name, set_log_name
from fieldcheck.network.find import find_full
from fieldcheck.network.records import KINDS
from fieldcheck.screen import OK
from fieldcheck.ui import UI

from .samples import AXIS, CAMERA, HONEYWELL_BOARD, texts


@pytest.fixture
def logs(tmp_path):
    folder = tmp_path / "saved"
    folder.mkdir()
    return Logs(str(folder), "Network", "12-23   gate", KINDS)


@pytest.fixture
def save_as(tmp_path):
    """Write a log file with a chosen name -> its path."""

    def write(name, content):
        path = tmp_path / "saved" / name
        path.write_bytes(content.encode() if isinstance(content, str) else content)
        return str(path)

    return write


def test_slash_in_a_name_does_not_make_a_folder(logs):
    path = logs.save("try-Mercury / Pro-Watch", [(None, "x")])
    assert path.endswith("-try-mercury-pro-watch.txt")
    assert [saved for saved, _, _ in logs.list()] == [path]


def test_file_name_keeps_the_dot_between_check_and_kind(logs):
    assert logs.save("Find devices · Full", []).endswith("-find-devices-·-full.txt")


def test_line_break_in_a_web_title_stays_one_row(logs):
    path = logs.save("quick", [(None, "Web\nAdministration login")])
    assert texts(logs.read(path)) == ["Web Administration login"]


def test_result_reads_back_as_it_was_shown(zero, logs):
    zero.devices = {"192.168.0.90": (CAMERA, AXIS), "192.168.1.9": (HONEYWELL_BOARD, "Honeywell")}
    result = find_full()
    assert logs.read(logs.save("find", result)) == result


def test_log_cut_off_inside_a_character_can_still_be_used(logs, save_as):
    content = "Network — Quick\n     a — b".encode()
    path = save_as("20261224-101010-quick-check.txt", content[:-4])
    assert logs.read(path) == [(None, "a \N{REPLACEMENT CHARACTER}")]
    assert set_log_name(path, "gate")
    assert log_name(path) == "gate"


def test_file_with_an_impossible_date_is_left_out(logs, save_as):
    impossible = save_as("20261399-101010-x.txt", "x")
    good = save_as("20261223-101010-ok.txt", "header\nOK   fine\n")
    assert [path for path, _, _ in logs.list()] == [good]
    assert not log_matches(impossible, "x")
    assert log_matches(good, "fine")
    assert logs.read(good) == [(OK, "fine")]


@pytest.mark.parametrize(
    "query, found",
    [("dec 26", True), ("december 26", True), ("dec 25", False), ("decoder 2", True), ("market 5", False)],
)
def test_search_reads_only_real_month_names_as_dates(logs, save_as, query, found):
    path = save_as("20261226-140000-decoder-2.txt", "Link: up\ndecoder 2\n")
    assert log_matches(path, query) is found


def test_holding_a_letter_in_the_search_types_it_once(logs, save_as, keypad, paper, monkeypatch):
    """F is also the up arrow, which repeats while it is held in a list."""
    save_as("20261226-140000-fan.txt", "header\nfan is on\n")
    save_as("20261226-150000-door.txt", "header\ndoor is open\n")
    ui, opened = UI(paper), []
    monkeypatch.setattr(ui, "results", lambda name, lines, *args, **kwargs: opened.append(name))
    keypad.tap(keys.K_S)
    keypad.hold(keys.Z_UP, 2)
    keypad.tap(keys.K_ENTER, keys.Z_RIGHT)
    keypad.tap(keys.K_ESC, keys.K_ESC, keys.K_ESC)  # out of the log, the search and the list
    logs.browse(ui, [keypad.fd])
    assert set(opened) == {"Fan"}


def test_two_runs_in_one_second_are_both_kept(logs):
    first = logs.save("Quick check", [(None, "first")], raw=["one"])
    second = logs.save("Quick check", [(None, "second")], raw=["two"])
    assert first != second
    assert "first" in open(first).read()
    assert [saved for saved, _, _ in logs.list()] == [second, first]


@pytest.fixture
def opened(logs, save_as, keypad, paper, monkeypatch):
    """Save four runs, press these keys in the list and leave -> the names of the runs that were opened."""
    for minute, check in enumerate(["quick-check", "switch-port", "find-devices-·-full", "switch-port"]):
        save_as(f"20261226-14{minute:02d}00-{check}.txt", f"header\n     run {minute}\n")

    def opened(*codes):
        ui, names = UI(paper), []
        monkeypatch.setattr(ui, "results", lambda name, lines, *args, **kwargs: names.append((name, lines[0][1])))
        keypad.tap(*codes)
        keypad.tap(*[keys.K_ESC] * 4)
        logs.browse(ui, [keypad.fd])
        return list(dict.fromkeys(names))

    return opened


@pytest.mark.parametrize(
    "number, first",
    [(1, ("Quick check", "run 0")), (2, ("Switch port", "run 3")), (3, ("Find devices · full", "run 2"))],
)
def test_number_shows_one_kind_of_run(opened, number, first):
    code = next(code for code, key in keys.K_NUM.items() if key == number)
    assert opened(code, keys.K_ENTER) == [first]


def test_date_can_be_searched_after_s(opened):
    assert opened(keys.K_S, 2, 3, keys.K_SPACE, 3, 7, keys.K_ENTER, keys.K_ENTER) == [("Switch port", "run 3")]


@pytest.mark.parametrize(
    "check, kind",
    [
        ("quick-check", "Quick"),
        ("find-devices-·-slow", "Find"),
        ("scan", "Find"),
        ("direct-device", "Direct"),
        ("hand-out-ips", "DHCP"),
        ("try-axis", "Maker"),
        ("self-assigned-cams", "Other"),
    ],
)
def test_kind_of_a_network_run(logs, check, kind):
    assert logs.kind_of(f"/saved/20261226-140000-{check}.txt") == kind
