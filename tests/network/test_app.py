"""Running a check from the screen."""

import json
import os
import re

import pytest

from fieldcheck import keys
from fieldcheck.network import app, handoff
from fieldcheck.network.app import wait_for_cable
from fieldcheck.network.link import ADDR_WAIT_S, NET, link_state
from fieldcheck.network.makers import BRANDS
from fieldcheck.network.progress import DIRECT_GO, DIRECT_STATE
from fieldcheck.network.records import LOGS
from fieldcheck.ui import UI, UP_DOWN

from .samples import AXIS, CAMERA, STP, brand, heard, texts
from .zero import wait_until

ONE_CAMERA = {"192.168.0.90": (CAMERA, AXIS)}
SEARCHES = ["Quick check", "Switch port", "Find devices", "Direct device"]
NETWORKS = pytest.mark.parametrize("lease", ["", "10.0.0.5/24"], ids=["no address", "address"])


class BecameAnotherPart(Exception):
    """os.execv doesn't come back."""


@pytest.fixture
def started(monkeypatch):
    """The program and words this process was replaced with."""
    commands = []

    def execv(program, words):
        commands.append(words)
        raise BecameAnotherPart

    monkeypatch.setattr(os, "execv", execv)
    return commands


# Waiting for the cable


def test_wrong_clock_does_not_end_the_address_wait(zero, keypad, paper):
    """The Zero's clock jumps when it gets the time from the internet."""
    link_state()
    zero.clock.epoch += 1e6
    keypad.tap(keys.K_ESC)
    assert not wait_for_cable(UI(paper), [keypad.fd], "Quick check", need_addr=True)


def test_goes_on_without_an_address_after_a_while(zero, keypad, paper):
    plugged_in = zero.clock.now
    assert wait_for_cable(UI(paper), [keypad.fd], "Quick check", need_addr=True)
    assert zero.clock.now - plugged_in >= ADDR_WAIT_S


# Questions


@NETWORKS
@pytest.mark.parametrize("dhcp_check_works", [True, False])
@pytest.mark.parametrize("search", ["Quick", "Full"])
@pytest.mark.parametrize("check", SEARCHES)
def test_searches_ask_no_questions(zero, technician, lease, dhcp_check_works, search, check):
    if lease:
        zero.lease(lease)
    zero.traffic, zero.dhcp_check_works = STP, dhcp_check_works
    technician.search = search
    technician.run(check)
    assert technician.questions == []
    assert technician.lists == (["Find devices"] if check == "Find devices" else [])


@pytest.mark.parametrize("dhcp_check_works", [True, False])
def test_maker_search_asks_no_questions(zero, technician, dhcp_check_works):
    zero.dhcp_check_works = dhcp_check_works
    technician.find_maker(brand("Axis"))
    assert technician.questions == [] and technician.lists == []


@NETWORKS
def test_nobody_is_told_or_asked_whose_network_it_is(zero, technician, lease):
    if lease:
        zero.lease(lease)
    zero.traffic = STP
    lines = [text for b in BRANDS for text in texts(b["lines"])]
    for check in [*SEARCHES, "Hand out IPs"]:
        lines += texts(technician.run(check))
    lines += texts(technician.find_maker(brand("Axis"))) + technician.hints
    for title, question, no, yes in technician.questions:
        lines += [title, *question, *no, *yes]
    assert not [line for line in lines if re.search(r"\bbench\b|customer|safe mode", line, re.I)]


# While it runs


def test_right_key_cuts_the_listening_short(zero, technician):
    def listen_until_told_to_go_on():
        DIRECT_STATE.update(phase="listen", heard=2)
        wait_until(DIRECT_GO.is_set)

    zero.while_listening = listen_until_told_to_go_on
    technician.key_while_working = lambda hint: [keys.Z_RIGHT] if hint.startswith("listening") else []
    technician.run("Find devices")
    assert "listening   heard 2" in technician.hints
    assert "Search now" in technician.enter_words


def named(name):
    return next(check for check in [*app.MENU, *app.SEARCHES] if check.name == name)


@pytest.mark.parametrize(
    "check, state, shown",
    [
        ("Find devices · Full", {"phase": "listen", "heard": 2}, ("listening   heard 2", {"Enter": "Search now"})),
        ("Direct device", {"phase": "listen", "heard": 2}, ("listening   heard 2", {"Enter": "Go on"})),
        ("Hand out IPs", {"phase": "listen", "heard": 2}, ("listening   heard 2", {"Enter": "Go on"})),
        ("Direct device", {"phase": "address"}, ("waiting for an address", {"Enter": "Skip"})),
        ("Direct device", {"phase": "check"}, ("checking what it says", {})),
        ("Direct device", {"phase": "check", "note": "searching 10.0.0.x"}, ("searching 10.0.0.x", {"Enter": "Stop"})),
        ("Find devices · Full", {"phase": "search"}, ("looking at the network", {})),
        ("Find devices · Quick", {"phase": "listen", "heard": 2}, ("asking the devices", {})),
    ],
)
def test_screen_says_what_a_check_does_and_what_enter_ends(check, state, shown):
    DIRECT_STATE.update(state)
    assert app.progress_hint(named(check)) == shown


def test_direct_device_starts_without_waiting_for_an_address(zero, technician, monkeypatch):
    """It listens for a device that starts up, which says its address only once."""
    waits = {}

    def wait_for_cable(ui, fds, name, need_addr):
        waits[name] = need_addr
        return True

    monkeypatch.setattr(app, "wait_for_cable", wait_for_cable)
    for check in ("Quick check", "Switch port", "Find devices", "Direct device", "Hand out IPs"):
        technician.run(check)
    assert [name for name, need_addr in waits.items() if not need_addr] == ["Direct device"]


# The result


@pytest.mark.parametrize("check", ["Direct device", "Hand out IPs"])
def test_without_a_cable_it_says_which_key_runs_it_again(zero, technician, check):
    zero.unplug()
    lines = texts(technician.run(check))
    assert lines == ["Link: NO LINK", "Plug the device in, then press R"]
    assert technician.results_shown[0][3]["R"] == "Redo"


def test_result_is_saved(technician, zero):
    zero.devices = ONE_CAMERA
    lines = technician.run("Find devices")
    title, _, saved, _ = technician.results_shown[0]
    assert title == "Find devices · Full"
    assert saved.startswith("saved ")
    assert [LOGS.read(path) for path, _, _ in LOGS.list()] == [lines]


def test_result_is_shown_when_it_cannot_be_saved(zero, technician, tmp_path, monkeypatch):
    (tmp_path / "in the way").touch()
    monkeypatch.setattr(LOGS, "folder", str(tmp_path / "in the way"))
    zero.lease("10.0.0.5/24")
    technician.run("Quick check")
    _, lines, saved, _ = technician.results_shown[0]
    assert "IP 10.0.0.5/24" in texts(lines)
    assert saved == "not saved"


@pytest.mark.parametrize("count, more", [(9, {}), (10, {UP_DOWN: "More"})])
def test_result_says_when_there_is_more(paper, monkeypatch, count, more):
    ui, footers = UI(paper), []
    monkeypatch.setattr(ui, "footer", lambda drawing, buttons: footers.append(buttons))
    ui.results("x", [(None, str(n)) for n in range(count)], 0, buttons={"R": "Redo"})
    assert footers == [{"Esc": "Back", "R": "Redo", **more}]


# On to Cameras


def test_v_opens_the_cameras_that_were_found(zero, technician, started):
    zero.devices = ONE_CAMERA
    technician.keys_at_result = [keys.K_V]
    with pytest.raises(BecameAnotherPart):
        technician.run("Find devices")
    with open(handoff.HANDOFF) as f:
        passed_on = json.load(f)
    assert passed_on["cams"] == [{"name": AXIS, "mac": CAMERA, "ips": ["192.168.0.90"]}]
    assert technician.notices == ["screen closed"]
    assert started[0][-1] == "cameras"


def test_what_is_known_of_the_link_goes_along(zero, technician, started):
    zero.traffic = STP
    zero.heard = {CAMERA: heard("10.20.30.5")}
    zero.owners = {"10.20.30.5": [CAMERA]}
    technician.keys_at_result = [keys.K_V]
    with pytest.raises(BecameAnotherPart):
        technician.run("Find devices")
    with open(handoff.HANDOFF) as f:
        passed_on = json.load(f)
    assert passed_on["net"] == NET
    assert passed_on["net"].keys() == {"settled", "hands_off", "why", "switch", "early"}
    assert passed_on["net"]["switch"] is True
    assert passed_on["link"] == str(zero.link_changes)


@pytest.mark.parametrize("check", ["Find devices", "Direct device"])
@pytest.mark.parametrize("devices", [{}, {"192.168.0.20": ("00:11:22:00:00:01", "Dell Inc.")}])
def test_v_does_nothing_without_a_camera(zero, technician, started, check, devices):
    zero.devices = devices
    handoff.CAMS.append({"name": "from the last run", "mac": "", "ips": ["1.2.3.4"]})
    technician.keys_at_result = [keys.K_V]
    technician.run(check)
    assert "V" not in technician.results_shown[0][3]
    assert not started
    assert not os.path.exists(handoff.HANDOFF)


def test_result_offers_every_key_that_works(zero, technician):
    zero.devices = ONE_CAMERA
    technician.run("Find devices")
    assert technician.results_shown[0][3] == {"V": "Video", "N": "Name", "R": "Redo"}


def test_find_devices_asks_again_which_search_to_run(zero, technician):
    technician.keys_at_result = [keys.K_R]
    technician.run("Find devices")
    assert technician.lists == ["Find devices", "Find devices"]
    assert len(LOGS.list()) == 2


def test_only_r_runs_a_check_again(zero, technician):
    technician.keys_at_result = [keys.K_ENTER, keys.Z_RIGHT]
    technician.run("Quick check")
    assert len(technician.hints) > 1
    names = [title for title, *_ in technician.results_shown]
    assert set(names) == {"Quick check"}
    assert len(LOGS.list()) == 1
