"""Which addresses are sent over the camera cable."""

import pytest

from fieldcheck.cameras import way


@pytest.fixture
def commands(monkeypatch, lease):
    """Every shell command, on a Zero with a gateway and a name server on Wi-Fi."""
    commands = []

    def sh(command, *args):
        commands.append(command)
        return "default via 192.168.1.254 dev wlan0 metric 600" if "show default" in command else ""

    monkeypatch.setattr(way, "sh", sh)
    monkeypatch.setattr(way, "read", lambda path, default="": "nameserver 9.9.9.9\n")
    return commands


@pytest.mark.parametrize("ip", ["192.168.1.254", "9.9.9.9"])
def test_own_gateway_and_name_server_are_not_routed_over_the_cable(commands, ip):
    assert "needs on Wi-Fi" in way.Way().open(ip)
    assert not any("route replace" in command for command in commands)


def test_camera_on_the_leased_network_gets_one_host_route(commands, lease):
    lease("10.1.1.20/24")
    assert way.Way().open("10.1.1.60") == ""
    assert commands[-1] == (f"ip route replace 10.1.1.60/32 dev {way.IFACE} src 10.1.1.20 scope link {way.MARK} 2>&1")


@pytest.mark.parametrize(
    "route, replaced",
    [
        ("10.1.1.60 via 192.168.1.9 dev wlan0", False),
        ("10.1.1.60 dev wlan0 proto dhcp scope link metric 600", True),
        (f"10.1.1.60 dev {way.IFACE} {way.MARK} scope link", True),
    ],
    ids=["would be lost", "stays beside ours", "left by a killed run"],
)
def test_a_route_of_somebody_else_is_never_replaced(monkeypatch, commands, lease, route, replaced):
    lease("10.1.1.20/24")
    plain_sh = way.sh
    monkeypatch.setattr(way, "sh", lambda command, *args: route if "show 10.1.1.60" in command else plain_sh(command))
    problem = way.Way().open("10.1.1.60")
    assert any("route replace" in command for command in commands) is replaced
    assert ("another route" in problem) is not replaced


def test_only_our_own_route_is_taken_away(monkeypatch, commands, lease):
    lease("10.1.1.20/24")
    removed = []
    monkeypatch.setattr(way.subprocess, "run", lambda words, **_: removed.append(" ".join(words)))
    opened = way.Way()
    opened.open("10.1.1.60")
    opened.close()
    assert removed == [f"ip route del 10.1.1.60/32 dev {way.IFACE} {way.MARK}"]
