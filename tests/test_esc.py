"""A tap on Esc goes back to the front page. The countdown to leave the app is only for somebody who holds it."""

from types import SimpleNamespace

import pytest

from fieldcheck import keys, screen
from fieldcheck.cameras import app as cameras
from fieldcheck.network import app as network


class PretendScreen:
    def __init__(self):
        screen.load_fonts(self)
        self.pin = self.f[13]

    def show(self, picture):
        pass

    def close(self):
        pass


@pytest.fixture
def hold_esc(monkeypatch):
    """hold_esc(part, seconds) presses Esc in a part's menu -> (it went back to the front page, countdowns shown)"""
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(keys, "time", SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(keys, "KEY_DOWN", {})

    def hold(part, seconds):
        countdowns, fronts = [], []
        let_go_at = clock.now + seconds

        def read_keys(fds, timeout):
            if clock.now >= let_go_at:
                keys.KEY_DOWN.clear()
                return []
            first = keys.K_ESC not in keys.KEY_DOWN
            keys.KEY_DOWN.setdefault(keys.K_ESC, clock.now)
            clock.now += min(timeout, 0.05)
            return [keys.K_ESC] if first else []

        monkeypatch.setattr(part, "Screen", PretendScreen)
        monkeypatch.setattr(part, "open_keys", list)
        monkeypatch.setattr(part, "prepare_on_screen", lambda ui, fds: None)
        monkeypatch.setattr(part, "read_keys", read_keys)
        monkeypatch.setattr("fieldcheck.ui.UI.leaving", lambda ui, held: countdowns.append(held))
        if part is cameras:
            monkeypatch.setattr(cameras.CamUI, "home", lambda ui, net: None)
            net = SimpleNamespace(door=SimpleNamespace(connected=lambda: 0))
            fronts.append(cameras.run_screen(net))
        else:
            monkeypatch.setattr(network, "link_state", lambda: (True, "100 Mb full"))
            monkeypatch.setattr(network, "go_front", fronts.append)
            network.menu_loop()
        return any(front is not False for front in fronts), countdowns

    return hold


@pytest.mark.parametrize("part", [network, cameras])
def test_tap_goes_back_without_a_countdown(hold_esc, part):
    assert hold_esc(part, 0.3) == (True, [])


@pytest.mark.parametrize("part", [network, cameras])
def test_hold_counts_down_and_leaves(hold_esc, part):
    went_back, countdowns = hold_esc(part, 5)
    assert not went_back
    assert countdowns[0] == pytest.approx(keys.HOLD_SHOWS_S, abs=0.1)
    assert countdowns[-1] == pytest.approx(keys.EXIT_HOLD_S, abs=0.1)
