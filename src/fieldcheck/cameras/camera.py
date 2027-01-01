"""One camera on the cable."""

import enum
from dataclasses import dataclass, field

from fieldcheck.cameras.login import Access


class CameraState(enum.StrEnum):
    """How far we are with a camera. The page gets these words."""

    NEW = "new"  # no login worked or was refused yet
    CHECKING = "checking"
    OK = "ok"  # a login works
    REFUSED = "refused"
    STUCK = "stuck"  # it can't be reached


@dataclass(eq=False)  # two cameras are never the same one because they look alike
class Camera:
    """What we know of a camera. note says why its state isn't OK, for the user: decide nothing by it."""

    name: str = ""
    mac: str = ""  # "" = not known
    ips: list[str] = field(default_factory=list)
    ip: str = ""  # the one of ips that it is reached by
    maker: str = ""
    shares_address: bool = False  # another camera uses the same ip
    id: int | None = None  # given when it is listed on the page
    state: CameraState = CameraState.NEW
    note: str = ""
    needs_setup: bool | None = None  # only for Axis: it has no password yet. None = not asked
    clear_text_only: bool = False  # it only takes the password readable

    # Known once a login works
    login: tuple[str, str] | None = None  # (user, password)
    video: str = ""  # the video address
    access: Access = Access()
    still: str = ""  # the address of its still picture
    facts: dict | None = None  # what facts.camera_info() gave. None = not asked

    facts_at: float | None = None  # when that was
    is_asking_facts: bool = False

    @property
    def brand_text(self):
        """Where its brand can be read from."""
        return f"{self.name} {self.maker}"

    def set_shares_address(self, is_shared):
        self.shares_address = is_shared
        self.note = f"Another camera also uses {self.ip}. Unplug one of them." if is_shared else ""

    def forget_login(self):
        """Drop the login and everything that came with it."""
        self.login, self.video, self.access, self.still, self.facts = None, "", Access(), "", None

    def is_same_as(self, other):
        if self.mac and other.mac:
            return self.mac == other.mac
        return bool(set(self.ips) & set(other.ips))
