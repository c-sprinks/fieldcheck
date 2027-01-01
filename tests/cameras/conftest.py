"""Fixtures the camera tests share. Nothing here touches a real network port."""

import pytest

from fieldcheck.cameras import cable as cable_module
from fieldcheck.cameras import finder, handoff, search, way
from fieldcheck.cameras import worker as worker_module
from fieldcheck.network import link, sweep

from .samples import ON_THIS_CABLE


@pytest.fixture
def lease(monkeypatch):
    """Call it with an address to be on a network that gave us that one. Until then: none."""

    def give(address):
        for module in (cable_module, finder, way, link, sweep):
            monkeypatch.setattr(module, "routable_ip4", lambda: address)

    give("")
    return give


@pytest.fixture
def cable(monkeypatch):
    """A cable that is plugged in and stays put."""
    for module in (cable_module, sweep):
        monkeypatch.setattr(module, "link_state", lambda: (True, "100 Mb"))
    monkeypatch.setitem(link.LINK_UP, "at", 1.0)
    monkeypatch.setitem(link.LINK_UP, "changes", ON_THIS_CABLE.link_changes)
    for name in link.NET:
        monkeypatch.setitem(link.NET, name, "" if name == "why" else False)


@pytest.fixture
def owners(monkeypatch):
    """{address: the MACs that answer there now}. Nobody does until a test says so."""
    owners = {}
    monkeypatch.setattr(finder, "arp_owners", lambda ips, now=False: {ip: owners.get(ip, set()) for ip in ips})
    return owners


@pytest.fixture
def worker(monkeypatch, cable, lease, owners, tmp_path):
    """The camera thread, stepped by hand. Every camera can be reached and the video always starts."""
    monkeypatch.setattr(handoff, "HANDOFF", str(tmp_path / "none.json"))
    monkeypatch.setattr(search, "clean_up", lambda: None)
    monkeypatch.setattr(worker_module, "axis_login", lambda url: "password already set")
    worker = worker_module.CameraWorker(lambda *words: None)
    monkeypatch.setattr(worker.port, "take", lambda: True)
    monkeypatch.setattr(worker.way, "ready", lambda ip: True)
    monkeypatch.setattr(worker.way, "open", lambda ip, taken=(): "")
    monkeypatch.setattr(worker.way, "close", lambda for_good=False: None)
    monkeypatch.setattr(worker.video, "start", lambda uri, user, password: True)
    worker.cable = ON_THIS_CABLE
    return worker
