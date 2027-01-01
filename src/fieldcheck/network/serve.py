"""Hand out IPs: give a device that waits for DHCP an address, and show which device took it.

Cloud-managed gear (Verkada, Brivo, ButterflyMX, Openpath, pdk) says nothing until it gets one.
"""

import os
import time

from fieldcheck.lookup import Lookup
from fieldcheck.network.arp import arp_owners, maker_of_mac
from fieldcheck.network.dhcp import (
    LEASES,
    POOL,
    SERVE_NET,
    dhcp_servers,
    drop_serve_address,
    has_serve_address,
    other_dhcp_server,
    serve_start,
    serve_stop,
    take_serve_address,
)
from fieldcheck.network.link import LINK_UP, NET, link_state, may_borrow, routable_ip4
from fieldcheck.network.loan import nobody_has, settle_net
from fieldcheck.network.makers import brand_for, kind_for
from fieldcheck.network.probe import MAX_TESTED, look_at
from fieldcheck.network.progress import DIRECT_GO, DIRECT_STATE, ask, collect, time_left
from fieldcheck.network.report import PLUG_IN, device_lines, device_short, maker_line, totals
from fieldcheck.network.sweep import LISTEN_S
from fieldcheck.screen import BAD, SEP, WARN
from fieldcheck.shell import read

LOOK_AGAIN_S = 20  # how often to look for another DHCP server while ours is running
SECOND_SERVER = (None, "A 2nd DHCP server knocks devices offline.")


def check_dhcp_serve():
    out = hand_out_addresses()
    if has_serve_address():
        out = out + [(BAD, f"Zero still has test address {SERVE_NET}.1")]
    return out


def hand_out_addresses():
    """Hand out addresses for a moment, then test whoever took one. Refuses where a DHCP server already answers."""
    up, status = link_state()
    if not up:
        return [(BAD, f"Link: {status}"), *PLUG_IN]
    DIRECT_STATE.update(phase="check", heard=0)
    refusal = why_not()
    if refusal:
        return refusal
    owners = arp_owners(POOL)
    if owners is None:
        return [
            (BAD, "Not handing out IPs"),
            (None, "Could not check which addresses are in use."),
            (None, "Run it again"),
        ]
    in_use = {ip: min(macs) for ip, macs in owners.items() if macs}
    had_switch = NET["switch"]
    if not ask(*serve_question()):
        return [(None, "Not started: you picked No"), (None, "Nothing was handed out.")]
    if not may_borrow():
        return [(BAD, "The network changed: run it again")]
    try:
        if not take_serve_address():
            return [(BAD, "Not handing out IPs"), (None, f"Could not put {SERVE_NET}.1 on the port.")]
        if os.path.exists(LEASES):
            os.remove(LEASES)
        leases, problem = serve(had_switch, in_use)
        if leases is None:
            return [(BAD, "DHCP server didn't start")]
        if problem:
            return stopped_lines(problem, len(leases))
        settle_net()
        time_left(12 * min(MAX_TESTED, len(leases)) + 1)
        if not leases:
            return [
                (WARN, "No device asked for an address"),
                (None, "Power-cycle it while this is waiting."),
                (None, "A fixed address never asks: 4 Direct device"),
            ]
        return lease_lines(leases)
    finally:
        drop_serve_address()


def why_not():
    """Look for a DHCP server first. Returns the lines to show when we must not be one here, or []."""
    if routable_ip4():
        return [
            (BAD, "Not handing out IPs: this network has DHCP"),
            (None, f"  it gave the Zero {routable_ip4()}"),
            SECOND_SERVER,
            (None, "Use 3 Find devices here."),
        ]
    time_left(35)
    settle_net()
    server = other_dhcp_server()
    if server:
        return [(BAD, "Not handing out IPs: this network has DHCP"), (None, f"  server at {server}"), SECOND_SERVER]
    if NET["hands_off"]:
        return [(BAD, "Not handing out IPs on this network"), (None, f"  {NET['why']}")]
    if server is None or not may_borrow():
        return [
            (BAD, "Not handing out IPs"),
            (None, "Could not check for another DHCP server."),
            (None, "Run it again"),
        ]
    if not nobody_has(f"{SERVE_NET}.1"):
        return [
            (BAD, "Not handing out IPs"),
            (None, f"Something here may use {SERVE_NET}.1,"),
            (None, "the address the Zero needs for this."),
        ]
    return []


def serve_question():
    """The arguments for ask(). Always asked: this is the one check that can disturb other people's devices."""
    if NET["switch"]:
        warning = ["More than one device is on this cable.", "Any may take one until power-cycled."]
    else:
        warning = ["No address server answered here.", "Devices keep theirs until power-cycled."]
    return (
        "Hand out addresses here?",
        warning,
        ("Nothing is started.",),
        ("Gives addresses to", "devices on this cable", f"for {LISTEN_S // 60} minutes."),
    )


def serve(had_switch, in_use):
    """Run our DHCP server until time is up, Enter is pressed or this turns out to be a live network.

    Returns (leases, why it is a live network or ""), or (None, "") when the server didn't start.
    A lease is dnsmasq's line, split: [expiry, MAC, address, host name or "*", ...].
    """
    proc = serve_start(LISTEN_S + 10, in_use)
    try:
        time.sleep(1)
        if proc.poll() is not None:
            return None, ""
        DIRECT_GO.clear()
        DIRECT_STATE.update(phase="listen", heard=0)
        end, link = time.monotonic() + LISTEN_S, LINK_UP["changes"]
        time_left(LISTEN_S + 20)
        leases, servers, problem = [], [], ""

        def look_for_servers():
            servers.extend(dhcp_servers())

        lookup, next_look = None, time.monotonic()  # at once: the question may have been open for a while
        while time.monotonic() < end and not DIRECT_GO.is_set():
            time.sleep(1)
            up = link_state()[0]
            if not up or LINK_UP["changes"] != link:
                # The device is power-cycling, or the cable moved: serve again only once we know this link.
                serve_stop(proc)
                proc = None
                if not up:
                    continue
                proc = serve_again(end, had_switch, in_use)
                if proc:
                    link, next_look = LINK_UP["changes"], time.monotonic()
            problem = live_network(servers, had_switch)
            if problem:
                break
            if time.monotonic() >= next_look:  # this switch may get patched into a live network
                next_look = time.monotonic() + LOOK_AGAIN_S
                if not (lookup and lookup.is_alive()):
                    lookup = Lookup("DHCP search", look_for_servers)
            leases = [line.split() for line in read(LEASES).splitlines() if len(line.split()) >= 4]
            DIRECT_STATE["heard"] = len(leases)
        DIRECT_STATE["phase"] = "check"
    finally:
        serve_stop(proc)
    if not problem:  # a look for another server may still be going
        if lookup:
            collect(lookup, None, "a server may be missed", 30)
        problem = live_network(servers, had_switch)
    return leases, problem


def serve_again(end, had_switch, in_use):
    """The link is back: start our DHCP server again. None = this may be another network, or our address is taken."""
    settle_net()
    same_network = may_borrow() and NET["switch"] <= had_switch
    if same_network and nobody_has(f"{SERVE_NET}.1") and take_serve_address():
        return serve_start(max(1, int(end - time.monotonic()) + 10), in_use)
    return None


def live_network(servers, had_switch):
    """Why this turns out to be somebody's live network, or "". servers = the DHCP servers that answered."""
    others = [server for server in servers if server != f"{SERVE_NET}.1"]
    if routable_ip4():
        return f"it gave the Zero {routable_ip4()}"
    if NET["hands_off"]:
        return NET["why"]
    if NET["switch"] and not had_switch:
        return "the cable moved to a live switch"
    return f"server at {others[0]}" if others else ""


def stopped_lines(problem, took):
    """took = how many devices already have one of our addresses."""
    out = [(BAD, "Stopped handing out IPs: live network"), (None, f"  {problem}"), SECOND_SERVER]
    if took:
        out.append((WARN, f"{took} took an address: power-cycle {'them' if took > 1 else 'it'}"))
    return out


def lease_lines(leases):
    """The devices that took an address, the first few tested."""
    blocks = []
    for position, (_, mac, ip, host, *_) in enumerate(leases):
        maker = maker_of_mac(mac)
        name = host if host and host != "*" else maker or "Unknown device"
        brand = brand_for(f"{maker} {name}")
        kind = kind_for(brand, f"{maker} {name}")
        if position >= MAX_TESTED:
            blocks += device_short(name, {ip}, mac, brand, (), maker, kind=kind)
            continue
        web, more = look_at(ip, {ip}, brand)
        blocks += device_lines(name, {ip}, mac, brand, (), web, more + maker_line(maker, name), kind)
    out = totals(blocks)
    if len(leases) > MAX_TESTED:
        out.append((WARN, f"Only the first {MAX_TESTED} were tested"))
    # A device keeps the address after its lease has run out, until it restarts or finds another DHCP server.
    keeps_it = "It keeps this address until power-cycled"
    if len(leases) > 1:
        keeps_it = "Power-cycle to clear these addresses"
    return out + blocks + [(None, SEP), (WARN, keeps_it)]
