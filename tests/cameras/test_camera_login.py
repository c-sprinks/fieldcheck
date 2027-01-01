"""One login on one camera: what is sent, in which order, and what the phone is told. The answers are made up."""

from datetime import UTC, datetime, timedelta

import pytest

from fieldcheck.cameras import login, onvif
from fieldcheck.cameras.client import VideoAnswer

CAMERA = "192.168.0.90"
STREAM = f"rtsp://{CAMERA}/stream"


def profile(token, encoding, width, height):
    return (
        f'<trt:Profiles token="{token}"><tt:VideoEncoderConfiguration><tt:Encoding>{encoding}</tt:Encoding>'
        f"<tt:Resolution><tt:Width>{width}</tt:Width><tt:Height>{height}</tt:Height></tt:Resolution>"
        "</tt:VideoEncoderConfiguration></trt:Profiles>"
    )


def clock_answer(when):
    fields = ("Year", "Month", "Day", "Hour", "Minute", "Second")
    values = "".join(f"<tt:{name}>{getattr(when, name.lower())}</tt:{name}>" for name in fields)
    return f"<tt:UTCDateTime>{values}</tt:UTCDateTime>"


class OnvifCamera:
    """Answers soap(). open_to_anyone = needs no login, takes_login = accepts the one it gets."""

    def __init__(self):
        self.clock = datetime.now(UTC)
        self.open_to_anyone = False
        self.takes_login = True
        self.profiles = profile("small", "H264", 640, 480) + profile("big", "H264", 1920, 1080)
        self.stamps = []
        self.requests = []

    def soap(self, url, body, user=None, password=None, when=None):
        name = body[1:].split(" ")[0]
        self.requests.append((name, bool(user)))
        if name == "GetSystemDateAndTime":
            return (200, clock_answer(self.clock), {}) if self.clock else (404, "", {})
        if name == "GetCapabilities":
            return 200, "", {}
        if user:
            self.stamps.append(when)
        if not (self.open_to_anyone or user and self.takes_login):
            return 400, "", {}
        answers = {
            "GetProfiles": self.profiles or "<trt:Profiles/>",
            "GetStreamUri": "<tt:Uri>rtsp://10.9.9.9/stream</tt:Uri>",
            "GetSnapshotUri": "<tt:Uri>http://10.9.9.9/still.jpg</tt:Uri>",
        }
        return 200, answers[name], {}


@pytest.fixture
def camera(monkeypatch):
    camera = OnvifCamera()
    monkeypatch.setattr(onvif, "soap", camera.soap)
    monkeypatch.setattr(login, "soap", camera.soap)
    return camera


@pytest.fixture
def video(monkeypatch):
    """What the video address answers, and the logins it got."""
    video = {"answer": VideoAnswer("RTSP/1.0 200 OK", "H264/90000"), "asked": []}

    def rtsp_login(uri, user, password, clear_text=False):
        video["asked"].append((uri, user, password, clear_text))
        return video["answer"]

    monkeypatch.setattr(login, "rtsp_login", rtsp_login)
    return video


def test_onvif_gives_the_video_and_picture_address(camera, video):
    result = login.try_login(CAMERA, "AXIS P3343", "u", "p")
    assert result.works
    assert result.video == STREAM
    assert result.access == login.Access(
        onvif=f"http://{CAMERA}/onvif/device_service", is_open=False, still=f"http://{CAMERA}/still.jpg"
    )


def test_login_is_judged_once_by_onvif_and_once_by_the_video_when_refused(camera, video):
    camera.takes_login = False
    video["answer"] = VideoAnswer("RTSP/1.0 401 Unauthorized")
    result = login.try_login(CAMERA, "AXIS P3343", "u", "p")
    assert result.problem == "The camera refused this login."
    assert "ONVIF refused (HTTP 400)" in result.notes
    assert [name for name, with_login in camera.requests if with_login] == ["GetProfiles"]
    assert len(video["asked"]) == 1


def test_onvif_login_carries_the_cameras_own_time(camera, video):
    camera.clock = datetime(2012, 1, 1, tzinfo=UTC)
    login.try_login(CAMERA, "", "u", "p")
    assert camera.stamps
    assert all(abs(stamp - camera.clock) < timedelta(seconds=30) for stamp in camera.stamps)


def test_open_onvif_never_gets_the_login_but_the_video_does(camera, video):
    camera.open_to_anyone = True
    login.try_login(CAMERA, "", "u", "p")
    assert not any(with_login for _, with_login in camera.requests)
    assert video["asked"] == [(STREAM, "u", "p", False)]


def test_camera_without_h264_is_named(camera, video):
    camera.profiles = profile("only", "H265", 1920, 1080)
    result = login.try_login(CAMERA, "", "u", "p")
    assert result.problem == "This camera only offers H265 video. The app plays H.264 for now."
    assert video["asked"] == []


def test_without_onvif_the_makers_own_address_is_used(camera, video):
    camera.clock = None
    result = login.try_login(CAMERA, "AXIS P3343", "u", "p")
    assert result.video == f"rtsp://{CAMERA}/axis-media/media.amp?videocodec=h264"
    assert "ONVIF off (HTTP 404)" in result.notes
    still = f"http://{CAMERA}/axis-cgi/jpg/image.cgi?resolution=320x240&compression=30"
    assert result.access == login.Access(still=still)


def test_unknown_brand_without_onvif_is_not_tried(camera, video):
    camera.clock = None
    result = login.try_login(CAMERA, "Nobody", "u", "p")
    assert "doesn't know its brand's video address" in result.problem
    assert video["asked"] == []


NOT_SENT = VideoAnswer("only takes a readable password", clear_text_only=True)
REFUSED = VideoAnswer("RTSP/1.0 401 Unauthorized")


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (NOT_SENT, "This camera only takes the password unencrypted, so it wasn't sent."),
        (VideoAnswer("RTSP/1.0 200 OK", "H265/90000"), "The login works, but this camera sends H265 video."),
        (REFUSED, "ONVIF took this login, but the video refused it."),
        (VideoAnswer("RTSP/1.0 404 Not Found"), "The camera wouldn't open its video (it answered 404)."),
        (VideoAnswer("no answer: timed out"), "The camera stopped answering."),
    ],
)
def test_video_that_does_not_open_is_explained(camera, video, answer, message):
    video["answer"] = answer
    result = login.try_login(CAMERA, "", "u", "p")
    assert not result.works
    assert result.problem.startswith(message)


@pytest.mark.parametrize(
    ("onvif_takes_it", "answer", "refused"),
    [
        (True, REFUSED, True),
        (True, VideoAnswer("RTSP/1.0 403 Forbidden"), True),
        (False, REFUSED, True),
        (False, NOT_SENT, True),
        (False, VideoAnswer("no answer: timed out"), True),
        (True, NOT_SENT, False),
        (True, VideoAnswer("RTSP/1.0 404 Not Found"), False),
        (True, VideoAnswer("no answer: timed out"), False),
    ],
)
def test_refusal_by_onvif_or_by_the_video_is_reported(camera, video, monkeypatch, onvif_takes_it, answer, refused):
    """The words for the user have no part in it."""
    monkeypatch.setattr(login, "video_problem", lambda *_: "reworded")
    camera.takes_login = onvif_takes_it
    video["answer"] = answer
    assert login.try_login(CAMERA, "AXIS P3343", "u", "p").refused is refused


def test_refusal_by_onvif_counts_without_a_video_address(camera, video):
    camera.takes_login = False
    assert login.try_login(CAMERA, "Nobody", "u", "p").refused
    assert video["asked"] == []


def test_best_profile_is_the_biggest_the_phone_keeps_up_with():
    profiles = onvif.grab_profiles(
        profile("huge", "H264", 1920, 1080) + profile("fits", "H264", 1280, 960) + profile("small", "H264", 320, 240)
    )
    assert onvif.best_profile(profiles)[0] == "fits"


def test_best_profile_is_the_smallest_when_all_are_too_big():
    profiles = [("4k", "H264", 3840, 2160), ("hd", "H264", 1920, 1080), ("other", "JPEG", 640, 480)]
    assert onvif.best_profile(profiles)[0] == "hd"
