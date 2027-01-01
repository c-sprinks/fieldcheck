"""Trying logins on cameras, and never one again that a camera has refused: they lock an account after a few."""

import hmac
import json
import os

from fieldcheck.cameras.camera import CameraState
from fieldcheck.cameras.login import try_login


class LoginGuard:
    """Remembers the refused logins of this cable, as fingerprints and not as text."""

    def __init__(self, log):
        self.log = log
        self.salt = os.urandom(16)
        self.refused = set()

    def fingerprint(self, camera, user, password):
        return hmac.new(self.salt, json.dumps([camera.id, user, password]).encode(), "sha256").digest()

    def try_on(self, camera, user, password, clear_text=False):
        """Try one login on one camera, once -> it worked"""
        fingerprint = self.fingerprint(camera, user, password)
        if fingerprint in self.refused:
            camera.state = CameraState.REFUSED
            camera.note = "Already tried that exact login, and the camera refused it. It wasn't sent again."
            return False
        camera.forget_login()
        camera.state, camera.note = CameraState.CHECKING, ""
        result = try_login(camera.ip, camera.brand_text, user, password, clear_text=clear_text)
        self.log("login:", camera.ip, "; ".join(result.notes).replace(password or "\0", "[hidden]"))
        if result.works:
            camera.state = CameraState.OK
            camera.login = (user, password)
            camera.video, camera.access, camera.still = result.video, result.access, result.access.still
            return True
        if result.refused:
            self.refused.add(fingerprint)
        camera.clear_text_only = camera.clear_text_only or result.clear_text_only
        camera.state = CameraState.NEW if result.clear_text_only else CameraState.REFUSED
        camera.note = result.problem
        return False

    def new_cable(self):
        self.refused.clear()
