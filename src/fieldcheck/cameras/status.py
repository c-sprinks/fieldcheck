"""What the camera thread is doing, for the page and for the Zero's own screen."""

import enum

from fieldcheck.cameras.camera import Camera
from fieldcheck.cameras.login import brand_of, maker_default


class Stage(enum.StrEnum):
    """What the page shows. It gets these words."""

    NO_CABLE = "nothing"
    LOOKING = "looking"
    NO_CAMERA = "none"
    BUSY = "busy"  # Network is using the cable
    GRID = "grid"
    CHECKING = "checking"
    LOGIN = "login"
    STUCK = "stuck"
    LIVE = "live"


def page_status(worker):
    """Everything the page needs to know about the cameras."""
    camera = worker.current or Camera()
    brand = brand_of(camera.brand_text)
    return {
        "info": camera.facts,
        "mac": camera.mac,
        "default": maker_default(camera.brand_text),
        "stage": worker.stage,
        "msg": worker.message,
        "id": camera.id,
        "name": camera.name,
        "ip": camera.ip,
        "user": brand.user if brand else "admin",
        "clear_text_only": camera.clear_text_only,
        "finding": worker.search.progress(),
        "cams": [grid_status(each) for each in worker.cameras],
    }


def grid_status(camera):
    return {
        "id": camera.id,
        "name": camera.name,
        "ip": camera.ip,
        "state": camera.state,
        "note": camera.note,
        "still": bool(camera.still),
    }


def short_text(worker):
    """A few words for the Zero's own screen."""
    texts = {
        Stage.NO_CABLE: "",
        Stage.LOOKING: "looking...",
        Stage.NO_CAMERA: "heard, no answer" if worker.search.silent_count else "none found yet",
        Stage.BUSY: "cable is in use",
        Stage.GRID: f"{len(worker.cameras)} cameras",
    }
    return texts.get(worker.stage, worker.current.name if worker.current else "")
