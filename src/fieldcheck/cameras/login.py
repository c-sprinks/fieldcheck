"""Check one login on one camera."""

import enum
import re
from datetime import UTC, datetime
from typing import NamedTuple
from xml.sax.saxutils import escape, unescape

from fieldcheck.cameras.client import rtsp_login
from fieldcheck.cameras.onvif import DEV, MEDIA, at, best_profile, grab_profiles, onvif_clock, soap, tag


class Brand(NamedTuple):
    """How to reach a maker's cameras when ONVIF is off or refuses."""

    name: str
    user: str
    video: str


# Only the Axis address has been tried on a real camera, the others are the makers' published ones.
BRANDS = (
    Brand("axis", "root", "/axis-media/media.amp?videocodec=h264"),
    Brand("hikvision", "admin", "/Streaming/Channels/102"),
    Brand("dahua", "admin", "/cam/realmonitor?channel=1&subtype=1"),
    Brand("amcrest", "admin", "/cam/realmonitor?channel=1&subtype=1"),
    Brand("hanwha", "admin", "/profile2/media.smp"),
    Brand("samsung techwin", "admin", "/profile2/media.smp"),
    Brand("uniview", "admin", "/media/video2"),
    Brand("vivotek", "root", "/live2.sdp"),
)
# Still pictures, for when ONVIF gives no address for them. Again only Axis has been tried.
STILLS = {
    "axis": "/axis-cgi/jpg/image.cgi?resolution=320x240&compression=30",
    "hikvision": "/ISAPI/Streaming/channels/102/picture",
    "dahua": "/cgi-bin/snapshot.cgi",
    "amcrest": "/cgi-bin/snapshot.cgi",
    "hanwha": "/stw-cgi/video.cgi?msubmenu=snapshot&action=view",
    "samsung techwin": "/stw-cgi/video.cgi?msubmenu=snapshot&action=view",
    "vivotek": "/cgi-bin/viewer/video.jpg",
}
# "Maker default" on the login page: the login each maker shipped its older cameras with, as listed on
# ispyconnect.com/docs/ispy/default-camera-passwords. Newer Axis, Hikvision and Hanwha cameras have none.
# It only fills in the form. Never more than one per maker: this is not a password list to try.
DEFAULTS = {
    "axis": ("root", "pass"),
    "hikvision": ("admin", "12345"),
    "dahua": ("admin", "admin"),
    "amcrest": ("admin", "admin"),
    "honeywell": ("admin", "1234"),
    "hanwha": ("admin", "4321"),
    "samsung": ("admin", "4321"),
    "uniview": ("admin", "123456"),
    "vivotek": ("root", ""),
}
MIN_STILL_WIDTH = 320
DAY_S = 86400
REFUSED = ("401", "403")


def brand_of(maker):
    """The Brand for a camera's name and maker, or None."""
    return next((brand for brand in BRANDS if brand.name in maker.lower()), None)


def maker_default(maker):
    """The (user, password) a camera with this name and maker was shipped with, or None."""
    return next((login for name, login in DEFAULTS.items() if name in maker.lower()), None)


class Access(NamedTuple):
    """What worked, for later requests."""

    onvif: str = ""  # the address of its ONVIF service, when that answers
    is_open: bool = False  # ONVIF answers without a login
    still: str = ""  # the address of its still picture


class LoginResult(NamedTuple):
    """How a camera took a login. problem is for the user and notes are for the log: decide nothing by their text."""

    problem: str  # "" = the login works and the video can be played
    notes: list
    video: str = ""  # the video address, when it works
    access: Access = Access()
    refused: bool = False  # by ONVIF or by the video: this login must not go to this camera again
    clear_text_only: bool = False  # the video only takes the password readable, so it wasn't sent there

    @property
    def works(self):
        return not self.problem


class OnvifLogin(enum.Enum):
    """How ONVIF took a login."""

    OFF = "off"
    OPEN = "open to anyone"  # so it says nothing about the login
    TAKEN = "took the login"
    REFUSED = "refused"
    NO_ANSWER = "stopped answering"


class OnvifAnswer(NamedTuple):
    """What ONVIF brought. video and problem can both be empty: then the maker's own video address is next."""

    login: OnvifLogin
    notes: list
    video: str = ""
    access: Access = Access()
    problem: str = ""


def try_login(ip, maker, user, password, clear_text=False):
    """Try one login on one camera -> LoginResult

    A camera that refuses the login gets it at most twice, once over ONVIF and once for the video, because cameras lock
    an account after a few wrong tries.
    """
    onvif = ask_onvif(ip, user, password)
    if onvif.problem:
        return LoginResult(onvif.problem, onvif.notes)

    notes = list(onvif.notes)
    refused = onvif.login is OnvifLogin.REFUSED
    brand = brand_of(maker)
    uri = onvif.video
    if not uri and not brand:
        if refused:
            problem = "The camera refused this login."
        else:
            problem = "This camera doesn't answer ONVIF, and the app doesn't know its brand's video address."
        return LoginResult(problem, notes, refused=refused)
    if not uri:
        uri = f"rtsp://{ip}{brand.video}"
        notes.append(f"using {brand.name}'s own video address")

    # An open ONVIF says nothing about the password, so the video address always has the last word.
    answer = rtsp_login(uri, user, password, clear_text)
    notes.append(f"video address: {answer.line[:60]} {answer.formats}")
    refused = refused or answer.status in REFUSED
    problem = video_problem(answer, onvif.login)
    if problem:
        return LoginResult(problem, notes, refused=refused, clear_text_only=answer.clear_text_only)
    access = onvif.access
    if brand and brand.name in STILLS and not access.still:
        access = access._replace(still=f"http://{ip}{STILLS[brand.name]}")
    return LoginResult("", notes, uri, access, refused)


def ask_onvif(ip, user, password):
    """Get the video and picture addresses, with the login if ONVIF wants one -> OnvifAnswer"""
    service = f"http://{ip}/onvif/device_service"
    camera_time, no_clock = onvif_clock(service)
    if not camera_time:
        return OnvifAnswer(OnvifLogin.OFF, [f"ONVIF off ({no_clock})"])

    started = datetime.now(UTC)
    notes = [f"camera clock off by {clock_error((camera_time - started).total_seconds())}"]
    media = media_address(service, ip)

    def ask(request, with_login):
        if not with_login:
            return soap(media, request)
        return soap(media, request, user, password, camera_time + (datetime.now(UTC) - started))

    def ask_address(request, scheme):
        status, answer, _ = ask(request, not is_open)
        address = unescape(tag(answer, "Uri"))
        return at(address, ip) if status == 200 and address.lower().startswith(scheme) else ""

    request = f'<GetProfiles xmlns="{MEDIA}"/>'
    status, answer, _ = ask(request, with_login=False)
    is_open = status == 200 and "Profiles" in answer
    if not is_open:
        status, answer, _ = ask(request, with_login=True)
        if status != 200 or "Profiles" not in answer:
            return no_profiles(status, notes)

    login = OnvifLogin.OPEN if is_open else OnvifLogin.TAKEN
    access = Access(service, is_open)
    profiles = grab_profiles(answer)
    notes.append("profiles " + " ".join(f"{encoding}:{width}x{height}" for _, encoding, width, height in profiles))
    best = best_profile(profiles)
    if profiles and not best:
        kinds = " and ".join(sorted({encoding for _, encoding, _, _ in profiles if encoding}))
        problem = f"This camera only offers {kinds or 'unknown'} video. The app plays H.264 for now."
        return OnvifAnswer(login, notes, problem=problem)

    notes.append(f"ONVIF {login.value}")
    if not best:
        return OnvifAnswer(login, notes, access=access)
    video = ask_address(stream_request(best[0]), "rtsp://")
    still = ask_address(still_request(smallest_still(profiles, best)[0]), "http://")
    return OnvifAnswer(login, notes, video, access._replace(still=still))


def clock_error(seconds):
    """For the log."""
    return f"{seconds / DAY_S:.1f} days" if abs(seconds) > DAY_S else f"{seconds:.0f} s"


def no_profiles(status, notes):
    """The answer for a camera that gave no video profiles, not even with the login."""
    if status:
        return OnvifAnswer(OnvifLogin.REFUSED, [*notes, f"ONVIF {OnvifLogin.REFUSED.value} (HTTP {status})"])
    return OnvifAnswer(OnvifLogin.NO_ANSWER, [*notes, f"ONVIF {OnvifLogin.NO_ANSWER.value}"])


def media_address(service, ip):
    """Where the camera takes its video questions, or the service's own address when it doesn't say."""
    status, answer, _ = soap(service, f'<GetCapabilities xmlns="{DEV}"><Category>Media</Category></GetCapabilities>')
    match = re.search(r"<(?:\w+:)?Media\b.*?<(?:\w+:)?XAddr>([^<]+)<", answer, re.S) if status == 200 else None
    address = match.group(1).strip() if match else ""
    return at(unescape(address), ip) if address.startswith("http://") else service


def stream_request(token):
    schema = "http://www.onvif.org/ver10/schema"
    return (
        f'<GetStreamUri xmlns="{MEDIA}"><StreamSetup><Stream xmlns="{schema}">RTP-Unicast</Stream>'
        f'<Transport xmlns="{schema}"><Protocol>RTSP</Protocol></Transport></StreamSetup>'
        f"<ProfileToken>{escape(token)}</ProfileToken></GetStreamUri>"
    )


def still_request(token):
    return f'<GetSnapshotUri xmlns="{MEDIA}"><ProfileToken>{escape(token)}</ProfileToken></GetSnapshotUri>'


def smallest_still(profiles, otherwise):
    """The smallest profile that is still big enough for the grid."""
    big_enough = [profile for profile in profiles if profile[2] >= MIN_STILL_WIDTH]
    return min(big_enough, key=lambda profile: profile[2] * profile[3], default=otherwise)


def video_problem(answer, onvif_login):
    """What to tell the user about the video address's answer, or "" when it can be played."""
    if answer.clear_text_only:
        return (
            "This camera only takes the password unencrypted, so it wasn't sent. "
            "To send it anyway, tick the box at its login."
        )
    if answer.status == "200":
        if answer.formats and "H264" not in answer.formats.upper():
            kind = answer.formats.split("/")[0]
            return f"The login works, but this camera sends {kind} video. The app plays H.264 for now."
        return ""
    if answer.status in REFUSED:
        if onvif_login is OnvifLogin.TAKEN:
            return "ONVIF took this login, but the video refused it. The camera may keep a separate login for video."
        return "The camera refused this login."
    if answer.status:
        return f"The camera wouldn't open its video (it answered {answer.status})."
    return "The camera stopped answering. Check its power and cable."
