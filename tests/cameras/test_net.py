"""The phone page's listeners: one on each side a phone can come from."""

import pytest

from fieldcheck.cameras import app


class FakeListener:
    refused = ()

    def __init__(self, device, address, net):
        if device in self.refused:
            raise OSError(98, "Address already in use")
        self.server_address = (address, 8080)

    def serve_forever(self):
        pass

    def leave(self):
        pass


@pytest.fixture
def net(monkeypatch):
    monkeypatch.setattr(app, "Listener", FakeListener)
    monkeypatch.setattr(app, "log", lambda *words: None)
    net = app.Net(None, None)
    net.addr = dict.fromkeys(app.SIDES, "192.168.1.20")
    return net


@pytest.mark.parametrize("refused", app.SIDES)
def test_problem_stays_when_only_the_other_side_opens(net, monkeypatch, refused):
    monkeypatch.setattr(FakeListener, "refused", (refused,))
    net.listen()
    assert refused in net.problem


def test_problem_goes_away_with_the_address(net, monkeypatch):
    refused = app.SIDES[0]
    monkeypatch.setattr(FakeListener, "refused", (refused,))
    net.listen()
    del net.addr[refused]
    net.listen()
    assert net.problem == ""


def test_problem_is_logged_once_while_it_lasts_and_again_when_it_comes_back(net, monkeypatch):
    logged = []
    monkeypatch.setattr(app, "log", lambda *words: logged.append(words[0]))
    refused = app.SIDES[0]
    monkeypatch.setattr(FakeListener, "refused", (refused,))
    net.listen()
    net.listen()
    assert len([line for line in logged if "can't open" in line]) == 1
    monkeypatch.setattr(FakeListener, "refused", ())
    net.listen()
    net.servers.clear()
    monkeypatch.setattr(FakeListener, "refused", (refused,))
    net.listen()
    assert len([line for line in logged if "can't open" in line]) == 2
