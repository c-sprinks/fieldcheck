"""Asking the open camera for its facts, beside the video."""

import threading
import time

from fieldcheck.cameras.facts import camera_info, clock_off
from fieldcheck.cameras.finder import Sweep
from fieldcheck.cameras.status import Stage
from fieldcheck.errors import save_error

ASK_EVERY_S = 60
NEVER_AGAIN = float("inf")
CLOCK_JUMP_S = 5  # a change of the camera's clock that is worth a line in the log


class FactsLookup:
    def __init__(self, worker):
        self.worker = worker

    def is_old(self, camera, now):
        return camera.facts_at is not None and now - camera.facts_at > ASK_EVERY_S

    def ask(self, camera):
        """Ask on another thread: a camera that has gone quiet takes a minute to give up on, and nothing else may wait
        for that."""
        worker = self.worker
        if worker.current is camera and worker.stage == Stage.LIVE and not camera.is_asking_facts:
            camera.is_asking_facts = True
            arguments = (camera, worker.cable, worker.video.process)
            threading.Thread(target=self.fetch, args=arguments, daemon=True).start()

    def fetch(self, camera, cable, video_process):
        worker = self.worker

        def is_open():
            return worker.current is camera and worker.stage == Stage.LIVE

        def is_wanted():
            """Still the same camera, cable and video?"""
            is_same = is_open() and worker.cable == cable and worker.video.process is video_process
            return is_same and not worker.closing.is_set()

        try:
            login = camera.login
            if login and is_wanted():
                facts = camera_info(camera.ip, camera.brand_text, camera.access, *login, is_wanted)
                if is_wanted():
                    self.keep(camera, facts)
        except Exception as error:
            save_error("camera facts", error)
        finally:
            camera.is_asking_facts = False
            if is_open() and worker.video.process is not video_process and camera.facts is None:
                worker.jobs.later(self.ask, camera)  # the video was started again, so this answer was dropped

    def keep(self, camera, facts):
        old = camera.facts
        if facts or old is None:  # no answer this time: keep what we had
            if old is None or abs(clock_off(facts) - clock_off(old)) > CLOCK_JUMP_S:
                text = " ".join(f"{name}={value}" for name, value in facts.items())
                self.worker.log("info:", text or "the camera gave nothing")
            camera.facts, camera.facts_at = facts, time.monotonic()
        if old and not facts:
            self.worker.jobs.later(self.worker.start_search, Sweep.NONE)  # gone quiet: it may have a new address
        if not facts.get("model"):
            camera.facts_at = NEVER_AGAIN  # it stopped answering or refused: don't send the login every minute
