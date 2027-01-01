import random
from types import SimpleNamespace

import pytest

from fieldcheck import keys, screen, shell
from fieldcheck.network import arp, handoff, link, loan, progress, run, wire

from .zero import Keypad, Technician, Wire, Zero

SHARED = (
    link.LINK_UP,
    link.NET,
    progress.ASK,
    progress.DIRECT_STATE,
    arp.ARP_LAST,
    keys.KEY_DOWN,
    keys.REPEAT,
    run.RUNNING,
)
AT_START = [dict(state) for state in SHARED]


def reset_shared_state():
    loan.LOAN.gone.set()  # ends its listening thread
    loan.LOAN.__init__()
    for state, at_start in zip(SHARED, AT_START, strict=True):
        state.clear()
        state.update(at_start)
    for collected in (handoff.CAMS, progress.BROKEN, wire.RAW, shell.KIDS):
        collected.clear()
    for event in (progress.DIRECT_GO, shell.DYING):
        event.clear()


@pytest.fixture(autouse=True)
def fresh_state():
    """The package keeps what it knows about the link in module-level objects."""
    reset_shared_state()
    yield
    reset_shared_state()


@pytest.fixture
def zero(monkeypatch, tmp_path):
    return Zero(monkeypatch, tmp_path)


@pytest.fixture
def technician(zero):
    return Technician(zero)


@pytest.fixture
def arp_wire(zero, monkeypatch):
    """The app's own ARP code on a pretend socket. Its random waits take their middle value."""
    pretend = Wire(zero.clock)
    monkeypatch.setattr(random, "uniform", lambda low, high: (low + high) / 2)
    zero.replace(arp, "arp_socket", lambda: pretend)
    zero.replace(arp, "select", SimpleNamespace(select=pretend.select))
    zero.use_real(arp, "arp_owners")
    zero.use_real(loan, "nobody_has")
    return pretend


@pytest.fixture
def broken_arp(zero):
    """The app's own arp_owners, on a port where no ARP socket opens."""

    def no_socket():
        raise PermissionError

    zero.replace(arp, "arp_socket", no_socket)
    zero.use_real(arp, "arp_owners")


@pytest.fixture
def keypad(zero):
    pretend = Keypad(zero.clock)
    zero.replace(keys, "select", SimpleNamespace(select=pretend.select))
    yield pretend
    pretend.close()


@pytest.fixture
def paper():
    """A screen that keeps its pictures, with the real fonts."""
    pictures = []
    scr = SimpleNamespace(pictures=pictures, show=pictures.append)
    screen.load_fonts(scr)
    return scr
