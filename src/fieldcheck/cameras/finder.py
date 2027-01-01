"""Find the cameras on the cable: by ONVIF, by the name they announce, and by asking every address."""

import dataclasses
import enum
import ipaddress
import socket
from typing import NamedTuple

from fieldcheck.cameras.camera import Camera
from fieldcheck.lookup import Lookup
from fieldcheck.network.arp import arp_owners, maker_of_mac
from fieldcheck.network.discovery import onvif_probe
from fieldcheck.network.link import routable_ip4
from fieldcheck.network.makers import CAMERA_MAKERS
from fieldcheck.network.mdns import mdns_devices
from fieldcheck.network.progress import DIRECT_GO, time_left
from fieldcheck.network.sweep import Pace, heard_nets, listen_for_devices, slow_search

# 7 a second: the picture grid and the logins share the 10 a second a customer's switch may allow.
PACE = Pace("--interval=143 --retry=1", net_s=39, listen_s=60)
FIRST_LISTEN_S = 15  # enough to hear which range is in use, so it is asked before the factory ranges
LOOKUP_WAIT_S = 20


class Sweep(enum.Enum):
    """Which addresses a search asks, slowly, for cameras that announce nothing."""

    NONE = enum.auto()
    COMMON = enum.auto()  # listens briefly when there is no camera yet, and skips the less usual ranges once there is
    FULL = enum.auto()  # the user asked for more: listens for a minute first, then asks every factory range


class SearchResult(NamedTuple):
    cameras: list  # each camera once
    is_complete: bool  # False = part of the search broke, so no camera doesn't mean that there is none


def find(
    sweep=Sweep.NONE,
    known_ips=(),
    is_wanted=lambda: True,
    on_cameras=lambda cameras: None,
    on_silent=lambda count: None,
):
    """Ask who is there, then every address of the sweep -> SearchResult

    known_ips = addresses of cameras we have. is_wanted() = is it still the same cable? on_cameras(cameras) is called
    after each range. on_silent(count) is called after listening, with how many cameras were heard but don't answer.
    """
    onvif, announced, is_complete = ask_everyone()
    cameras = [
        Camera(name=name.split(" · ")[0].strip(), mac=mac or "", ips=list(ips), maker=maker_or_none(mac))
        for name, mac, ips in announced
        if is_camera(f"{name} {maker_or_none(mac)}") or any(ip in onvif for ip in ips)
    ]
    owners = arp_owners(list(onvif)) or {}  # two owners = two cameras on one address
    for ip, (name, hardware) in onvif.items():
        label = (name if not hardware or hardware.lower() in name.lower() else f"{name} {hardware}").strip()
        for mac in sorted(owners.get(ip) or {""}):
            add_answer(cameras, ip, mac, label)
    # After the cable moved, a search would go on into the next network and hold up the one there.
    if sweep is not Sweep.NONE and is_wanted():
        search_addresses(cameras, sweep, known_ips, is_wanted, on_cameras, on_silent)
    return SearchResult(choose_addresses(cameras), is_complete)


def ask_everyone():
    """Ask by ONVIF and by mDNS at the same time -> (ONVIF answers, announced names, both lookups worked)"""
    onvif_lookup = Lookup("cameras by ONVIF", onvif_probe, 3)
    mdns_lookup = Lookup("cameras by mDNS", mdns_devices, 5)
    onvif = onvif_lookup.result(None, LOOKUP_WAIT_S)
    announced = mdns_lookup.result(None, LOOKUP_WAIT_S)
    return onvif or {}, announced or [], onvif is not None and announced is not None


def is_camera(text):
    return any(maker in text.lower() for maker in CAMERA_MAKERS)


def maker_or_none(mac):
    """The maker of a MAC, "" when that or the whole MAC isn't known."""
    return maker_of_mac(mac) if mac and "?" not in mac else ""


def add_answer(cameras, ip, mac, name=""):
    """Add one answer to the camera it belongs to, or as a new one. Without a MAC the address has to do."""
    for camera in cameras:
        if (mac and camera.mac == mac) or (ip in camera.ips and not (mac and camera.mac)):
            break
    else:
        camera = Camera(mac=mac, maker=maker_or_none(mac))
        cameras.append(camera)
    if ip not in camera.ips:
        camera.ips.append(ip)
    camera.mac = camera.mac or mac
    camera.name = name or camera.name


def search_addresses(cameras, sweep, known_ips, is_wanted, on_cameras, on_silent):
    """Ask every address, and add the cameras that answer to cameras."""
    known = [*known_ips, *(ip for camera in cameras for ip in camera.ips)]

    def report():
        """Hand over copies: the search goes on with its own."""
        on_cameras(choose_addresses([dataclasses.replace(camera, ips=list(camera.ips)) for camera in cameras]))

    def enough(heard, asked):
        if sweep is Sweep.COMMON:
            return bool(known or quiet_cameras(heard + asked))
        for ip, mac in quiet_cameras(asked):
            add_answer(cameras, ip, mac)
        report()
        return not is_wanted()

    report()  # the cameras we have don't wait for the search
    heard = {}
    if sweep is Sweep.FULL or not known:
        heard = hear_cameras(cameras, PACE.listen_s if sweep is Sweep.FULL else FIRST_LISTEN_S, on_silent)
        report()
        if not is_wanted():
            return
    _, asked, _ = slow_search(answered=lambda: known, enough=enough, heard=heard, pace=PACE)
    for ip, mac in quiet_cameras(asked):
        add_answer(cameras, ip, mac)


def hear_cameras(cameras, seconds, on_silent):
    """Listen, ask the cameras we heard, and add those that answer to cameras -> what listen_for_devices() heard"""
    DIRECT_GO.clear()
    time_left(seconds)
    heard = listen_for_devices(seconds)
    heard_cameras = quiet_cameras(heard_nets(heard)[0])
    owners = arp_owners([ip for ip, _ in heard_cameras])
    silent_count = 0
    for ip, mac in heard_cameras:
        # When nothing could be asked, or this one is outside our own network, it gets the benefit of the doubt.
        if owners is None or owners.get(ip, True):
            add_answer(cameras, ip, mac)
        else:
            silent_count += 1
    on_silent(silent_count)
    return heard


def quiet_cameras(rows):
    """The cameras among the rows of an address search, by the maker of their MAC or by name -> [(ip, mac)]"""
    return [
        (ip, mac.lower())
        for ip, mac, _, name in rows
        if is_camera(f"{maker_of_mac(mac.lower())} {name}") and not ip.startswith("0.")
    ]


def choose_addresses(cameras):
    """Choose the address to reach each camera by: one on our own network first, a self-assigned one last, and one that
    two cameras share only when there is nothing else."""
    lease = routable_ip4()

    def is_outside(ip):
        return not (lease and ipaddress.ip_address(ip) in ipaddress.ip_interface(lease).network)

    for camera in cameras:
        shared = {ip for ip in camera.ips for other in cameras if other is not camera and ip in other.ips}
        camera.ip = min(camera.ips, key=lambda ip: (ip in shared, is_outside(ip), ip.startswith("169.254."), ip))
        camera.set_shares_address(camera.ip in shared)
        camera.name = camera.name or camera.maker or "Camera"
    return sorted(cameras, key=lambda camera: (socket.inet_aton(camera.ip), camera.mac))


def is_address_shared(ip):
    """Do two cameras answer on this address? None = it could not be asked."""
    owners = arp_owners([ip], now=True)
    return None if owners is None else len(owners.get(ip, ())) > 1


def has_moved(camera, found):
    """Is this the camera we have, on another address, and gone from the old one? It may well have several."""
    if not camera.mac or camera.mac != found.mac or camera.ip in found.ips:
        return False
    owners = arp_owners([camera.ip], now=True)
    if owners is None:  # it could not be asked, so it may still be on the old one
        return False
    return camera.mac not in owners.get(camera.ip, ())
