"""Made-up cameras and login answers the camera tests share."""

from fieldcheck.cameras.cable import Cable
from fieldcheck.cameras.camera import Camera
from fieldcheck.cameras.login import Access, LoginResult

ON_THIS_CABLE = Cable(True, "7", "")
ON_ANOTHER_CABLE = Cable(True, "6", "")
STILL = "http://192.168.0.1/still.jpg"
WORKS = LoginResult("", [], "rtsp://x", Access(still=STILL))
REFUSED = LoginResult("reworded", [], refused=True)  # nothing may depend on the words
NOT_SENT = LoginResult("only unencrypted", [], clear_text_only=True)


def found(number, **known):
    """A camera as the finder lists it, at 192.168.0.<number>."""
    ip = f"192.168.0.{number}"
    return Camera(**{"name": f"cam{number}", "mac": f"mac{number}", "ips": [ip], "ip": ip, **known})


def queued(worker, work):
    """The arguments of every waiting job that does this work."""
    return [job.arguments for job in sorted(worker.jobs.queue.queue) if job.work == work]
