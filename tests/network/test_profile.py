"""The wired port's temporary NetworkManager profile."""

import pytest

from fieldcheck.network import profile

ETHERNET = "uuid-1:802-3-ethernet\nuuid-2:802-11-wireless\n"


@pytest.fixture
def commands(monkeypatch):
    """Records every nmcli call. Set `profile_values` to what an existing wired profile looks like."""

    class Commands(list):
        profile_values = "\n0\n-1\n"
        add_works = True

    calls = Commands()

    def nmcli(*words):
        calls.append(words)
        if words[-2:] == ("connection", "show"):
            return True, ETHERNET
        if words[0] == "-g":
            return True, calls.profile_values
        return calls.add_works, ""

    monkeypatch.setattr(profile, "nmcli", nmcli)
    monkeypatch.setattr(profile, "link_state", lambda: (True, "100M"))
    return calls


def test_adds_a_profile_that_is_gone_after_a_restart(commands):
    assert profile.prepare_port() == ""
    add = next(words for words in commands if "add" in words)
    assert add[add.index("save") + 1] == "no"
    assert add[add.index("ipv4.link-local") + 1] == "fallback"
    assert int(add[add.index("ipv4.route-metric") + 1]) > profile.WIFI_METRIC


def test_brings_it_up_when_a_cable_is_in(commands):
    profile.prepare_port()
    assert "up" in commands[-1]


def test_does_not_bring_it_up_without_a_cable(commands, monkeypatch):
    monkeypatch.setattr(profile, "link_state", lambda: (False, "no link"))
    profile.prepare_port()
    assert not any("up" in words for words in commands)


@pytest.mark.parametrize("values", ["\n4\n700\n", f"{profile.IFACE}\n3\n700\n"])
def test_leaves_a_suitable_profile_alone(commands, values):
    commands.profile_values = values
    assert profile.prepare_port() == ""
    assert not any("add" in words for words in commands)


@pytest.mark.parametrize("values", ["usb0\n4\n700\n", "\n4\n100\n", "\n4\n-1\n", ""])
def test_other_profiles_do_not_count(commands, values):
    commands.profile_values = values
    profile.prepare_port()
    assert any("add" in words for words in commands)


def test_says_so_when_it_is_not_allowed(commands):
    commands.add_works = False
    assert "Could not set up the wired port" in profile.prepare_port()
    assert not any("up" in words for words in commands)


def test_missing_nmcli_is_not_an_error(monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError("nmcli")

    monkeypatch.setattr("subprocess.run", missing)
    assert profile.nmcli("general") == (False, "")


class FakeUI:
    title = "Cameras"

    def __init__(self):
        self.shown = []

    def working(self, name, tick, hint):
        self.shown.append((name, hint))

    def notice(self, keys, text):
        self.shown.append(text)


@pytest.mark.parametrize("add_works, notices", [(True, 0), (False, 1)])
def test_only_a_failure_needs_a_key_press(commands, add_works, notices):
    commands.add_works = add_works
    ui = FakeUI()
    profile.prepare_on_screen(ui, [])
    assert ui.shown[0] == ("Cameras", "Setting up the wired port")
    assert len(ui.shown) == 1 + notices
