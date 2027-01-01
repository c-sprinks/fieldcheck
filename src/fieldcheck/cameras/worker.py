"""The camera side of Cameras: one thread that watches the cable and does everything on it, one thing at a time."""

import itertools
import threading
import time

from fieldcheck.cameras.cable import PortLock, cable_now
from fieldcheck.cameras.camera import CameraState
from fieldcheck.cameras.client import fetch
from fieldcheck.cameras.facts_lookup import FactsLookup
from fieldcheck.cameras.finder import Sweep, choose_addresses, find, has_moved, is_address_shared, maker_or_none
from fieldcheck.cameras.handoff import take_handoff
from fieldcheck.cameras.jobs import JobQueue
from fieldcheck.cameras.login_guard import LoginGuard
from fieldcheck.cameras.search import BackgroundSearch
from fieldcheck.cameras.status import Stage
from fieldcheck.cameras.video import Video
from fieldcheck.cameras.way import Way
from fieldcheck.errors import save_error
from fieldcheck.network.link import LINK_UP, NET
from fieldcheck.network.loan import LOAN, find_out_net
from fieldcheck.network.probe import NEEDS_SETUP, axis_login
from fieldcheck.shell import stop_all

RECHECK_S = 15  # then look once more, for cameras that were still starting up
STILLS_AT_ONCE = 3
JPEG_START = b"\xff\xd8"


class CameraWorker(threading.Thread):
    """Watches the cable, finds the cameras, logs in and runs the video.

    cameras holds the ones on the page, current is the one that is open or None, and message goes with the stage.
    Page requests come in through jobs.ask(), on the page's threads. A login is kept in memory only, and is gone when
    the cable is unplugged.
    """

    def __init__(self, log):
        super().__init__(daemon=True)
        self.log = log
        self.closing = threading.Event()
        self.jobs = JobQueue()

        self.stage, self.message = Stage.NO_CABLE, ""
        self.last_logged = None  # the stage and message
        self.cameras = []
        self.current = None
        self.camera_ids = itertools.count(1)

        self.cable = None  # what cable_now() said last
        self.port = PortLock()
        self.way = Way()
        self.video = Video()
        LOAN.on_lost = self.video.stop  # at once, not when the worker gets to it

        self.guard = LoginGuard(log)
        self.shared_login = None  # the login to try on every camera
        self.shared_login_ids = set()  # the cameras that still get it
        self.facts = FactsLookup(self)
        self.still_slots = threading.Semaphore(STILLS_AT_ONCE)

        self.handoff = take_handoff()
        self.search = BackgroundSearch(self)
        self.first_sweeps = 0  # sweeps started on this cable while there was no camera
        self.recheck_at = 0  # when to look for others, 0 = no more

    def show(self, stage, message=""):
        self.stage, self.message = stage, message
        if (stage, message) != self.last_logged:
            self.last_logged = (stage, message)
            name, ip = (self.current.name, self.current.ip) if self.current else ("", "")
            self.log("camera:", stage, name, ip, message)

    def run(self):
        while not self.closing.is_set():
            try:
                self.check_cable()
            except Exception as error:  # one bad answer must not end the watch
                save_error("cameras: watching the cable", error)
            job = self.jobs.next(timeout=3 if self.stage == Stage.NO_CAMERA else 1)
            if job:
                self.run_job(job)
                job.done.set()

    def run_job(self, job):
        """A failure is shown to the user and never ends the thread."""
        try:
            job.work(*job.arguments)
        except Exception as error:
            save_error(f"cameras: {job.name}", error)
            self.show_failure(job)

    def show_failure(self, job):
        if job.work in (self.log_in, self.open, self.forget_login):
            if self.current:
                stage = Stage.LOGIN
            elif self.cameras:
                stage = Stage.GRID
            else:
                stage = Stage.NO_CAMERA
            self.show(stage, "Something went wrong. Try again.")
        elif job.work == self.try_shared_login:
            camera = job.arguments[0]
            if camera.state == CameraState.CHECKING:
                camera.state, camera.note = CameraState.REFUSED, "Something went wrong. Tap to try again."

    def close(self):
        """Called from the main thread: must not wait for a slow camera."""
        self.closing.set()
        self.video.stop()
        self.way.close(for_good=True)
        stop_all()  # a running search ends now instead of half a minute later

    def check_cable(self):
        """One look at the cable, and the next step for what is there."""
        cable = cable_now()
        if cable != self.cable:
            self.cable = cable
            self.forget_cable()
            self.show(Stage.LOOKING if cable.is_up else Stage.NO_CABLE)
        if not cable.is_up:
            self.port.release()
            return
        if not self.port.take():
            self.show(Stage.BUSY, "Another check is using the cable. Close it on the Zero.")
            return
        if self.stage == Stage.BUSY:
            self.show(Stage.LOOKING)
        if self.stage in (Stage.LOOKING, Stage.NO_CAMERA):
            if not self.use_handoff():
                self.search_first()
        else:
            self.check_cameras()

    def forget_cable(self):
        """New cable, or none: nothing about the old camera is kept."""
        self.video.stop()
        self.way.close()
        self.cameras, self.current, self.shared_login = [], None, None
        self.first_sweeps = 0
        self.guard.new_cable()
        self.search.new_cable()
        self.jobs.clear()

    def check_cameras(self):
        """There are cameras: put right whatever changed since the last look."""
        now = time.monotonic()
        is_live = self.stage == Stage.LIVE
        if LOAN.lost:
            self.switch_address()
        elif is_live and self.facts.is_old(self.current, now):
            self.current.facts_at = now
            self.jobs.later(self.facts.ask, self.current)  # somebody may have set its clock meanwhile
        elif self.recheck_at and now > self.recheck_at:
            self.recheck_at = 0
            self.start_search(Sweep.NONE)
        elif is_live and self.video.has_quit():
            self.video.stop()
            self.log("the video tool stopped, starting it again")
            self.play(self.current)

    def switch_address(self):
        """Another device came up on the address we had borrowed. It is already given back; get a different one."""
        self.log("another device started using", LOAN.lost, "- let go of it")
        LOAN.lost = ""
        camera, stage = self.current, self.stage
        self.video.stop()
        self.way.close()
        for other in self.cameras:
            if other is not camera and other.state == CameraState.OK:
                self.jobs.later(self.reach, other)
        if not camera or stage not in (Stage.LIVE, Stage.LOGIN):
            return
        self.show(
            Stage.CHECKING,
            "Another device started using the address the Zero had borrowed. Switching to a different one...",
        )
        problem = self.reach(camera)
        if problem:
            self.show(Stage.STUCK, problem)
        elif camera.state == CameraState.OK:
            self.play(camera)
        else:
            self.show(Stage.LOGIN, camera.note)

    def use_handoff(self):
        """Start with the cameras Network found, if the cable hasn't moved since -> there were any"""
        handoff, self.handoff = self.handoff, None
        if not handoff or handoff.link_changes != LINK_UP["changes"] or not handoff.cameras:
            return False
        self.log(f"from Network: {len(handoff.cameras)} cameras")
        NET.update(handoff.net)
        for camera in handoff.cameras:
            camera.maker = maker_or_none(camera.mac)
        self.add_cameras(self.cable, choose_addresses(handoff.cameras))
        if not self.cameras:  # the cable moved this second
            return False
        self.recheck_at = time.monotonic() + 1  # look for others in the background
        self.show_cameras()
        return True

    def search_first(self):
        """No camera yet: ask who is there. When nobody answers, a search of every address follows."""
        if not NET["settled"] and not self.cable.address:
            find_out_net()  # does anybody hand out addresses here? That decides whether we may borrow one
        if self.cable != cable_now():
            return
        result = find()
        self.search.is_first_broken = not result.is_complete
        self.add_cameras(self.cable, result.cameras)
        self.recheck_at = time.monotonic() + RECHECK_S
        if self.cameras:
            self.show_cameras()
            if len(self.cameras) > 1:
                self.jobs.later(self.start_search, Sweep.COMMON)  # show what answered, then ask for the quiet ones
            return
        self.show(Stage.NO_CAMERA, self.search.no_camera_note())
        if not self.search.sweep and self.first_sweeps < 2:  # ask every address, then listen for unusual ranges
            self.first_sweeps += 1
            self.start_search(Sweep.COMMON if self.first_sweeps == 1 else Sweep.FULL)

    def look_for_more(self):
        """The user asked for more cameras."""
        self.jobs.later(self.start_search, Sweep.FULL)

    def start_search(self, sweep):
        self.search.start(sweep, self.cable, [ip for camera in self.cameras for ip in camera.ips])

    def add_cameras(self, cable, found):
        """Add what is new. What we already have keeps its place, its login and its picture."""
        if cable != cable_now():  # that answer was for the old cable
            if self.stage == Stage.GRID:
                self.jobs.later(self.start_search, Sweep.COMMON)
            return
        for camera, new in [(camera, new) for camera in self.cameras for new in found if has_moved(camera, new)]:
            self.follow(camera, new)
        for new in found:
            known = next((camera for camera in self.cameras if camera.is_same_as(new)), None)
            if known:
                known.mac = known.mac or new.mac
                known.maker = known.maker or new.maker
                continue
            if any(new.ip in camera.ips for camera in self.cameras):
                new.set_shares_address(True)
            new.id = next(self.camera_ids)
            self.cameras.append(new)
            self.log("camera found:", new.name, new.ip, new.mac, new.note)
        self.queue_shared_login()
        if self.stage == Stage.STUCK and len(self.cameras) > 1:
            self.show_grid()
        if self.stage == Stage.NO_CAMERA and self.cameras:
            self.show_cameras()

    def follow(self, camera, new):
        """A camera we had is on a new address now. Its login has to be sent again, so ask for it."""
        self.log("camera moved:", camera.name, camera.ip, "to", new.ip)
        camera.forget_login()
        camera.needs_setup = None
        camera.ip, camera.ips, camera.state = new.ip, new.ips, CameraState.NEW
        camera.set_shares_address(new.shares_address)
        if camera is self.current:
            self.open(camera.id)

    def note_silent(self, cable, count):
        """Remember how many cameras were heard that don't answer, for the message when none does."""
        if cable == cable_now():
            self.search.silent_count = count
            self.update_no_camera_note()

    def note_search_end(self, cable, is_complete):
        """Remember whether the search worked: one that broke says nothing about the cameras that are there."""
        if cable == cable_now():
            self.search.is_broken = not is_complete
            self.update_no_camera_note()

    def update_no_camera_note(self):
        if self.stage == Stage.NO_CAMERA:
            self.show(Stage.NO_CAMERA, self.search.no_camera_note())

    def show_cameras(self):
        """Open the only camera, or show the grid when there are more."""
        if len(self.cameras) == 1:
            self.open(self.cameras[0].id)
        else:
            self.show(Stage.GRID)

    def show_grid(self):
        if len(self.cameras) > 1:
            self.video.stop()
            self.current = None
            self.show(Stage.GRID)

    def camera_with(self, camera_id):
        return next((camera for camera in list(self.cameras) if camera.id == camera_id), None)

    def open(self, camera_id):
        """Open a camera: tapped in the grid, or the only one there is."""
        camera = self.camera_with(camera_id)
        if not camera:
            return
        self.video.stop()
        self.current = camera
        if camera.state == CameraState.OK:
            self.play(camera)
            return
        if camera.state == CameraState.STUCK:  # the other camera on this address may be unplugged by now
            is_shared = is_address_shared(camera.ip)
            camera.state = CameraState.NEW
            camera.set_shares_address(camera.shares_address if is_shared is None else is_shared)
        if not self.way.ready(camera.ip):
            self.show(Stage.CHECKING, "Getting an address this camera can talk to. About 8 seconds...")
        problem = self.reach(camera)
        if problem:
            self.show(Stage.STUCK, problem)
        else:
            self.show(Stage.LOGIN, camera.note)

    def reach(self, camera):
        """Make the way there, and see whether the camera is brand new -> "" or why it can't be reached"""
        if camera.shares_address and camera.state == CameraState.NEW:
            problem = camera.note
        else:
            problem = self.way.open(camera.ip, {ip for each in self.cameras for ip in each.ips})
        if problem:
            camera.state, camera.note = CameraState.STUCK, problem
        elif "axis" in camera.brand_text.lower() and camera.needs_setup is None:
            camera.needs_setup = axis_login(f"http://{camera.ip}") == NEEDS_SETUP
            if camera.needs_setup:
                camera.state = CameraState.REFUSED
                camera.note = "New, needs setup: this camera has no password yet. Set one with the maker's tool first."
        return problem

    def log_in(self, camera_id, user, password, on_every_camera=False, clear_text=False):
        """The login form was sent. on_every_camera = then try it on the others too. clear_text = the user agreed to
        send this camera the password unencrypted."""
        camera = self.current
        if self.stage not in (Stage.LOGIN, Stage.LIVE) or camera.id != camera_id:
            return
        self.video.stop()
        self.show(Stage.CHECKING)
        if not self.guard.try_on(camera, user, password, clear_text):
            self.show(Stage.LOGIN, camera.note)  # not tried on the others: it may be a typo
        elif on_every_camera and len(self.cameras) > 1:
            self.shared_login = (user, password)
            self.shared_login_ids = {each.id for each in self.cameras if each.state == CameraState.NEW}
            self.show_grid()
            self.queue_shared_login()
        else:
            self.play(camera)

    def queue_shared_login(self):
        """Try the shared login once on each camera that was on the page when "every camera" was ticked.
        One that turns up later could be anything calling itself a camera, so it has to be opened by hand."""
        for camera in self.cameras:
            if self.shared_login and camera.state == CameraState.NEW and camera.id in self.shared_login_ids:
                self.shared_login_ids.discard(camera.id)
                self.jobs.later(self.try_shared_login, camera, *self.shared_login)

    def try_shared_login(self, camera, user, password):
        if camera not in self.cameras or camera.state != CameraState.NEW or self.reach(camera):
            return
        if camera.state == CameraState.NEW:  # reach() may have found out that it needs setup
            self.guard.try_on(camera, user, password)

    def forget_login(self):
        """Drop the login of the open camera and ask for another one."""
        self.video.stop()
        camera = self.current
        if camera:
            self.shared_login_ids.discard(camera.id)
            camera.forget_login()
            camera.state = CameraState.NEW
            camera.set_shares_address(False)
            self.show(Stage.LOGIN)

    def play(self, camera):
        if not self.video.start(camera.video, *camera.login):
            self.show(Stage.LOGIN, "The login works, but the video tool didn't start.")
            return
        self.show(Stage.LIVE)
        if camera.facts is None:
            self.jobs.later(self.facts.ask, camera)  # after the video, so the picture doesn't wait for it

    def still_picture(self, camera_id):
        """A fresh still for the grid, or None. Called on the page's own threads, and only while the grid is shown."""
        camera = self.camera_with(camera_id)
        if not camera or self.stage != Stage.GRID:
            return None
        with self.still_slots:
            url, login = camera.still, camera.login
            if not (url and login):
                return None
            status, picture, _ = fetch(url, login=login, raw=True)
        if status in (401, 403, 404):
            camera.still = ""  # not asked again
            self.log("no still picture from", camera.ip, f"(HTTP {status})")
        return picture if status == 200 and picture[:2] == JPEG_START else None
