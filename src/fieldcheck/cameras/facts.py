"""What a camera says about itself: brand, model, firmware and clock."""

import contextlib
import re
from datetime import UTC, datetime
from xml.sax.saxutils import unescape

from fieldcheck.cameras.client import fetch
from fieldcheck.cameras.login import brand_of
from fieldcheck.cameras.onvif import DEV, onvif_times, soap, tag

FACTS = ("brand", "model", "firmware")


def web_info(ip, brand, user, password, is_wanted=lambda: True):
    """Brand, model, firmware and clock from the maker's own pages, for when ONVIF won't say. Only reads.
    Hikvision and Dahua follow published notes and have not been tried on a real camera."""
    refused = False

    def get(path):
        """The page, or "". After one refusal the login isn't sent again."""
        nonlocal refused
        if refused or not is_wanted():
            return ""
        status, answer, _ = fetch(f"http://{ip}{path}", login=(user, password))
        refused = status in (401, 403)
        return answer if status == 200 else ""

    info, clock, clock_format = {}, "", ""
    if brand == "axis":
        answer = get("/axis-cgi/param.cgi?action=list&group=Brand,Properties.Firmware")
        info = {
            "brand": find_line(r"^root\.Brand\.Brand=(.*)$", answer),
            "model": find_line(r"^root\.Brand\.ProdNbr=(.*)$", answer),
            "firmware": find_line(r"^root\.Properties\.Firmware\.Version=(.*)$", answer),
        }
        clock, clock_format = get("/axis-cgi/date.cgi?action=get").strip(), "%b %d, %Y %H:%M:%S"
    elif brand == "hikvision":
        answer = get("/ISAPI/System/deviceInfo")
        info = {
            "brand": "Hikvision" if answer else "",
            "model": tag(answer, "model"),
            "firmware": tag(answer, "firmwareVersion"),
        }
        clock, clock_format = tag(get("/ISAPI/System/time"), "localTime")[:19], "%Y-%m-%dT%H:%M:%S"
    elif brand in ("dahua", "amcrest"):
        info = {
            "model": find_line(r"^type=(.*)$", get("/cgi-bin/magicBox.cgi?action=getDeviceType")),
            "firmware": find_line(r"^version=([^,\s]*)", get("/cgi-bin/magicBox.cgi?action=getSoftwareVersion")),
        }
        info["brand"] = brand.title() if info["model"] else ""
        clock = find_line(r"^result=(.*)$", get("/cgi-bin/global.cgi?action=getCurrentTime"))
        clock_format = "%Y-%m-%d %H:%M:%S"
    if clock:  # an empty text would match an empty format, as the year 1900
        with contextlib.suppress(ValueError):
            info["local"] = datetime.strptime(clock, clock_format).replace(tzinfo=UTC)
    return info


def find_line(pattern, text):
    match = re.search(pattern, text, re.M)
    return match[1].strip() if match else ""


def camera_info(ip, maker, access, user, password, is_wanted=lambda: True):
    """What stands beside the video -> {brand, model, firmware, utc_off, local_off}, each only when known. Only reads.

    utc_off and local_off = seconds the camera's clocks are away from this computer's. The page compares them with the
    phone's clock, which is the one to trust. is_wanted() = does anybody still look at it? If not, the login isn't sent
    again.
    """
    info, utc, local = {}, None, None
    if access.onvif:
        utc, local = onvif_times(access.onvif)
        if not is_wanted():
            return {}
        request = f'<GetDeviceInformation xmlns="{DEV}"/>'
        credentials = () if access.is_open else (user, password, utc)
        status, answer, _ = soap(access.onvif, request, *credentials)
        if status == 200:
            info = {
                "brand": unescape(tag(answer, "Manufacturer")),
                "model": unescape(tag(answer, "Model")),
                "firmware": unescape(tag(answer, "FirmwareVersion")),
            }
    brand = brand_of(maker)
    if brand and not (all(info.get(fact) for fact in FACTS) and (utc or local)):
        more = web_info(ip, brand.name, user, password, is_wanted)
        local = local or more.get("local")
        info = {fact: info.get(fact) or more.get(fact, "") for fact in FACTS}
    now = datetime.now(UTC)
    if utc:
        info["utc_off"] = round((utc - now).total_seconds(), 1)
    if local:
        info["local_off"] = round((local - now).total_seconds(), 1)
    return {name: value[:60] if isinstance(value, str) else value for name, value in info.items() if value != ""}


def clock_off(info):
    """How far the camera's clock is off, in seconds; 0 when it isn't known."""
    return info.get("local_off", info.get("utc_off", 0))
